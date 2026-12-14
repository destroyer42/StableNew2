"""Verified copies of the job database, and the check of the database on open (AUDIT-02).

Both only read the live database, through their own ``mode=ro`` connection and without the repository lock, so no queue
write waits for them. Nothing here deletes from, repairs or restores the live database.

The copy uses sqlite3's online backup API, not ``VACUUM INTO``. The online backup ends its read transaction after every
step, so the write-ahead log can still be checkpointed while a multi-gigabyte database is copied, and it can be cancelled
between two steps. It copies pages as they are: same rowids, no index rebuild, no temporary files, bounded memory.
``VACUUM INTO`` would make a smaller copy, but holds one read snapshot from start to finish. The price of the choice is
that a write from another connection restarts the copy, so it runs only while no job is running and gives up after a few
restarts.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

logger = logging.getLogger(__name__)

BACKUP_DIR_NAME = "backups"
KEEP_COPIES = 2
MIN_AGE = timedelta(hours=24)
PAGES_PER_STEP = 2048  # 8 MB at 4 KiB pages: how often a cancel or a restart is noticed
MAX_RESTARTS = 3
MAX_BUSY_STEPS = 300  # with the pause below, about half a minute of a locked source
BUSY_PAUSE_SECONDS = 0.1

_STAMP_FORMAT = "%Y%m%dT%H%M%SZ"
_SQLITE_OK = 0
_SQLITE_DONE = 101


@dataclass(frozen=True)
class DatabaseCheck:
    """``ok`` is ``None`` when the check could not run (locked, unreadable or cancelled), which is not a failure."""

    ok: bool | None
    detail: str = ""


@dataclass(frozen=True)
class VerifiedBackup:
    path: Path
    made: datetime


@dataclass(frozen=True)
class BackupOutcome:
    """``status``: made, recent, busy, low_disk, cancelled, failed or rejected (the copy failed its check)."""

    status: str
    detail: str = ""
    path: Path | None = None


class _Stop(Exception):
    def __init__(self, status: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _open_read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True, timeout=10.0)


def check_database(path: Path, *, should_stop: Callable[[], bool] = lambda: False) -> DatabaseCheck:
    """``PRAGMA quick_check`` on a read-only connection. It reads every page: never call it on the Tk thread."""

    try:
        connection = _open_read_only(path)
        try:
            connection.set_progress_handler(lambda: int(should_stop()), 1000)
            rows = [str(row[0]) for row in connection.execute("PRAGMA quick_check(10)")]
        finally:
            connection.close()
    except sqlite3.OperationalError as exc:  # before DatabaseError, which it subclasses
        return DatabaseCheck(None, str(exc))
    except sqlite3.DatabaseError as exc:
        return DatabaseCheck(False, str(exc))
    if rows == ["ok"]:
        return DatabaseCheck(True)
    return DatabaseCheck(False, "; ".join(" ".join(row.split()) for row in rows)[:500])


def backup_folder(database: Path) -> Path:
    return database.parent / BACKUP_DIR_NAME


def verified_backups(database: Path) -> list[VerifiedBackup]:
    """Newest first. A file gets its final name only after its copy passed ``quick_check``."""

    pattern = re.compile(rf"{re.escape(database.stem)}-(\d{{8}}T\d{{6}}Z)\.sqlite3")
    found = []
    try:
        for path in backup_folder(database).iterdir():
            match = pattern.fullmatch(path.name)
            if match is None:
                continue
            try:
                made = datetime.strptime(match.group(1), _STAMP_FORMAT).replace(tzinfo=UTC)
            except ValueError:
                continue
            found.append(VerifiedBackup(path, made))
    except OSError:
        return []
    return sorted(found, key=lambda item: item.made, reverse=True)


def failed_check_warning(database: Path, detail: str) -> str:
    """What the operator is told when the database fails its check."""

    backups = verified_backups(database)
    lines = [
        f"The job database failed its integrity check:\n{detail}",
        "StableNew has not changed or repaired it.",
    ]
    if backups:
        newest = backups[0]
        name = database.name
        lines.append(
            f"Newest verified backup (made {newest.made:%Y-%m-%d %H:%M} UTC):\n{newest.path}"
        )
        lines.append(
            f"To restore it yourself: close StableNew, move {name}, {name}-wal and {name}-shm somewhere safe, "
            f"then copy the backup to {name}. Work done after the backup is not in it."
        )
    else:
        lines.append("No verified backup exists yet.")
    return "\n\n".join(lines)


def back_up(
    database: Path,
    *,
    job_running: Callable[[], bool],
    closing: Callable[[], bool] = lambda: False,
    now: datetime | None = None,
    pages: int = PAGES_PER_STEP,
) -> BackupOutcome:
    """Make one verified copy if one is due. Long-running: call it on a background thread.

    The copy stops between two steps when a job starts or the application closes. A finished copy is still checked when a
    job starts, because the check reads only the copy.
    """

    if closing():
        return BackupOutcome("cancelled", "StableNew is closing")
    if job_running():
        return BackupOutcome("busy", "a job is running")
    now = now or datetime.now(UTC)
    existing = verified_backups(database)
    if existing and abs(now - existing[0].made) < MIN_AGE:
        return BackupOutcome("recent", "the newest backup is less than a day old", existing[0].path)

    folder = backup_folder(database)
    final = folder / f"{database.stem}-{now.astimezone(UTC):{_STAMP_FORMAT}}.sqlite3"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        _remove_partials(folder, database.stem)
        wal = database.with_name(database.name + "-wal")
        size = database.stat().st_size + (wal.stat().st_size if wal.exists() else 0)
        free = shutil.disk_usage(folder).free
        if free < 2 * size:
            return BackupOutcome(
                "low_disk",
                f"{free / 1e9:.1f} GB is free in {folder}; a backup needs {2 * size / 1e9:.1f} GB "
                "(twice the database size)",
            )
    except OSError as exc:
        return BackupOutcome("failed", str(exc))
    outcome = copy_and_check(database, final, job_running=job_running, closing=closing, pages=pages)
    if outcome.status == "made":
        _prune(database, final)
    return outcome


def copy_and_check(
    database: Path,
    final: Path,
    *,
    job_running: Callable[[], bool] = lambda: False,
    closing: Callable[[], bool] = lambda: False,
    pages: int = PAGES_PER_STEP,
) -> BackupOutcome:
    """Copy ``database`` to ``final``, which gets that name only once the copy passed its check. Deletes no backup."""

    partial = final.with_name(final.name + ".partial")
    try:
        started = time.perf_counter()
        _copy(database, partial, job_running=job_running, closing=closing, pages=pages)
        check = check_database(partial, should_stop=closing)
        if check.ok is None:
            status = "cancelled" if closing() else "failed"
            return BackupOutcome(status, f"the copy could not be checked: {check.detail}")
        if not check.ok:
            return BackupOutcome("rejected", check.detail)
        os.replace(partial, final)
        logger.info(
            "Job database backup %s made and checked in %.0fs", final, time.perf_counter() - started
        )
    except _Stop as stop:
        return BackupOutcome(stop.status, stop.detail)
    except (OSError, sqlite3.Error) as exc:
        return BackupOutcome("failed", str(exc))
    finally:
        _unlink(partial)
    return BackupOutcome("made", "", final)


def _copy(
    database: Path,
    target_path: Path,
    *,
    job_running: Callable[[], bool],
    closing: Callable[[], bool],
    pages: int,
) -> None:
    copied_before: int | None = None
    restarts = 0
    busy_steps = 0

    def progress(status: int, remaining: int, total: int) -> None:
        nonlocal copied_before, restarts, busy_steps
        if status == _SQLITE_DONE:
            return
        if closing():
            raise _Stop("cancelled", "StableNew is closing")
        if job_running():
            raise _Stop("cancelled", "a job started")
        if status != _SQLITE_OK:
            busy_steps += 1
            if busy_steps > MAX_BUSY_STEPS:
                raise _Stop("failed", "the database stayed locked")
            return
        copied = total - remaining
        if (
            copied_before is not None and copied <= copied_before
        ):  # SQLite started over: someone wrote
            restarts += 1
            if restarts > MAX_RESTARTS:
                raise _Stop("failed", "the database kept changing while it was copied")
        copied_before = copied

    source = _open_read_only(database)
    try:
        target = sqlite3.connect(target_path)
        try:
            source.backup(target, pages=pages, progress=progress, sleep=BUSY_PAUSE_SECONDS)
            # The pages say WAL; turn the copy into one self-contained file with no -wal or -shm beside it.
            target.execute("PRAGMA journal_mode = DELETE")
        finally:
            target.close()
    finally:
        source.close()


def _remove_partials(folder: Path, stem: str) -> None:
    """Left by a crash or a kill; never a verified copy."""

    for path in folder.glob(f"{stem}-*.sqlite3.partial*"):
        _unlink(path)


def _prune(database: Path, just_made: Path) -> None:
    """Keep ``KEEP_COPIES``; the copy just made stays even if the clock went backwards."""

    others = [item.path for item in verified_backups(database) if item.path != just_made]
    for path in others[KEEP_COPIES - 1 :]:
        _unlink(path)


def _unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove %s", path, exc_info=True)
