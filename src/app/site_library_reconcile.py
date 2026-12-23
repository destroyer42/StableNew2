"""Incremental discovery for one approved Output root."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import stat
from collections.abc import Callable
from pathlib import Path
from threading import Event
from time import time_ns
from typing import Any

from src.app.clip_frames import (
    FRAME_MIME_TYPES,
    is_frame_route,
    is_unrecorded_run_frame,
    recorded_frames,
)
from src.app.site_library_index import LibraryIndex
from src.app.site_media_files import (
    MEDIA_TYPES,
    SiteOutputError,
    inside,
    is_link,
    open_scoped,
)

#: What one full scan reads, newest folders first, so only the oldest files can be left out. Not the paging bound
#: (``SEARCH_LIMIT``): a scan that stopped at 100,000 files never reached the newest run folders (OUTPUT-INDEX-LIMIT).
_ENTRY_LIMIT = 1_000_000
_MEDIA_LIMIT = 500_000
_SETTLE_NS = 800_000_000
_BATCH_SIZE = 128
#: Rows deleted per transaction, and folders named per delete, so no other use of the index waits for all of them.
_PRUNE_BATCH = 1000
_MANIFEST_LIMIT = 8 * 1024 * 1024
#: A generated picture's second record (``stage_artifact_writer``). Never a video's manifest, and there is one
#: for most pictures, so opening them made a full scan three times as long.
_PICTURE_RECORD = ".prompt_optimizer_v3"
#: How a picture stage names its manifest. Such a record stays when its picture is deleted (tens of thousands
#: of them), so without a video file in the folder it is not opened either.
_PICTURE_STAGES = ("txt2img_", "img2img_", "adetailer_", "upscale_")
_PRUNE_FOLDERS = 500
#: For a full scan's connection only. The index is a rebuildable cache, so a commit need not reach the disk before
#: the next one, and a later checkpoint writes a page once for many batches instead of once per batch.
_FULL_SCAN_PRAGMAS = (
    "PRAGMA synchronous=NORMAL",
    "PRAGMA cache_size=-65536",
    "PRAGMA wal_autocheckpoint=16000",
)
_HIDDEN = ".stablenew-library"
_LOG = logging.getLogger(__name__)


def version_of(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def manifest_path(path: Path) -> Path:
    return path.parent / "manifests" / (path.stem + ".json")


def _modified(entry: os.DirEntry[str]) -> int:
    """A listed entry's modification time: on Windows it comes with the listing, so it costs no file call."""

    try:
        return entry.stat(follow_symlinks=False).st_mtime_ns
    except OSError:
        return 0


def _gone(folder: Path) -> bool:
    try:
        folder.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False
    return False


def _temporary(name: str) -> bool:
    stem = Path(name).stem.casefold()
    return name.startswith(".") or stem.endswith((".tmp", ".partial", ".part", ".metadata_tmp"))


