"""USER-DATA-BACKUP: one dated copy a day of the user data that exists only on this PC.

``src/app/job_database_care.py`` runs it on its worker, after the job database's own pass. It copies prompt packs,
recipes, settings, ratings, the phone ledger with its pairing files and the private catalogue into a folder of its own
(``user-data-<UTC stamp>``) beside the job database copies. It only reads the sources.

Only the file types in ``COPIED_SUFFIXES`` are copied, plus the owner's own source pictures where a ``Source`` says so;
generated pictures, clips and models never are. A picture unchanged since the previous copy is hard linked to it, so
every dated folder is complete while only new or changed pictures are written. SQLite files go through
the backup API (``copy_and_check``), everything else byte for byte: the DPAPI files stay encrypted, nothing is decrypted
and no file content is logged. The folder gets its final name only once it is complete and has its ``manifest.json``.

``copy_off_pc`` then puts the newest complete copy in the folder named by the ``user_data_off_pc_dir`` setting (empty:
off). ``copy_motion_library_off_pc`` and ``copy_job_database_off_pc`` (OFF-PC-COPY-2) put the Motion Library and the
newest verified job database backup beside it. They only write to a folder the PC can already reach; there is no upload
code.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.queue.job_database_backup import (
    KEEP_OFF_DISK_COPIES,
    MIN_AGE,
    BackupOutcome,
    all_verified_backups,
    backup_folder,
    copy_and_check,
    verified_backups,
)
from src.utils.atomic_io import atomic_write_text

logger = logging.getLogger(__name__)

FOLDER_NAME = "user-data"
MANIFEST_NAME = "manifest.json"
KEEP_LOCAL_COPIES = 2  # on C:, used only while the second drive cannot be
MAX_FILE_BYTES = 1_500_000_000  # the phone ledger was about 0.5 GB in December 2026
MAX_COPY_BYTES = 2_000_000_000  # without the pictures, which have their own bound
MAX_PICTURE_BYTES = 5_000_000_000  # the source pictures were about 0.12 GB in December 2026
OFF_PC_SETTING = "user_data_off_pc_dir"
OFF_PC_FOLDER_NAME = "StableNew-user-data"
KEEP_OFF_PC_COPIES = 1
OFF_PC_FREE_BYTES = 1_000_000_000  # left free on the off-PC folder's drive
OFF_PC_LIBRARY_FOLDER_NAME = "StableNew-motion-library"
OFF_PC_DATABASE_FOLDER_NAME = "StableNew-job-database"
LIBRARY_VERSIONS_FOLDER_NAME = "library-versions"
KEEP_LIBRARY_VERSIONS = 7
KEEP_OFF_PC_DATABASES = 2
PART_SUFFIX = ".stablenew.partial"  # a file this module is writing off the PC
MTIME_SLACK_NS = 2_000_000_000  # some shares and drives keep file times only to two seconds
JOB_LOOK_SECONDS = 1.0  # how often a long copy asks whether a job has started
_LIBRARY_VERSION = re.compile(r"library-\d{8}T\d{6}Z\.json")
# The half-written files of the library copy: its listing, a version of it, or a file named by its SHA-256.
_LIBRARY_PART = re.compile(
    rf"(library\.json|{_LIBRARY_VERSION.pattern}|[0-9a-f]{{64}}(\.[A-Za-z0-9]+)?){re.escape(PART_SUFFIX)}"
)
_SQLITE_SUFFIXES = frozenset({".sqlite3", ".sqlite", ".db"})
COPIED_SUFFIXES = _SQLITE_SUFFIXES | frozenset(
    ".json .jsonl .txt .csv .yaml .yml .md .html .py .zip .dpapi".split()
)
PICTURE_SUFFIXES = frozenset(".png .jpg .jpeg .webp .bmp .gif .tif .tiff .heic .heif".split())
_STAMP_FORMAT = "%Y%m%dT%H%M%SZ"
_OWN_FOLDER = re.compile(r"user-data-(\d{8}T\d{6}Z)(\.partial)?")
_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class Source:
    """A folder (copied with its subfolders) or one file, kept under ``label`` in the copy.

    ``pictures``: "" copies none; "all" every picture; "originals" only Photo Optimize's imported photos
    (``assets/<id>/original/``), not the results beside them.
    """

    label: str
    path: Path
    pictures: str = ""

    def takes_picture(self, path: Path) -> bool:
        if self.pictures == "originals":
            parts = path.relative_to(self.path).parts
            return len(parts) == 4 and parts[0] == "assets" and parts[2] == "original"
        return self.pictures == "all" and path.suffix.lower() in PICTURE_SUFFIXES


class _Cancelled(Exception):
    pass


class _JobStarted(Exception):
    pass


def _watch(closing: Callable[[], bool], job_running: Callable[[], bool]) -> Callable[[], bool]:
    """``closing`` for the block loops of a long copy, which also stops it when a job starts."""

    next_look = 0.0

    def stop() -> bool:
        nonlocal next_look
        if closing():
            return True
        if time.monotonic() >= next_look:
            next_look = time.monotonic() + JOB_LOOK_SECONDS
            if job_running():
                raise _JobStarted
        return False

    return stop


def default_sources(repo_root: Path | None = None) -> list[Source]:
    """The user's own data, small and irreplaceable first: the size bound then drops the ledger before them."""

    from src.generation_profiles.store import GenerationProfileStore
    from src.prompting.global_prompt_paths import resolve_global_prompt_dir
    from src.promptpacks.paths import resolve_prompt_pack_dir
    from src.review.archive import configured_output_root
    from src.state.workspace_paths import WorkspacePaths
    from src.utils.settings_storage import resolve_settings_dir

    root = repo_root or Path(__file__).resolve().parents[2]
    workspace = WorkspacePaths(root)
    packs = resolve_prompt_pack_dir()
    sources = [
        Source("settings", resolve_settings_dir()),
        Source("global-prompts", resolve_global_prompt_dir()),
        Source("recipes", GenerationProfileStore().root),
        Source("prompt-packs", packs),
        Source("prompt-packs-quarantine", packs.with_name(packs.name + "-Quarantine")),
        Source("prompt-packs-migration", packs.parent / "PromptPack-Migration-Backup"),
        Source("private-catalogue", _primary_checkout(root) / "docs" / "private"),
        Source("learning", workspace.learning_discovered_root(create=False)),
        Source("photo-optimize", workspace.photo_optimize_root(create=False), "originals"),
        Source("photo-optimize-old", workspace.legacy_photo_optimize_root(), "originals"),
        Source("phone-uploads", configured_output_root() / "phone_uploads", "all"),
        Source(
            "identity-references",
            workspace.state_dir(create=False) / "identity_references",
            "all",
        ),
    ]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        data = Path(local) / "StableNew"
        sources += [
            Source("storyboard-trees", data / "storyboard_trees"),
            Source("motion-library", data / "motion_library.json"),
            Source("motion-conversion", data / "motion_conversion.json"),
            Source("pairing-desktop", data / "operator-desktop.dpapi"),
            Source("pairing-phone", data / "operator-phone.dpapi"),
            Source("review-gateway", data / "review-gateway"),
        ]
    return sources


