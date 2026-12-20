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
KEEP_COPIES = 2  # in state/backups when there is no second drive to hold the history
# BACKUP-OFF-DISK: with a second drive the history lives there and C: keeps only the newest copy for a fast restore.
OFF_DISK_DIR = Path(
    "D:/StableNew-Backups/daily"
)  # only a value: nothing touches it until back_up is given it
KEEP_OFF_DISK_COPIES = 7  # about 4.5 GB each in December 2026; D: had about 211 GB free
KEEP_LOCAL_COPIES_WITH_OFF_DISK = 1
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


def verified_backups(database: Path, folder: Path | None = None) -> list[VerifiedBackup]:
    """Newest first, in ``folder`` (default ``state/backups``). A file gets its final name only after its copy passed
    ``quick_check``. Only ``<stem>-<stamp>.sqlite3`` names count, so no other file in a shared folder is ever listed."""

    pattern = re.compile(rf"{re.escape(database.stem)}-(\d{{8}}T\d{{6}}Z)\.sqlite3")
    found = []
    try:
        for path in (folder or backup_folder(database)).iterdir():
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


def all_verified_backups(database: Path, off_disk_dir: Path | None = None) -> list[VerifiedBackup]:
    """Newest first, in ``state/backups`` and in ``off_disk_dir`` (a missing folder counts as empty)."""

    found = verified_backups(database, off_disk_dir) if off_disk_dir is not None else []
    found += verified_backups(
        database
    )  # the stable sort keeps the second drive's copy first on a tie
    return sorted(found, key=lambda item: item.made, reverse=True)


def failed_check_warning(database: Path, detail: str, off_disk_dir: Path | None = None) -> str:
    """What the operator is told when the database fails its check."""

    backups = all_verified_backups(database, off_disk_dir)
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


C_ONLY_NOTICE_AFTER = timedelta(hours=48)


def c_only_notice(
    database: Path, off_disk_dir: Path | None, now: datetime | None = None
) -> str | None:
    """BACKUP-C-ONLY-NOTICE: the line to show when no copy has reached the second drive for over 48 hours.

    Reads file names only. ``None`` while the newest second-drive copy is under 48 hours old, and while there is no
    backup at all (nothing to warn about yet). With backups on C: and none ever on the second drive, two or more
    C: copies are enough: they are a day apart, so the drive has been missed at least twice. Warn, never block.
    The text names no drive letter and no path: it also goes to the phone.
    """

    now = now or datetime.now(UTC)
    if off_disk_dir is None:
        return None
    on_d = verified_backups(database, off_disk_dir)
    on_c = verified_backups(database)
    if on_d:
        age = now - on_d[0].made
        if age <= C_ONLY_NOTICE_AFTER:
            return None
        since = f"for {int(age.total_seconds() // 3600)} hours"
    elif len(on_c) >= 2 or (on_c and now - on_c[-1].made > C_ONLY_NOTICE_AFTER):
        since = "yet"
    else:
        return None
    return (
        f"The job database backup has no copy on the second drive {since}; it is on the main drive only. "
        "Check that the second drive is connected and has free space."
    )


def back_up(
    database: Path,
    *,
    job_running: Callable[[], bool],
    closing: Callable[[], bool] = lambda: False,
    now: datetime | None = None,
    pages: int = PAGES_PER_STEP,
    off_disk_dir: Path | None = None,
    keep_off_disk: int = KEEP_OFF_DISK_COPIES,
) -> BackupOutcome:
    """Make one verified copy if one is due. Long-running: call it on a background thread.

    The copy stops between two steps when a job starts or the application closes. A finished copy is still checked when a
    job starts, because the check reads only the copy.

    With ``off_disk_dir`` the copy is made in ``state/backups`` first and then copied (and checked again) to
    ``off_disk_dir``, which keeps ``keep_off_disk`` copies while ``state/backups`` keeps only the newest. If the second
    drive cannot be used (its parent folder is missing, too little room, a failed copy) the copy stays on C: as before,
    the two newest are kept there, and ``detail`` of the ``made`` outcome says why. ``None`` means C: only.
    """

    if closing():
        return BackupOutcome("cancelled", "StableNew is closing")
    if job_running():
        return BackupOutcome("busy", "a job is running")
    now = now or datetime.now(UTC)
    existing = all_verified_backups(database, off_disk_dir)
    if existing and abs(now - existing[0].made) < MIN_AGE:
        return BackupOutcome("recent", "the newest backup is less than a day old", existing[0].path)

    folder = backup_folder(database)
    name = f"{database.stem}-{now.astimezone(UTC):{_STAMP_FORMAT}}.sqlite3"
    final = folder / name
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
    if outcome.status != "made":
        return outcome
    if off_disk_dir is None:
        _prune(database, final, folder, KEEP_COPIES)
        return outcome

    problem = _copy_off_disk(final, off_disk_dir / name, size, closing)
    if problem:
        message = f"{problem}; the backup is only on drive C: {final}"
        logger.warning("Job database backup not copied to the second drive: %s", message)
        _prune(database, final, folder, KEEP_COPIES)
        return BackupOutcome("made", message, final)
    _prune(database, off_disk_dir / name, off_disk_dir, keep_off_disk)
    _prune(database, final, folder, KEEP_LOCAL_COPIES_WITH_OFF_DISK)
    return BackupOutcome("made", "", off_disk_dir / name)


def _copy_off_disk(source: Path, final: Path, size: int, closing: Callable[[], bool]) -> str:
    """Copy a checked backup to the second drive and check the copy. Returns why it could not, or ``""``."""

    folder = final.parent
    if (
        not folder.parent.is_dir()
    ):  # never create the drive's top folder: a missing D: must not make a stray tree
        return f"the second drive folder {folder.parent} is missing"
    partial = final.with_name(final.name + ".partial")
    try:
        folder.mkdir(exist_ok=True)
        _remove_partials(folder, final.name.rsplit("-", 1)[0])
        free = shutil.disk_usage(folder).free
        if free < 2 * size:
            return (
                f"{free / 1e9:.1f} GB is free in {folder}; a backup needs {2 * size / 1e9:.1f} GB "
                "(twice the database size)"
            )
        shutil.copyfile(source, partial)
        check = check_database(partial, should_stop=closing)
        if check.ok is not True:
            return f"the copy in {folder} failed its check: {check.detail or 'it could not be checked'}"
        os.replace(partial, final)
    except OSError as exc:
        return f"the copy to {folder} failed: {exc}"
    finally:
        _unlink(partial)
    return ""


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


def _prune(database: Path, just_made: Path, folder: Path, keep: int) -> None:
    """Keep ``keep`` copies in ``folder``; the copy just made stays even if the clock went backwards.

    Only ``<stem>-<stamp>.sqlite3`` files are listed, so nothing else in ``folder`` is ever deleted."""

    others = [item.path for item in verified_backups(database, folder) if item.path != just_made]
    for path in others[max(keep, 1) - 1 :]:
        _unlink(path)


def _unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove %s", path, exc_info=True)
