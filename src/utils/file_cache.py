"""What was read from a file, kept until the file's modified time or size changes (safe across threads)."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Hashable
from typing import Any, TypeVar, cast

T = TypeVar("T")


class FileCache:
    """Values derived from files, shared by every reader of the same path.

    The stamp is taken before the file is read, so a change made meanwhile is seen at the next lookup. A writer
    calls ``forget`` for what it wrote, which also covers a rewrite that keeps the size and the modified time.
    A cached value is handed out again: the caller must not change it, or must return a copy.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, dict[Hashable, tuple[tuple[int, int], Any]]] = {}
        self._forgotten = 0

    def read(
        self,
        path: str | os.PathLike[str],
        load: Callable[[], T],
        key: Hashable = None,
    ) -> T:
        """``load()``, or what it returned for this file (and ``key``) while the file is unchanged.

        ``None`` (a missing or unreadable file) is never kept, so it is tried again next time.
        """

        name = os.path.abspath(path)
        try:
            stat = os.stat(name)
        except OSError:
            self.forget(name)
            return load()
        stamp = (stat.st_mtime_ns, stat.st_size)
        with self._lock:
            known = self._entries.get(name, {}).get(key)
            forgotten = self._forgotten
        if known is not None and known[0] == stamp:
            return cast("T", known[1])
        value = load()
        with self._lock:
            # A write during the load may have made ``value`` old: then nothing is kept.
            if value is not None and forgotten == self._forgotten:
                self._entries.setdefault(name, {})[key] = (stamp, value)
        return value

    def forget(self, path: str | os.PathLike[str]) -> None:
        with self._lock:
            self._forgotten += 1
            self._entries.pop(os.path.abspath(path), None)