def _primary_checkout(root: Path) -> Path:
    """The app may run from a linked worktree; ``docs/private`` is untracked and stays in the main checkout."""

    try:
        text = (root / ".git").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):  # a normal checkout: .git is a folder
        return root
    if not text.startswith("gitdir:"):
        return root
    git_dir = Path(text.removeprefix("gitdir:").strip())  # <main>/.git/worktrees/<name>
    if git_dir.parent.name != "worktrees" or git_dir.parent.parent.name != ".git":
        return root
    return git_dir.parent.parent.parent


def copies(folder: Path) -> list[tuple[datetime, Path]]:
    """Complete copies in ``folder``, newest first."""

    found = []
    try:
        for path in folder.iterdir():
            match = _OWN_FOLDER.fullmatch(path.name)
            if match is None or match.group(2) or not (path / MANIFEST_NAME).is_file():
                continue
            try:
                made = datetime.strptime(match.group(1), _STAMP_FORMAT).replace(tzinfo=UTC)
            except ValueError:
                continue
            found.append((made, path))
    except OSError:
        return []
    return sorted(found, reverse=True)


def back_up_user_data(
    database: Path,
    sources: Sequence[Source],
    *,
    job_running: Callable[[], bool] = lambda: False,
    closing: Callable[[], bool] = lambda: False,
    now: datetime | None = None,
    off_disk_dir: Path | None = None,
    max_file_bytes: int = MAX_FILE_BYTES,
    max_copy_bytes: int = MAX_COPY_BYTES,
    keep_off_disk: int = KEEP_OFF_DISK_COPIES,
    max_picture_bytes: int = MAX_PICTURE_BYTES,
) -> BackupOutcome:
    """Make one copy if one is due. Long-running: call it on a background thread.

    ``off_disk_dir`` is the job database's second-drive folder; this copy goes into ``user-data`` beside it, and into
    ``state/backups/user-data`` when that drive cannot be used. ``detail`` of a ``made`` outcome names what was left
    out and why.
    """

    if closing():
        return BackupOutcome("cancelled", "StableNew is closing")
    if job_running():
        return BackupOutcome("busy", "a job is running")
    now = now or datetime.now(UTC)
    local = backup_folder(database) / FOLDER_NAME
    remote = off_disk_dir.parent / FOLDER_NAME if off_disk_dir is not None else None
    existing = sorted(copies(local) + (copies(remote) if remote else []), reverse=True)
    if existing and abs(now - existing[0][0]) < MIN_AGE:
        return BackupOutcome("recent", "the newest copy is less than a day old", existing[0][1])

    name = f"user-data-{now.astimezone(UTC):{_STAMP_FORMAT}}"
    bounds = (max_file_bytes, max_copy_bytes, max_picture_bytes)
    problem = ""
    try:
        if remote is not None:
            # Never create the drive's top folder: a missing D: must not make a stray tree.
            if not remote.parent.is_dir():
                problem = f"the second drive folder {remote.parent} is missing"
            else:
                outcome = _write_copy(remote, name, sources, closing, bounds)
                if outcome.status == "made":
                    _prune(remote, outcome.path, keep_off_disk)
                    return outcome
                if outcome.status == "cancelled":
                    return outcome
                problem = outcome.detail
        outcome = _write_copy(local, name, sources, closing, bounds)
    except _Cancelled:
        return BackupOutcome("cancelled", "StableNew is closing")
    if outcome.status != "made":
        return outcome
    _prune(local, outcome.path, KEEP_LOCAL_COPIES)
    if not problem:
        return outcome
    detail = f"{problem}; the copy is only on drive C: {outcome.path}"
    return BackupOutcome("made", "; ".join(filter(None, [detail, outcome.detail])), outcome.path)


