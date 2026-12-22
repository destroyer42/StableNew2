"""The last model, VAE and sampler lists Forge answered with, kept for when it is not running.

StableNew stops Forge to give the GPU to other work, so the pickers must not depend on it answering. Only a
non-empty answer is saved, and a saved model or VAE is offered only while its file still exists.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_VERSION = 1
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
            if data.get(key) == entries:
                return
            data.update({"version": _VERSION, "root": self._root, key: entries})
            temporary = self._path.with_name(f"{self._path.name}.{os.getpid()}.tmp")
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                temporary.write_text(json.dumps(data), encoding="utf-8")
                os.replace(temporary, self._path)
            except (OSError, TypeError, ValueError) as error:
                logger.warning("The %s list could not be saved (%s)", key, type(error).__name__)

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


def _is_file(filename: object) -> bool:
    try:
        return bool(filename) and Path(str(filename)).is_file()
    except OSError:
        return False


__all__ = ["SavedModelLists"]
