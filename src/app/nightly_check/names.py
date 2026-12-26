"""Which models, LoRAs and embedding the nightly check uses: ``names.json``, read and written for the PC and the phone."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from src.utils.atomic_io import atomic_write_json

logger = logging.getLogger(__name__)

FILE_NAME = "names.json"
#: The setting names and the words both screens show for them.
NAME_FIELDS: tuple[tuple[str, str], ...] = (
    ("sdxl_forge_model", "SDXL model for Forge"),
    ("sdxl_comfy_model", "SDXL model for ComfyUI"),
    ("klein_model", "Klein model"),
    ("zimage_model", "Z-Image model"),
    ("lora", "LoRA"),
    ("embedding", "Embedding"),
    ("wan_helper", "Wan clip LoRA"),
)
#: What an empty name reads as.
AUTOMATIC = "Automatic (the first that fits)"
#: The installed lists are read again after this long; reading them looks at the model folders.
CHOICES_SECONDS = 300.0

Choices = Callable[[], Sequence[tuple[str, str]]]


def read_names(folder: Path) -> dict[str, str]:
    """The owner's chosen names; none, or an unreadable file, means every name is picked."""

    try:
        found = json.loads((folder / FILE_NAME).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        logger.warning("names.json of the nightly check is unreadable", exc_info=True)
        return {}
    if not isinstance(found, dict):
        return {}
    return {str(key): value for key, value in found.items() if isinstance(value, str)}


@dataclass(frozen=True)
class NameRow:
    key: str
    label: str
    #: The stored value, empty for automatic.
    chosen: str
    #: ``(value, shown)`` of what is installed now.
    choices: tuple[tuple[str, str], ...]

    @property
    def missing(self) -> bool:
        return bool(self.chosen) and all(value != self.chosen for value, _ in self.choices)


class NameBook:
    """The names file and what may be chosen for each of its settings."""

    def __init__(self, folder: Path, choices: Mapping[str, Choices]) -> None:
        self.path = folder / FILE_NAME
        self._choices = choices
        self._found: dict[str, tuple[tuple[str, str], ...]] = {}
        self._read_at: float | None = None
        self._lock = threading.Lock()

    def _installed(self) -> dict[str, tuple[tuple[str, str], ...]]:
        now = time.monotonic()
        if self._read_at is not None and now - self._read_at < CHOICES_SECONDS:
            return self._found
        found: dict[str, tuple[tuple[str, str], ...]] = {}
        complete = True
        for key, _label in NAME_FIELDS:
            try:
                listed = self._choices[key]()
            except (AttributeError, ImportError, KeyError, OSError, RuntimeError, ValueError):
                logger.warning("The nightly check could not list %s", key, exc_info=True)
                listed = ()
            found[key] = tuple(sorted(listed, key=lambda pair: pair[1].lower()))
            complete = complete and bool(found[key])
        # An empty list may only not be known yet (the model list at startup): ask again next time.
        self._found, self._read_at = found, now if complete else None
        return found

    def rows(self) -> list[NameRow]:
        with self._lock:
            chosen = read_names(self.path.parent)
            installed = self._installed()
        return [
            NameRow(key, label, chosen.get(key, "").strip(), installed[key])
            for key, label in NAME_FIELDS
        ]

    def set(self, key: str, value: str) -> None:
        """Keep ``value`` for ``key`` (empty: automatic); ``ValueError`` when it is not offered."""

        with self._lock:
            if key not in dict(NAME_FIELDS):
                raise ValueError("no such setting")
            if value and all(value != offered for offered, _ in self._installed()[key]):
                raise ValueError("it is not installed")
            names = read_names(self.path.parent)
            if value:
                names[key] = value
            else:
                names.pop(key, None)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(self.path, names, indent=2)
