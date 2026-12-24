"""OFF-PC-COPY-2: put the Motion Library and the newest verified job database backup in the off-PC folder.

``src/app/job_database_care.py`` runs both on the worker that copies the user data there
(``src/app/user_data_backup.copy_off_pc``). They only read this PC's files and only write below the chosen folder, which
is never created. The only files deleted there are this module's own: half-written ``.stablenew.partial`` files,
``library.json`` versions and database copies beyond the newest few.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

from src.app.user_data_backup import (
    OFF_PC_FREE_BYTES,
    _Cancelled,
    _copy_bytes,
    _digest,
    _is_link,
    _JobStarted,
    _long,
    _off_pc_destination,
    _watch,
)
from src.queue.job_database_backup import BackupOutcome, all_verified_backups, verified_backups

OFF_PC_LIBRARY_FOLDER_NAME = "StableNew-motion-library"
OFF_PC_DATABASE_FOLDER_NAME = "StableNew-job-database"
LIBRARY_VERSIONS_FOLDER_NAME = "library-versions"
KEEP_LIBRARY_VERSIONS = 7
KEEP_OFF_PC_DATABASES = 2
PART_SUFFIX = ".stablenew.partial"  # a file this module is writing off the PC
MTIME_SLACK_NS = 2_000_000_000  # some shares and drives keep file times only to two seconds
_STAMP_FORMAT = "%Y%m%dT%H%M%SZ"
_LIBRARY_VERSION = re.compile(r"library-\d{8}T\d{6}Z\.json")
# The half-written files of the library copy: its listing, a version of it, or a file named by its SHA-256.
_LIBRARY_PART = re.compile(
    rf"(library\.json|{_LIBRARY_VERSION.pattern}|[0-9a-f]{{64}}(\.[A-Za-z0-9]+)?){re.escape(PART_SUFFIX)}"
)


def copy_motion_library_off_pc(
    database: Path,
    folder: str,
    library_root: str,
    *,
    job_running: Callable[[], bool] = lambda: False,
    closing: Callable[[], bool] = lambda: False,
    off_disk_dir: Path | None = None,
    now: datetime | None = None,
) -> BackupOutcome:
    """Bring ``StableNew-motion-library`` in ``folder`` up to date with the library at ``library_root``.

    ``library.json``, ``managed/`` and ``thumbs/``; only new or changed files are written, each read back and compared by
    SHA-256. A file counts as unchanged when the copy there has its size and file time, so it is not read again. Nothing
    there is deleted except this module's own ``.stablenew.partial`` files and ``library.json`` versions beyond the newest
    ``KEEP_LIBRARY_VERSIONS``. ``library.json`` is written last, and only when every file was copied. ``detail`` names
    the clips that are only linked: their files are not copied.
    """

    chosen = _off_pc_destination(database, folder, job_running, closing, off_disk_dir)
    if isinstance(chosen, BackupOutcome):
        return chosen
    if not library_root:
        return BackupOutcome("waiting", "no Motion Library folder is chosen")

    from src.video.motion_library.models import LOCATOR_LINKED
    from src.video.motion_library.store import MANAGED_DIR, MANIFEST_NAME, THUMBS_DIR

    root = Path(library_root)
    if not root.is_dir():
        return BackupOutcome("missing", f"the Motion Library folder {root} cannot be reached")
    target = chosen / OFF_PC_LIBRARY_FOLDER_NAME
    here, there = root.resolve(), target.resolve()
    if here.is_relative_to(there) or there.is_relative_to(here):
        return BackupOutcome(
            "failed", f"{folder} holds the Motion Library itself; name another one"
        )
    stop = _watch(closing, job_running)
    try:
        try:
            listing = (
                root / MANIFEST_NAME
            ).read_bytes()  # before the files: it names none added later
        except FileNotFoundError:
            return BackupOutcome("waiting", "the Motion Library is empty")
        linked: list[str] = []
        named: list[tuple[str, str]] = []
        for record in json.loads(listing.decode("utf-8"))["assets"]:
            if record["locator"]["mode"] == LOCATOR_LINKED:
                linked.append(str(record.get("name") or record.get("asset_id")))
            else:
                named.append((MANAGED_DIR, str(record["locator"]["path"])))
            if record.get("thumbnail"):
                named.append((THUMBS_DIR, str(record["thumbnail"])))

        changed: list[tuple[str, Path, os.stat_result]] = []
        for sub in (MANAGED_DIR, THUMBS_DIR):
            source = root / sub
            for path in sorted(source.iterdir()) if source.is_dir() else []:
                if path.name.endswith(".partial") or _is_link(path) or not path.is_file():
                    continue
                info = _long(path).stat()
                if not _unchanged(info, _long(target / sub / path.name)):
                    changed.append((sub, path, info))
        current = target / MANIFEST_NAME
        listed = current.is_file() and current.read_bytes() == listing
        needed = sum(info.st_size for _sub, _path, info in changed) + 2 * len(listing)

        target.mkdir(exist_ok=True)  # never parents: a share that went away is not created again
        versions = target / LIBRARY_VERSIONS_FOLDER_NAME
        for part in (target, target / MANAGED_DIR, target / THUMBS_DIR, versions):
            part.mkdir(exist_ok=True)
            _remove_part_files(part, _LIBRARY_PART)
        if shutil.disk_usage(target).free < needed + OFF_PC_FREE_BYTES:
            gigabytes = (needed + OFF_PC_FREE_BYTES) / 1e9
            return BackupOutcome(
                "low_disk", f"{folder} needs {gigabytes:.1f} GB free for the Motion Library"
            )

        failed = []
        for sub, path, info in changed:
            if stop():
                raise _Cancelled
            try:
                _put_file(path, target / sub / path.name, stop, mtime_ns=info.st_mtime_ns)
            except OSError as exc:
                failed.append(f"{sub}/{path.name} ({exc.strerror or exc})")
        if failed:  # library.json stays as it was: it never names a file that did not arrive
            more = f" and {len(failed) - 5} more" if len(failed) > 5 else ""
            return BackupOutcome("failed", f"not copied to {folder}: {', '.join(failed[:5])}{more}")
        if not listed:
            stamp = f"{(now or datetime.now(UTC)).astimezone(UTC):{_STAMP_FORMAT}}"
            version = versions / f"library-{stamp}.json"
            _put_bytes(listing, version, stop)
            _put_bytes(listing, current, stop)
            _prune_versions(versions, version)
        absent = [
            f"{sub}/{name}" for sub, name in named if not _long(target / sub / name).is_file()
        ]
    except _Cancelled:
        return BackupOutcome("cancelled", "StableNew is closing")
    except _JobStarted:
        return BackupOutcome("busy", "a job started")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return BackupOutcome("failed", f"the Motion Library copy to {folder} failed: {exc}")

    notes = []
    if linked:
        more = f" and {len(linked) - 5} more" if len(linked) > 5 else ""
        notes.append(
            f"{len(linked)} clips are only linked and their files are not copied: "
            f"{', '.join(linked[:5])}{more}"
        )
    if absent:
        notes.append(f"{len(absent)} files the library names are not on this PC: {absent[0]}")
    status = "made" if changed or not listed else "recent"
    return BackupOutcome(status, "; ".join(notes), target)


def copy_job_database_off_pc(
    database: Path,
    folder: str,
    *,
    job_running: Callable[[], bool] = lambda: False,
    closing: Callable[[], bool] = lambda: False,
    off_disk_dir: Path | None = None,
) -> BackupOutcome:
    """Put the newest verified job database backup in ``StableNew-job-database``, keeping two there.

    Never the live file. A copy that is there with the backup's name and size was checked when it was written and is not
    read again.
    """

    chosen = _off_pc_destination(database, folder, job_running, closing, off_disk_dir)
    if isinstance(chosen, BackupOutcome):
        return chosen
    backups = all_verified_backups(database, off_disk_dir)
    if not backups:
        return BackupOutcome("no_backup", "there is no verified job database backup yet")
    source = backups[0].path
    target = chosen / OFF_PC_DATABASE_FOLDER_NAME
    final = target / source.name
    stop = _watch(closing, job_running)
    try:
        size = source.stat().st_size
        if final.is_file() and final.stat().st_size == size:
            return BackupOutcome("recent", "", final)
        target.mkdir(exist_ok=True)
        own_part = re.compile(
            rf"{re.escape(database.stem)}-\d{{8}}T\d{{6}}Z\.sqlite3{re.escape(PART_SUFFIX)}"
        )
        _remove_part_files(target, own_part)
        if shutil.disk_usage(target).free < size + OFF_PC_FREE_BYTES:
            gigabytes = (size + OFF_PC_FREE_BYTES) / 1e9
            return BackupOutcome(
                "low_disk", f"{folder} needs {gigabytes:.1f} GB free for the job database"
            )
        _put_file(source, final, stop)
        others = [item.path for item in verified_backups(database, target) if item.path != final]
        for path in others[KEEP_OFF_PC_DATABASES - 1 :]:
            _remove_file(path)
    except _Cancelled:
        return BackupOutcome("cancelled", "StableNew is closing")
    except _JobStarted:
        return BackupOutcome("busy", "a job started")
    except OSError as exc:
        return BackupOutcome("failed", f"the job database copy to {folder} failed: {exc}")
    return BackupOutcome("made", "", final)


def _unchanged(info: os.stat_result, there: Path) -> bool:
    try:
        other = there.stat()
    except FileNotFoundError:
        return False
    same_time = abs(other.st_mtime_ns - info.st_mtime_ns) <= MTIME_SLACK_NS
    return other.st_size == info.st_size and same_time


def _put_file(
    source: Path, final: Path, stop: Callable[[], bool], *, mtime_ns: int | None = None
) -> None:
    """Copy through a ``.stablenew.partial`` file, which gets the final name once it reads back the same."""

    partial = _long(final.with_name(final.name + PART_SUFFIX))
    try:
        _size, digest = _copy_bytes(_long(source), partial, stop)
        _publish(partial, _long(final), digest, stop, mtime_ns)
    finally:
        _remove_file(partial)


def _put_bytes(data: bytes, final: Path, stop: Callable[[], bool]) -> None:
    partial = _long(final.with_name(final.name + PART_SUFFIX))
    try:
        partial.write_bytes(data)
        _publish(partial, _long(final), hashlib.sha256(data).hexdigest(), stop, None)
    finally:
        _remove_file(partial)


def _publish(
    partial: Path, final: Path, digest: str, stop: Callable[[], bool], mtime_ns: int | None
) -> None:
    if _digest(partial, stop) != digest:
        raise OSError(f"{final.name} was not written correctly")
    if mtime_ns is not None:
        os.utime(partial, ns=(mtime_ns, mtime_ns))
    os.replace(partial, final)


def _remove_file(path: Path) -> None:
    """Delete one file this module wrote; never a folder or a link."""

    with suppress(OSError):
        if not _is_link(path) and path.is_file():
            path.unlink()


def _remove_part_files(folder: Path, own: re.Pattern[str]) -> None:
    """Remove half-written files left by a crash, a kill or a share that went away."""

    for path in folder.iterdir():
        if own.fullmatch(path.name):
            _remove_file(path)


def _prune_versions(folder: Path, just_made: Path) -> None:
    others = sorted(
        (
            path
            for path in folder.iterdir()
            if _LIBRARY_VERSION.fullmatch(path.name) and path.name != just_made.name
        ),
        reverse=True,
    )
    for path in others[KEEP_LIBRARY_VERSIONS - 1 :]:
        _remove_file(path)
