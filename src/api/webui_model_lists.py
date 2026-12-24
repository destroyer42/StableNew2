"""The last model, VAE and sampler lists Forge answered with, kept for when it is not running.

StableNew stops Forge to give the GPU to other work, so the pickers must not depend on it answering. Only a
non-empty answer is saved, and a saved model or VAE is offered only while its file still exists.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json

logger = logging.getLogger(__name__)

_VERSION = 1
#: Older than this, a list is still shown but no longer lets StableNew start without Forge.
MAX_AGE_SECONDS = 30 * 86400.0
#: An unchanged answer refreshes its time stamp at most this often.
_RESTAMP_SECONDS = 86400.0
_SEEN_AT = "seen_at"
#: ``refresh_all`` saves several lists from parallel threads into the one file.
_WRITE_LOCK = threading.Lock()


class SavedModelLists:
    """One small JSON file, scoped to the WebUI folder it was read from (``None`` path: nothing is kept)."""

    def __init__(self, path: Path | None, root: Path) -> None:
        self._path = path
        self._root = str(root)

    def _read(self) -> dict[str, Any]:
        if self._path is None:
            return {}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict) or data.get("version") != _VERSION:
            return {}
        return data if data.get("root") == self._root else {}

    def save(self, key: str, entries: list[Any]) -> None:
        """Keep ``entries`` under ``key``; an empty answer never replaces a good list."""

        if self._path is None or not entries:
            return
        with _WRITE_LOCK:
            data = self._read()
            age = _age(data, key)
            if data.get(key) == entries and age is not None and age < _RESTAMP_SECONDS:
                return
            seen = data.get(_SEEN_AT)
            seen = {**(seen if isinstance(seen, dict) else {}), key: time.time()}
            data.update({"version": _VERSION, "root": self._root, key: entries, _SEEN_AT: seen})
            try:
                atomic_write_json(self._path, data)
            except (OSError, TypeError, ValueError) as error:
                logger.warning("The %s list could not be saved (%s)", key, type(error).__name__)

    def usable(self, keys: Iterable[str]) -> bool:
        """Whether every list is there and the backend answered with it recently."""

        data = self._read()
        ages = [_age(data, key) if data.get(key) else None for key in keys]
        return all(age is not None and age < MAX_AGE_SECONDS for age in ages)

    def seen_at(self, key: str) -> float | None:
        """When the backend last answered with this list (kept to within a day while it does not change)."""

        age = _age(self._read(), key)
        return None if age is None else time.time() - age

    def names(self, key: str) -> list[str]:
        """A saved list of plain names (samplers)."""

        return [str(item) for item in self._read().get(key) or [] if str(item)]

    def files(self, key: str) -> list[dict[str, str]]:
        """The saved ``{name, display_name, filename}`` entries whose file is still there."""

        found = []
        for item in self._read().get(key) or []:
            if isinstance(item, dict) and item.get("name") and _is_file(item.get("filename")):
                found.append(item)
        return found


def _age(data: dict[str, Any], key: str) -> float | None:
    """Seconds since the backend last answered with this list; ``None`` when unknown or in the future."""

    seen = data.get(_SEEN_AT)
    stamp = seen.get(key) if isinstance(seen, dict) else None
    if not isinstance(stamp, int | float):
        return None
    age = time.time() - stamp
    return age if age >= 0 else None


def _is_file(filename: object) -> bool:
    try:
        return bool(filename) and Path(str(filename)).is_file()
    except OSError:
        return False


__all__ = ["SavedModelLists"]