def _write_copy(
    folder: Path,
    name: str,
    sources: Sequence[Source],
    closing: Callable[[], bool],
    bounds: tuple[int, int, int],
) -> BackupOutcome:
    max_file_bytes, max_copy_bytes, max_picture_bytes = bounds
    partial = folder / f"{name}.partial"
    final = folder / name
    try:
        folder.mkdir(parents=True, exist_ok=True)
        _restrict(folder)
        _remove_partials(folder)

        files: list[tuple[str, Path, int]] = []
        pictures: list[tuple[str, Path, int]] = []
        skipped: list[dict[str, str]] = []
        total = picture_total = 0
        for source in sources:
            for relative, path, size, is_picture in _files(source):
                if path.suffix.lower() in _SQLITE_SUFFIXES:
                    wal = path.with_name(path.name + "-wal")
                    size += wal.stat().st_size if wal.exists() else 0
                used, bound = (
                    (picture_total, max_picture_bytes) if is_picture else (total, max_copy_bytes)
                )
                if size > max_file_bytes or used + size > bound:
                    reason = f"{size / 1e6:.0f} MB is over the size limit"
                    skipped.append({"file": relative, "reason": reason})
                elif is_picture:
                    picture_total += size
                    pictures.append((relative, path, size))
                else:
                    total += size
                    files.append((relative, path, size))
        if not files and not pictures and not skipped:
            return BackupOutcome("failed", "no user data was found to copy")
        free = shutil.disk_usage(folder).free
        if pictures and free < 2 * (total + picture_total):  # never at the cost of the small files
            reason = "not enough free space for the source pictures"
            skipped += [{"file": relative, "reason": reason} for relative, _path, _size in pictures]
            pictures = []
        if free < 2 * total:
            return BackupOutcome(
                "low_disk",
                f"{free / 1e9:.1f} GB is free in {folder}; the user data copy needs {2 * total / 1e9:.1f} GB",
            )

        previous, known = _previous_pictures(folder)
        partial.mkdir()
        entries = []
        for relative, path, _size in files:
            if closing():
                raise _Cancelled
            target = _long(partial / relative)
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                entry = _copy_file(_long(path), target, closing)
            except OSError as exc:
                entry = str(exc.strerror or exc)
            if isinstance(entry, str):
                skipped.append({"file": relative, "reason": entry})
            else:
                entries.append({"file": relative, "size": entry[0], "sha256": entry[1]})
        for relative, path, _size in pictures:
            if closing():
                raise _Cancelled
            try:
                entries.append(
                    _copy_picture(path, partial, relative, previous, known.get(relative), closing)
                )
            except OSError as exc:
                skipped.append({"file": relative, "reason": str(exc.strerror or exc)})
        if not entries:
            return BackupOutcome("failed", _describe(skipped) or "nothing could be copied")
        manifest = {
            "made": name.removeprefix("user-data-"),
            "sources": {source.label: str(source.path) for source in sources},
            "files": entries,
            "skipped": skipped,
        }
        atomic_write_text(partial / MANIFEST_NAME, json.dumps(manifest, indent=1))
        os.replace(partial, final)
    except OSError as exc:
        return BackupOutcome("failed", f"the user data copy to {folder} failed: {exc}")
    finally:
        _remove(partial)
    logger.info("User data backup %s made: %d files", final, len(entries))
    return BackupOutcome("made", _describe(skipped), final)


