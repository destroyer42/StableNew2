"""USER-DATA-BACKUP: one dated copy a day of the user data that exists only on this PC.

``src/app/job_database_care.py`` runs it on its worker, after the job database's own pass. It copies prompt packs,
recipes, settings, ratings, the phone ledger with its pairing files and the private catalogue into a folder of its own
(``user-data-<UTC stamp>``) beside the job database copies. It only reads the sources.

Only the file types in ``COPIED_SUFFIXES`` are copied, so pictures, clips and models never are. SQLite files go through
the backup API (``copy_and_check``), everything else byte for byte: the DPAPI files stay encrypted, nothing is decrypted
and no file content is logged. The folder gets its final name only once it is complete and has its ``manifest.json``.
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
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from src.queue.job_database_backup import (
    KEEP_OFF_DISK_COPIES,
    MIN_AGE,
    BackupOutcome,
    backup_folder,
    copy_and_check,
)
from src.utils.atomic_io import atomic_write_text

logger = logging.getLogger(__name__)

FOLDER_NAME = "user-data"
MANIFEST_NAME = "manifest.json"
KEEP_LOCAL_COPIES = 2  # on C:, used only while the second drive cannot be
MAX_FILE_BYTES = 1_500_000_000  # the phone ledger was about 0.5 GB in December 2026
MAX_COPY_BYTES = 2_000_000_000
_SQLITE_SUFFIXES = frozenset({".sqlite3", ".sqlite", ".db"})
COPIED_SUFFIXES = _SQLITE_SUFFIXES | frozenset(
    ".json .jsonl .txt .csv .yaml .yml .md .html .py .zip .dpapi".split()
)
_STAMP_FORMAT = "%Y%m%dT%H%M%SZ"
_OWN_FOLDER = re.compile(r"user-data-(\d{8}T\d{6}Z)(\.partial)?")
_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class Source:
    """A folder (copied with its subfolders) or one file, kept under ``label`` in the copy."""

    label: str
    path: Path


class _Cancelled(Exception):
    pass


def default_sources(repo_root: Path | None = None) -> list[Source]:
    """The user's own data, small and irreplaceable first: the size bound then drops the ledger before them."""

    from src.generation_profiles.store import GenerationProfileStore
    from src.prompting.global_prompt_paths import resolve_global_prompt_dir
    from src.promptpacks.paths import resolve_prompt_pack_dir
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
        Source("photo-optimize", workspace.photo_optimize_root(create=False)),
        Source("photo-optimize-old", workspace.legacy_photo_optimize_root()),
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
    problem = ""
    try:
        if remote is not None:
            # Never create the drive's top folder: a missing D: must not make a stray tree.
            if not remote.parent.is_dir():
                problem = f"the second drive folder {remote.parent} is missing"
            else:
                outcome = _write_copy(
                    remote, name, sources, closing, max_file_bytes, max_copy_bytes
                )
                if outcome.status == "made":
                    _prune(remote, outcome.path, keep_off_disk)
                    return outcome
                if outcome.status == "cancelled":
                    return outcome
                problem = outcome.detail
        outcome = _write_copy(local, name, sources, closing, max_file_bytes, max_copy_bytes)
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
    max_file_bytes: int,
    max_copy_bytes: int,
) -> BackupOutcome:
    partial = folder / f"{name}.partial"
    final = folder / name
    try:
        folder.mkdir(parents=True, exist_ok=True)
        _restrict(folder)
        for leftover in folder.iterdir():  # from a crash or a kill
            match = _OWN_FOLDER.fullmatch(leftover.name)
            if match and match.group(2):
                _remove(leftover)

        files: list[tuple[str, Path, int]] = []
        skipped: list[dict[str, str]] = []
        total = 0
        for source in sources:
            for relative, path, size in _files(source):
                if path.suffix.lower() in _SQLITE_SUFFIXES:
                    wal = path.with_name(path.name + "-wal")
                    size += wal.stat().st_size if wal.exists() else 0
                if size > max_file_bytes or total + size > max_copy_bytes:
                    reason = f"{size / 1e6:.0f} MB is over the size limit"
                    skipped.append({"file": relative, "reason": reason})
                    continue
                total += size
                files.append((relative, path, size))
        if not files and not skipped:
            return BackupOutcome("failed", "no user data was found to copy")
        free = shutil.disk_usage(folder).free
        if free < 2 * total:
            return BackupOutcome(
                "low_disk",
                f"{free / 1e9:.1f} GB is free in {folder}; the user data copy needs {2 * total / 1e9:.1f} GB",
            )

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


def _files(source: Source) -> list[tuple[str, Path, int]]:
    """``(name in the copy, path, size)`` of every file to copy. Links and junctions are not followed."""

    found: list[tuple[str, Path, int]] = []

    def add(path: Path, relative: str) -> None:
        if path.suffix.lower() in COPIED_SUFFIXES and not _is_link(path):
            try:
                found.append((relative, path, path.stat().st_size))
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
        digest = hashlib.sha256()
        with target.open("rb") as copied:
            while chunk := copied.read(_CHUNK):
                digest.update(chunk)
        return target.stat().st_size, digest.hexdigest()
    digest = hashlib.sha256()
    size = 0
    with source.open("rb") as original, target.open("wb") as copied:
        while chunk := original.read(_CHUNK):
            copied.write(chunk)
            digest.update(chunk)
            size += len(chunk)
    return size, digest.hexdigest()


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
        _remove(path)


def _remove(path: Path) -> None:
    if not path.is_dir() or _is_link(path):
        return
    try:
        whole = os.path.abspath(path)  # prefixed so that long names inside can be removed too
        shutil.rmtree("\\\\?\\" + whole if os.name == "nt" else whole)
    except OSError:
        logger.warning("Could not remove %s", path, exc_info=True)
