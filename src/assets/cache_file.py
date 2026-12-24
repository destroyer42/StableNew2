"""Read the persisted AssetRegistry cache: a brief hold is waited out, and the last good copy bridges a longer one."""

from __future__ import annotations

import json
import logging
import re
import stat as stat_module
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.assets.cache_diagnostics import CacheState

logger = logging.getLogger(__name__)

SUPPORTED_VERSIONS = (1, 2)
#: Waits of 0.05 s, 0.1 s, ... between these tries: about 2 s before a held file is given up on for now.
READ_ATTEMPTS = 10
#: After a read that failed for all that time, the next one is not tried before this many seconds.
RETRY_AFTER_SECONDS = 5.0
#: A temp file this old belongs to a writer that was killed; a live one replaces its file within seconds.
TEMP_MIN_AGE_SECONDS = 3600.0

Entries = dict[str, dict[str, Any]]
#: Identity of one published cache file. Every save replaces the file, so the file number changes with it.
Signature = tuple[int, int, int]


@dataclass(frozen=True)
class CacheRead:
    state: CacheState
    version: int | None
    entries: Entries
    signature: Signature | None = None


#: The last readable content of each cache file in this process. Entry dicts are replaced, never edited, so they are shared.
_LAST_GOOD: dict[Path, CacheRead] = {}
_CLEANED: set[Path] = set()


def signature_of(path: Path) -> Signature | None:
    """The file's identity now, or ``None`` when it is absent or cannot be asked (one ``stat``, never a read)."""

    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_ino, found.st_size, found.st_mtime_ns


def last_good(path: Path) -> CacheRead | None:
    return _LAST_GOOD.get(path)


def remember(path: Path, text: str, signature: Signature | None) -> None:
    """Keep what this process has just published, exactly as a reader would get it."""

    state, version, entries = _parse(text)
    if state is CacheState.OK and signature is not None:
        _LAST_GOOD[path] = CacheRead(state, version, entries, signature)


def forget(path: Path) -> None:
    """Drop what this process remembers of one cache file, as a restart would."""

    _LAST_GOOD.pop(path, None)
    _CLEANED.discard(path)


def _parse(text: str) -> tuple[CacheState, int | None, Entries]:
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return CacheState.UNREADABLE, None, {}
    if not isinstance(data, dict):
        return CacheState.UNREADABLE, None, {}
    version = data.get("version")
    version = version if isinstance(version, int) and not isinstance(version, bool) else None
    if version not in SUPPORTED_VERSIONS:
        return CacheState.UNSUPPORTED_VERSION, version, {}
    entries = data.get("entries", {})
    if not isinstance(entries, dict):
        return CacheState.UNREADABLE, version, {}
    return CacheState.OK, version, entries


def read_cache_file(path: Path, *, attempts: int = READ_ATTEMPTS) -> CacheRead:
    """The cache as it is on disk; says why when it yields nothing.

    A *transient* read error (another process replacing the file, a scanner holding it open) is retried within a bound
    and then reported as ``UNAVAILABLE``, never mistaken for an empty cache: an empty cache means every model file is
    hashed again. A file whose signature this process has already parsed is not parsed again.
    """

    for attempt in range(attempts):
        signature = signature_of(path)
        known = _LAST_GOOD.get(path)
        if known is not None and signature is not None and known.signature == signature:
            return known
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return CacheRead(CacheState.MISSING, None, {})
        except UnicodeDecodeError:
            state, version, entries = CacheState.UNREADABLE, None, {}
        except OSError:
            if attempt < attempts - 1:
                time.sleep(0.05 * (attempt + 1))
            continue
        else:
            state, version, entries = _parse(text)
        found = CacheRead(state, version, entries, signature)
        if state is CacheState.OK:
            _LAST_GOOD[path] = found
        else:
            logger.warning("Asset registry cache %s cannot be used: %s", path.name, state.value)
        return found
    return CacheRead(CacheState.UNAVAILABLE, None, {})


def remove_abandoned_temp_files(path: Path) -> int:
    """Remove the temp files a killed writer of *this* cache left behind; call it under the writer lock.

    Only names this registry makes (``<stem>.<random>.tmp`` and the older ``<stem>.tmp``), only regular files, only old
    ones. Runs once per process and cache file; a file that cannot be removed is left for the next start.
    """

    if path in _CLEANED:
        return 0
    _CLEANED.add(path)
    own = re.compile(rf"{re.escape(path.stem)}(\.[a-z0-9_]{{8}})?\.tmp")
    removed = 0
    try:
        candidates = [item for item in path.parent.iterdir() if own.fullmatch(item.name)]
    except OSError:
        return 0
    for item in candidates:
        try:
            found = item.lstat()
            if (
                not stat_module.S_ISREG(found.st_mode)
                or time.time() - found.st_mtime < TEMP_MIN_AGE_SECONDS
            ):
                continue
            item.unlink()
            removed += 1
        except OSError:
            continue
    if removed:
        logger.info("Asset registry: removed %d abandoned temp file(s)", removed)
    return removed
