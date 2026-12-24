"""PHONE-AGAIN-TAKES-LEFT: the desktop's unsettled remake pairs, kept in a small file so a restart keeps them.

A pair is ``(Storyboard id, original take id, remake take id)``.  The file is read on first use and written
atomically after every change.  A missing or empty file is an empty list.  A damaged one is set aside as ``<name>.bad``
and logged once; nothing here ever raises to the caller.  The list is bounded: the oldest pair goes first.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path

from src.state.workspace_paths import workspace_paths
from src.utils.atomic_io import atomic_replace, atomic_write_json

log = logging.getLogger(__name__)

DEFAULT_PATH = workspace_paths.state_dir(create=False) / "take_remakes_v1.json"
VERSION = 1
MAX_PAIRS = 200
#: Far above what ``MAX_PAIRS`` pairs take; a bigger file is not ours.
MAX_BYTES = 256 * 1024

Pair = tuple[str, str, str]


def _parse(raw: bytes) -> list[Pair]:
    if len(raw) > MAX_BYTES:
        raise ValueError("the file is too large")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or data.get("version") != VERSION:
        raise ValueError("unknown format")
    found: list[Pair] = []
    for entry in data["pairs"]:
        if not (
            isinstance(entry, list)
            and len(entry) == 3
            and all(isinstance(part, str) and part for part in entry)
        ):
            raise ValueError("a pair is not three ids")
        found.append((entry[0], entry[1], entry[2]))
    return found


class RemakePairStore:
    """The pairs in ``path``.  Creating one touches no file."""

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)
        self._pairs: list[Pair] = []
        self._loaded = False
        self._warned = False
        self._lock = threading.Lock()

    def all(self) -> tuple[Pair, ...]:
        with self._lock:
            self._load()
            return tuple(self._pairs)

    def add(self, storyboard_id: str, original_take: str, remake_take: str) -> None:
        pair = (storyboard_id, original_take, remake_take)
        with self._lock:
            self._load()
            if pair not in self._pairs:
                self._pairs.append(pair)
                del self._pairs[:-MAX_PAIRS]
                self._save()

    def forget(self, storyboard_id: str, original_take: str, remake_take: str) -> None:
        pair = (storyboard_id, original_take, remake_take)
        with self._lock:
            self._load()
            if pair in self._pairs:
                self._pairs.remove(pair)
                self._save()

    def _warn(self, message: str, error: Exception) -> None:
        if not self._warned:
            self._warned = True
            log.warning("%s (%s)", message, type(error).__name__)

    def _load(self) -> None:
        """Read the file once.  When it cannot be read or set aside, the next call tries again and nothing is saved
        over it meanwhile."""

        if self._loaded:
            return
        try:
            with self.path.open("rb") as handle:
                raw = handle.read(MAX_BYTES + 1)
        except FileNotFoundError:
            raw = b""
        except OSError as error:
            self._warn("The list of remade takes could not be read", error)
            return
        found: list[Pair] = []
        if raw.strip():
            try:
                found = _parse(raw)
            except (ValueError, KeyError, TypeError, RecursionError) as error:
                self._warn("The list of remade takes is damaged and starts empty", error)
                try:
                    atomic_replace(self.path, self.path.with_name(self.path.name + ".bad"))
                except OSError:
                    return
        # What was paired while the file could not be read stays, as the newest.
        self._pairs = [pair for pair in found if pair not in self._pairs] + self._pairs
        del self._pairs[:-MAX_PAIRS]
        self._loaded = True

    def _save(self) -> None:
        if not self._loaded:
            return
        try:
            atomic_write_json(self.path, {"version": VERSION, "pairs": self._pairs})
        except OSError as error:  # the pairs still hold for this run
            log.warning("The list of remade takes was not saved (%s)", type(error).__name__)


_stores: dict[Path, RemakePairStore] = {}


def default_store() -> RemakePairStore:
    """The app's own list, at :data:`DEFAULT_PATH`."""

    path = Path(DEFAULT_PATH)
    return _stores.setdefault(path, RemakePairStore(path))


__all__ = ["DEFAULT_PATH", "MAX_PAIRS", "RemakePairStore", "default_store"]
