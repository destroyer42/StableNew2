"""What one warm ComfyUI image job may reuse from the job before it, and how long each part of a job took.

``/object_info`` describes every node of the running ComfyUI and is slow to build. It is reused only when the warm hold
handed this job the very process that served the previous one (the caller's claim), and the pid and every model file of
this job (path, size, modification time) are unchanged. Anything else asks ComfyUI again. The probe of the graph against
it still runs for every job.
"""

from __future__ import annotations

import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

_Key = tuple[int, tuple[tuple[str, int, int], ...]]
# One owned ComfyUI and one image job at a time: one entry. Module level because the runner builds a backend per job.
_held: tuple[_Key, Any] | None = None


def _key(pid: int | None, paths: Iterable[str]) -> _Key | None:
    """``None`` (never reuse) without an owned pid or when any file cannot be read."""

    if pid is None:
        return None
    files = []
    try:
        for path in sorted(set(paths)):
            stat = Path(path).stat()
            files.append((path, stat.st_size, stat.st_mtime_ns))
    except OSError:
        return None
    return (pid, tuple(files)) if files else None


def object_info(
    client: Any, *, warm: bool, pid: int | None, paths: Iterable[str]
) -> tuple[Any, bool]:
    """``(info, reused)``; a job that is not warm always asks ComfyUI and replaces what was held."""

    global _held
    key = _key(pid, paths)
    held = _held
    if warm and key is not None and held is not None and held[0] == key:
        return held[1], True
    info = client.get_object_info()
    _held = None if key is None else (key, info)
    return info, False


def forget() -> None:
    """Drop what is held (its ComfyUI was released)."""

    global _held
    _held = None


class JobTimings:
    """Wall time of the parts of one job, in milliseconds, for the result metadata."""

    def __init__(self) -> None:
        self.ms: dict[str, float] = {}

    @contextmanager
    def part(self, name: str) -> Iterator[None]:
        started = time.perf_counter()
        try:
            yield
        finally:
            self.ms[name] = round((time.perf_counter() - started) * 1000.0, 1)