def _previous_pictures(folder: Path) -> tuple[Path, dict[str, dict[str, Any]]]:
    """The newest complete copy in ``folder`` and its picture entries by name."""

    for _made, path in copies(folder)[:1]:
        try:
            entries = _read_manifest(path)["files"]
            return path, {item["file"]: item for item in entries if "mtime_ns" in item}
        except (OSError, ValueError, KeyError, TypeError):
            logger.warning("The manifest of %s cannot be read; pictures are copied again", path)
    return folder, {}


def _read_manifest(copy: Path) -> dict[str, Any]:
    manifest = json.loads((copy / MANIFEST_NAME).read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError(f"{MANIFEST_NAME} is not a JSON object")
    return manifest


def _copy_picture(
    source: Path,
    partial: Path,
    relative: str,
    previous: Path,
    known: dict[str, Any] | None,
    closing: Callable[[], bool],
) -> dict[str, Any]:
    """The manifest entry of one picture: linked to the previous copy when unchanged, else copied."""

    info = _long(source).stat()
    target = _long(partial / relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    if known and (known.get("size"), known["mtime_ns"]) == (info.st_size, info.st_mtime_ns):
        old = _long(previous / relative)
        try:
            if old.stat().st_size == info.st_size:
                os.link(old, target)
                return dict(known)
        except OSError:
            pass  # gone, or the drive has no hard links: copy it
    size, digest = _copy_bytes(_long(source), target, closing)
    return {"file": relative, "size": size, "sha256": digest, "mtime_ns": info.st_mtime_ns}


def off_pc_folder() -> str:
    """The folder named for the off-PC copy, read from the settings file on every pass; "" is off."""

    from src.utils.settings_storage import SETTINGS_FILENAME, resolve_settings_dir

    try:
        data = json.loads((resolve_settings_dir() / SETTINGS_FILENAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    value = data.get(OFF_PC_SETTING) if isinstance(data, dict) else None
    return value.strip() if isinstance(value, str) else ""


def copy_off_pc(
    database: Path,
    folder: str,
    *,
    job_running: Callable[[], bool] = lambda: False,
    closing: Callable[[], bool] = lambda: False,
    off_disk_dir: Path | None = None,
) -> BackupOutcome:
    """Put the newest complete copy in ``folder`` unless it is there already.

    ``folder`` may be a network share that hangs: call it on a thread nothing waits for. Besides the usual statuses:
    ``off`` (no folder is set), ``missing`` (it cannot be reached now) and ``waiting`` (there is no copy yet). Each file is
    checked against the manifest twice: as it is read here and as it is read back there.
    """

    chosen = _off_pc_destination(database, folder, job_running, closing, off_disk_dir)
    if isinstance(chosen, BackupOutcome):
        return chosen
    homes = [backup_folder(database)] + ([off_disk_dir.parent] if off_disk_dir else [])
    made = sorted((item for home in homes for item in copies(home / FOLDER_NAME)), reverse=True)
    if not made:
        return BackupOutcome("waiting", "there is no user data copy yet")

    newest = made[0][1]
    target = chosen / OFF_PC_FOLDER_NAME
    final = target / newest.name
    if any(path == final for _made, path in copies(target)):
        return BackupOutcome("recent", "the newest copy is already there", final)
    partial = target / f"{newest.name}.partial"
    stop = _watch(closing, job_running)
    try:
        entries = _read_manifest(newest)["files"]
        needed = sum(item["size"] for item in entries)
        target.mkdir(exist_ok=True)
        _remove_partials(target)
        free = shutil.disk_usage(target).free
        if free < needed + OFF_PC_FREE_BYTES:
            return BackupOutcome(
                "low_disk",
                f"{folder} needs {(needed + OFF_PC_FREE_BYTES) / 1e9:.1f} GB free for the copy",
            )
        partial.mkdir()
        for item in entries:
            there = _long(partial / item["file"])
            there.parent.mkdir(parents=True, exist_ok=True)
            read = _copy_bytes(_long(newest / item["file"]), there, stop)
            if read != (item["size"], item["sha256"]):
                return BackupOutcome(
                    "failed", f"{newest / item['file']} no longer matches its manifest"
                )
            if _digest(there, stop) != item["sha256"]:
                return BackupOutcome(
                    "failed", f"{item['file']} was not written correctly to {folder}"
                )
        _copy_bytes(newest / MANIFEST_NAME, partial / MANIFEST_NAME, stop)
        os.replace(partial, final)
    except _Cancelled:
        return BackupOutcome("cancelled", "StableNew is closing")
    except _JobStarted:
        return BackupOutcome("busy", "a job started")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return BackupOutcome("failed", f"the copy to {folder} failed: {exc}")
    finally:
        _remove(partial)
    _prune(target, final, KEEP_OFF_PC_COPIES)
    return BackupOutcome("made", "", final)


def _off_pc_destination(
    database: Path,
    folder: str,
    job_running: Callable[[], bool],
    closing: Callable[[], bool],
    off_disk_dir: Path | None,
) -> Path | BackupOutcome:
    """The chosen off-PC folder, or why nothing can be copied to it now."""

    if not folder:
        return BackupOutcome("off", "no off-PC copy is set")
    if closing():
        return BackupOutcome("cancelled", "StableNew is closing")
    if job_running():
        return BackupOutcome("busy", "a job is running")
    chosen = Path(folder)
    if not chosen.is_absolute():
        return BackupOutcome("failed", f"{folder} is not a full folder path")
    homes = [backup_folder(database)] + ([off_disk_dir.parent] if off_disk_dir else [])
    if any(chosen.absolute().is_relative_to(home.absolute()) for home in homes):
        return BackupOutcome("failed", f"{folder} is this PC's own backup folder; name another one")
    if not chosen.is_dir():  # never created: an unplugged drive must not make a stray folder
        return BackupOutcome("missing", f"{folder} cannot be reached")
    return chosen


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


def _remove_partials(folder: Path) -> None:
    """Remove this module's own half-written folders, left by a crash or a kill."""

    for leftover in folder.iterdir():
        match = _OWN_FOLDER.fullmatch(leftover.name)
        if match and match.group(2):
            _remove(leftover)


def _made_here(copy: Path) -> bool:
    """Whether the manifest in ``copy`` is this module's own and belongs to that folder."""

    try:
        manifest = _read_manifest(copy)
    except (OSError, ValueError):
        return False
    return copy.name == f"user-data-{manifest.get('made')}" and "sources" in manifest


def _long(path: Path) -> Path:
    """Windows refuses paths over 260 characters without this prefix; some record names are that long."""

    if os.name != "nt" or len(os.path.abspath(path)) < 240:
        return path
    return Path("\\\\?\\" + os.path.abspath(path))


def _describe(skipped: list[dict[str, str]]) -> str:
    if not skipped:
        return ""
    named = ", ".join(f"{item['file']} ({item['reason']})" for item in skipped[:5])
    more = f" and {len(skipped) - 5} more, listed in {MANIFEST_NAME}" if len(skipped) > 5 else ""
    return f"not copied: {named}{more}"


def _files(source: Source) -> list[tuple[str, Path, int, bool]]:
    """``(name in the copy, path, size, is a source picture)`` of every file to copy. Links and junctions are not followed."""

    found: list[tuple[str, Path, int, bool]] = []

    def add(path: Path, relative: str) -> None:
        is_picture = source.takes_picture(path)
        if (is_picture or path.suffix.lower() in COPIED_SUFFIXES) and not _is_link(path):
            try:
                found.append((relative, path, _long(path).stat().st_size, is_picture))
            except OSError:
                pass  # removed since it was listed

    if source.path.is_file():
        add(source.path, f"{source.label}/{source.path.name}")
        return found
    for directory, subfolders, names in os.walk(source.path):
        here = Path(directory)
        subfolders[:] = sorted(item for item in subfolders if not _is_link(here / item))
        for item in sorted(names):
            path = here / item
            add(path, f"{source.label}/{path.relative_to(source.path).as_posix()}")
    return found


def _is_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & reparse)


def _copy_file(source: Path, target: Path, closing: Callable[[], bool]) -> tuple[int, str] | str:
    """``(size, sha256)`` of the copy, or why a database could not be copied."""

    if source.suffix.lower() in _SQLITE_SUFFIXES:
        # One step: the phone sync writes the ledger often, which would restart a stepped copy.
        outcome = copy_and_check(source, target, closing=closing, pages=-1)
        if outcome.status == "cancelled":
            raise _Cancelled
        if outcome.status != "made":
            return f"the database copy {outcome.status}: {outcome.detail}"
        return target.stat().st_size, _digest(target, closing)
    return _copy_bytes(source, target, closing)


def _copy_bytes(source: Path, target: Path, closing: Callable[[], bool]) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with source.open("rb") as original, target.open("wb") as copied:
        while chunk := original.read(_CHUNK):
            if closing():
                raise _Cancelled
            copied.write(chunk)
            digest.update(chunk)
            size += len(chunk)
    return size, digest.hexdigest()


def _digest(path: Path, closing: Callable[[], bool]) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(_CHUNK):
            if closing():
                raise _Cancelled
            digest.update(chunk)
    return digest.hexdigest()


def _restrict(folder: Path) -> None:
    """On Windows, give the folder to this user, SYSTEM and Administrators only, as ``%LOCALAPPDATA%`` is.

    A second drive's top folder is usually open to every account on the PC, and the copy holds pairing data.
    """

    user = os.environ.get("USERNAME")
    if os.name != "nt" or not user:
        return
    domain = os.environ.get("USERDOMAIN")
    account = f"{domain}\\{user}" if domain else user
    command = ["icacls", str(folder), "/inheritance:r"]
    for who in (account, "*S-1-5-18", "*S-1-5-32-544"):
        command += ["/grant:r", f"{who}:(OI)(CI)F"]
    try:
        subprocess.run(
            command,
            check=True,
            capture_output=True,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        logger.warning("Could not limit who can read %s", folder, exc_info=True)


def _prune(folder: Path, just_made: Path | None, keep: int) -> None:
    """Delete only complete ``user-data-<stamp>`` folders of ``folder`` beyond the ``keep`` newest."""

    others = [path for _made, path in copies(folder) if path != just_made]
    for path in others[max(keep, 1) - 1 :]:
        if _made_here(path):
            _remove(path)


def _remove(path: Path) -> None:
    # Not _is_link: a synced folder's own directories can carry another kind of reparse point.
    if not path.is_dir() or path.is_symlink() or path.is_junction():
        return
    try:
        whole = os.path.abspath(path)  # prefixed so that long names inside can be removed too
        shutil.rmtree("\\\\?\\" + whole if os.name == "nt" else whole)
    except OSError:
        logger.warning("Could not remove %s", path, exc_info=True)
