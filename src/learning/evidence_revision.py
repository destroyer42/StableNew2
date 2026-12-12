"""Read-only revision token for a recommendation's existing JSONL source.

The token changes whenever the evidence may have changed. Rows of :data:`AI_LOOK_KIND` are not evidence (no Learning
reader counts them) and arrive by the dozen while the worker looks at new pictures, so a file that only gained such rows
keeps its token: otherwise every look would refuse an Apply of a recommendation that is still right.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path

from src.learning.learning_record import AI_LOOK_KIND

Revision = tuple[int, int, int]

#: Added bytes read to tell whether they are only look rows. More than this is treated as changed.
_MAX_ADDED_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class _Seen:
    inode: int
    stat: Revision
    token: Revision


_lock = threading.Lock()
_seen: dict[str, _Seen] = {}


def _is_look(line: bytes) -> bool:
    try:
        row = json.loads(line)
    except (ValueError, RecursionError):
        return False
    metadata = row.get("metadata") if isinstance(row, dict) else None
    return isinstance(metadata, dict) and metadata.get("record_kind") == AI_LOOK_KIND


def _only_looks_added(path: Path, start: int, end: int) -> bool:
    if not 0 < end - start <= _MAX_ADDED_BYTES:
        return False
    with open(path, "rb") as stream:
        if start:
            stream.seek(start - 1)
            if stream.read(1) != b"\n":
                return (
                    False  # the last known row was not complete, so the new bytes may belong to it
                )
        added = stream.read(end - start)
    if len(added) != end - start or not added.endswith(b"\n"):
        return False
    return all(_is_look(line) for line in added.splitlines() if line.strip())


def evidence_revision(path: str | Path) -> Revision | None:
    source = Path(path)
    try:
        stat = source.stat()
    except OSError:
        return None
    now: Revision = (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
    key = str(source.absolute())
    with _lock:
        before = _seen.get(key)
        if before is not None and before.stat == now and before.inode == stat.st_ino:
            return before.token
        token = now
        if before is not None and before.inode == stat.st_ino and now[2] > before.stat[2]:
            try:
                if _only_looks_added(source, before.stat[2], now[2]):
                    token = before.token
            except OSError:
                token = now
        _seen[key] = _Seen(stat.st_ino, now, token)
    return token