class Reconciliation:
    def __init__(self, index: LibraryIndex) -> None:
        self.index = index
        self.directories: dict[Path, int] = {}
        self.unsettled: dict[str, tuple[tuple[int, ...], int]] = {}

    def inventory(
        self,
        cancel: Event,
        ensure_active: Callable[[], None],
        basic: Callable[[Path, str, tuple[int, ...], str], tuple[Any, ...]],
        *,
        full: bool,
    ) -> str:
        """Commit bounded batches. A full scan reads the folders with the newest files first, up to its limits.

        A row is pruned only when its folder was read to the end, its folder no longer exists, or the whole tree
        was read without error.
        """
        root = self.index.root
        self.index.check_root()
        known = self.directories
        targets: list[Path] = []
        listed: dict[Path, tuple[int, int]] = {}
        error = False
        limited = False
        if full:
            found = self._folders(cancel, ensure_active)
            if found is None:
                return "incomplete"
            listed = found
            # The newest folder last: it is popped first.
            targets = sorted(listed, key=lambda folder: listed[folder][1])
        else:
            for folder, stamp in known.items():
                if cancel.is_set():
                    return "incomplete"
                try:
                    info = folder.lstat()
                    if is_link(info) or info.st_mtime_ns != stamp:
                        targets.append(folder)
                        if folder.name == "manifests":
                            targets.append(folder.parent)
                except FileNotFoundError:
                    targets.append(folder.parent)
                except OSError:
                    error = True
            targets.extend((root / relative).parent for relative in self.unsettled)
        if not targets:
            return "error" if error else "complete"

        checked: set[Path] = set()
        updated: dict[Path, int] = {}
        now = time_ns()
        visited = 0
        count = 0
        read = 0
        rows: list[tuple[Any, ...]] = []
        seen: list[tuple[str]] = []
        with self.index.connection() as db:
            if full:
                for pragma in _FULL_SCAN_PRAGMAS:
                    db.execute(pragma)
            db.execute("CREATE TEMP TABLE seen (key TEXT PRIMARY KEY) WITHOUT ROWID")
            if full:
                db.execute("UPDATE status SET state = 'reconciling'")
                db.commit()

            def flush() -> None:
                ensure_active()
                if rows:
                    inside(root, folder)
                    if not os.path.samestat(folder_info, folder.stat()):
                        raise SiteOutputError("media_changed")
                    for row in rows:
                        info = os.lstat(root / row[1])
                        if is_link(info) or json.dumps(version_of(info)) != row[2]:
                            raise SiteOutputError("media_changed")
                self.index.write_rows(db, rows)
                db.executemany("INSERT OR IGNORE INTO seen VALUES (?)", seen)
                db.commit()
                rows.clear()
                seen.clear()

            while targets and not limited:
                if cancel.is_set():
                    return "incomplete"
                ensure_active()
                folder = targets.pop()
                if folder in checked:
                    continue
                checked.add(folder)
                db.execute("DELETE FROM seen")
                folder_key = folder.relative_to(root).as_posix()
                try:
                    inside(root, folder)
                    folder_info = folder.lstat()
                    updated[folder] = folder_info.st_mtime_ns
                    sidecars = self._sidecars(folder)
                    indexed = {
                        row["key"]: (row["version"], row["sidecar"])
                        for row in db.execute(
                            "SELECT key, version, sidecar FROM media WHERE folder = ?",
                            (folder_key,),
                        )
                    }
                    with os.scandir(folder) as scan:
                        entries = list(scan)
                    self._forget(folder, {entry.name for entry in entries})
                    if full and (
                        count + len(entries) > _MEDIA_LIMIT or visited + len(entries) > _ENTRY_LIMIT
                    ):
                        # A limit falls inside this folder: leave out its oldest.
                        entries.sort(key=_modified, reverse=True)
                    frames = self._frames(folder, folder_key, entries, sidecars)
                    for entry in entries:
                        if cancel.is_set():
                            return "incomplete"
                        visited += 1
                        if full and visited > _ENTRY_LIMIT:
                            limited = True
                            break
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name.casefold() != _HIDDEN:
                                info = entry.stat(follow_symlinks=False)
                                child = Path(entry.path)
                                if not is_link(info) and child not in (listed if full else known):
                                    targets.append(child)
                            continue
                        mime = MEDIA_TYPES.get(Path(entry.name).suffix.lower())
                        if mime is None or _temporary(entry.name):
                            continue
                        if mime in FRAME_MIME_TYPES and entry.name.casefold() in frames:
                            # Not indexed: the prune below drops a row made before the clip was recorded.
                            self.unsettled.pop(Path(entry.path).relative_to(root).as_posix(), None)
                            continue
                        if full and count >= _MEDIA_LIMIT:
                            limited = True
                            break
                        info = os.lstat(entry.path)
                        if is_link(info) or not stat.S_ISREG(info.st_mode):
                            continue
                        count += 1
                        path = Path(entry.path)
                        relative = path.relative_to(root).as_posix()
                        version = version_of(info)
                        version_json = json.dumps(version)
                        sidecar = sidecars.get(os.path.normcase(path.stem), "")
                        key = key_for(relative)
                        existing = indexed.get(key)
                        if existing == (version_json, sidecar):
                            self.unsettled.pop(relative, None)
                            seen.append((key,))
                        elif self._stable(relative, version, now):
                            record = basic(path, mime, version, sidecar)
                            rows.append(record)
                            seen.append((record[0],))
                        elif existing is not None:
                            seen.append((key,))
                        if len(rows) >= _BATCH_SIZE or len(seen) >= 2 * _BATCH_SIZE:
                            flush()
                    flush()
                    if not limited:
                        read += 1
                        if folder.lstat().st_mtime_ns == folder_info.st_mtime_ns:
                            inside(root, folder)
                            self._prune(
                                db,
                                "folder = ? AND key NOT IN (SELECT key FROM seen)",
                                (folder_key,),
                                cancel,
                                ensure_active,
                            )
                except FileNotFoundError:
                    rows.clear()
                    seen.clear()
                    if _gone(folder):
                        self._forget(folder, set())
                    # Retain indexed records after a race. The next full pass prunes them. A folder that a
                    # full pass listed and that is gone by now is no error: it is pruned below.
                    if folder == root or (full and not _gone(folder)):
                        error = True
                    elif full:
                        updated.pop(folder, None)
                        listed.pop(folder, None)
                        checked.discard(folder)
                except (OSError, SiteOutputError):
                    rows.clear()
                    seen.clear()
                    error = True
            if cancel.is_set():
                return "incomplete"
            flush()
            if full:
                complete = not limited and not error
                self._prune_unread(db, checked, complete, cancel, ensure_active)
                if cancel.is_set():
                    return "incomplete"
                if complete:
                    for relative in tuple(self.unsettled):
                        if (root / relative).parent not in updated:
                            self.unsettled.pop(relative, None)
                db.execute("UPDATE status SET limited = ?", (limited,))
            if not error:
                if full:
                    self.directories = {
                        **{folder: stamp for folder, (stamp, _newest) in listed.items()},
                        **updated,
                    }
                else:
                    known.update(updated)
                    for folder in checked - updated.keys():
                        known.pop(folder, None)
        if limited:
            _LOG.warning(
                "Output index scan reached its limit after %d media files (limit %d) and %d folder"
                " entries (limit %d): %d of %d folders were not read in full, so the oldest files"
                " may be missing from the Output library and the phone",
                count,
                _MEDIA_LIMIT,
                min(visited, _ENTRY_LIMIT),
                _ENTRY_LIMIT,
                max(0, len(listed) - read),
                len(listed),
            )
        return "error" if error else "incomplete" if limited else "complete"

    def _folders(
        self, cancel: Event, ensure_active: Callable[[], None]
    ) -> dict[Path, tuple[int, int]] | None:
        """Every folder of the tree: its modification time and its newest media file's. Names and times only, so
        no limit applies and no folder is ever unknown, whatever the scan then has room to read."""

        found: dict[Path, tuple[int, int]] = {}
        pending = [self.index.root]
        while pending:
            if cancel.is_set():
                return None
            ensure_active()
            folder = pending.pop()
            stamp = newest = 0
            try:
                stamp = folder.lstat().st_mtime_ns
                with os.scandir(folder) as entries:
                    for entry in entries:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name.casefold() != _HIDDEN and not is_link(
                                entry.stat(follow_symlinks=False)
                            ):
                                pending.append(Path(entry.path))
                        elif os.path.splitext(entry.name)[1].lower() in MEDIA_TYPES:
                            newest = max(newest, _modified(entry))
            except FileNotFoundError:
                if folder != self.index.root:
                    continue
            except OSError:
                pass  # Listed all the same: reading it reports the error.
            found[folder] = stamp, newest
        return found

    def _prune(
        self,
        db: sqlite3.Connection,
        where: str,
        params: tuple[object, ...],
        cancel: Event,
        ensure_active: Callable[[], None],
    ) -> None:
        """Delete the rows ``where`` names, a bounded batch per transaction."""

        while not cancel.is_set():
            ensure_active()
            removed = db.execute(
                f"DELETE FROM media WHERE key IN (SELECT key FROM media WHERE {where} LIMIT ?)",
                (*params, _PRUNE_BATCH),
            ).rowcount
            if removed:
                self.index.bump(db)
            db.commit()
            if removed < _PRUNE_BATCH:
                return

    def _prune_unread(
        self,
        db: sqlite3.Connection,
        checked: set[Path],
        complete: bool,
        cancel: Event,
        ensure_active: Callable[[], None],
    ) -> None:
        """Rows of folders this scan did not read: all of them after a complete scan, else only those of folders
        that no longer exist. A folder that was merely not reached keeps its rows."""

        root = self.index.root
        reached = {folder.relative_to(root).as_posix() for folder in checked}
        doomed = [
            name
            for (name,) in db.execute("SELECT DISTINCT folder FROM media").fetchall()
            if name not in reached and (complete or _gone(root / name))
        ]
        if not doomed:
            return
        try:
            self.index.check_root()  # an Output folder that went away is not every folder deleted
        except (OSError, SiteOutputError):
            return
        for start in range(0, len(doomed), _PRUNE_FOLDERS):
            self._prune(
                db,
                "folder IN (SELECT value FROM json_each(?))",
                (json.dumps(doomed[start : start + _PRUNE_FOLDERS]),),
                cancel,
                ensure_active,
            )

    def _frames(
        self,
        folder: Path,
        folder_key: str,
        entries: list[os.DirEntry[str]],
        sidecars: dict[str, str],
    ) -> set[str]:
        """The casefolded names of the clip frames among ``entries`` (``src.app.clip_frames``)."""

        images = [
            entry.name
            for entry in entries
            if MEDIA_TYPES.get(Path(entry.name).suffix.lower()) in FRAME_MIME_TYPES
        ]
        if not images:
            return set()
        if is_frame_route(folder_key.partition("/")[0]):
            return {name.casefold() for name in images}
        found = {name.casefold() for name in images if is_unrecorded_run_frame(name)}
        video = any(
            MEDIA_TYPES.get(Path(entry.name).suffix.lower(), "").startswith("video/")
            for entry in entries
        )
        # A video's manifest is named after its movie or its workflow, never after an image of the folder, so the
        # images' own manifests (most of them) are not opened.
        for stem in sidecars.keys() - {os.path.normcase(Path(name).stem) for name in images}:
            if stem.endswith(_PICTURE_RECORD) or (not video and stem.startswith(_PICTURE_STAGES)):
                continue
            try:
                path = folder / "manifests" / (stem + ".json")
                with open_scoped(self.index.root, path) as stream:
                    raw = stream.read(_MANIFEST_LIMIT + 1)
                payload = json.loads(raw) if len(raw) <= _MANIFEST_LIMIT else None
            except (OSError, SiteOutputError, ValueError, RecursionError):
                continue  # unreadable: nothing is left out on its account
            if isinstance(payload, dict):
                found |= recorded_frames(payload)
        return found

    @staticmethod
    def _sidecars(folder: Path) -> dict[str, str]:
        manifests = folder / "manifests"
        try:
            if is_link(manifests.lstat()):
                return {}
            with os.scandir(manifests) as entries:
                return {
                    os.path.normcase(Path(entry.name).stem): json.dumps(version_of(info))
                    for entry in entries
                    if Path(entry.name).suffix.lower() == ".json"
                    and stat.S_ISREG((info := os.lstat(entry.path)).st_mode)
                    and not is_link(info)
                }
        except FileNotFoundError:
            return {}

    def _forget(self, folder: Path, names: set[str]) -> None:
        """Stop waiting for a file that has left ``folder``: nothing would ever look at it again."""

        for relative in tuple(self.unsettled):
            path = self.index.root / relative
            if path.parent == folder and path.name not in names:
                del self.unsettled[relative]

    def _stable(self, relative: str, version: tuple[int, ...], now: int) -> bool:
        if relative not in self.unsettled and now - max(version[3], version[4]) >= 2 * _SETTLE_NS:
            return True
        previous, first = self.unsettled.get(relative, ((), now))
        if version == previous:
            if now - first >= _SETTLE_NS:
                self.unsettled.pop(relative)
                return True
        else:
            self.unsettled[relative] = version, now
        return False


def key_for(relative: str) -> str:
    return hashlib.sha256(os.path.normcase(relative).encode()).hexdigest()[:32]
