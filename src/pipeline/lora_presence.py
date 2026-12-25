"""Whether a LoRA's file is on the PC, and what the picture engine does about one that is not (LORA-FITS-LEFT).

Forge skips a LoRA it cannot find and still makes the picture, without a word, so the compiler leaves such a LoRA out
and says which one. ComfyUI and Diffusers verify every file and refuse the job themselves, naming the LoRA; their jobs
keep it. Read-only: file names, and on a miss the names written inside the files; never a hash, a scan or a runtime.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Collection
from functools import lru_cache
from pathlib import Path, PureWindowsPath

log = logging.getLogger(__name__)

#: The file types Forge lists as a LoRA.
_SUFFIXES = (".safetensors", ".pt", ".ckpt")


def lora_folders() -> tuple[Path, ...]:
    """The WebUI's LoRA folders; none when no WebUI folder is configured."""

    from src.assets import AssetKind, AssetRegistry

    return tuple(root for kind, root in AssetRegistry().supported_roots() if kind is AssetKind.LORA)


@lru_cache(maxsize=4096)
def _inner_name(path: str, _size: int, _modified: int) -> str:
    from src.assets.checkpoint_structure import read_tensor_table

    try:
        return str(read_tensor_table(Path(path))[2].get("ss_output_name") or "").strip()
    except (OSError, TypeError, ValueError):
        return ""


def _raise(error: OSError) -> None:
    raise error


class MissingLoras:
    """``missing(name)``: True only when the LoRA folders were read and no file answers to ``name``.

    The folders are read once per instance, at the first question. Folders that cannot be read, or hold no LoRA at all,
    prove nothing, so then no LoRA counts as missing.
    """

    def __init__(self, folders: Callable[[], Collection[Path]] | None = None) -> None:
        self._folders = folders
        self._files: list[Path] | None = None
        self._names: set[str] = set()
        self._inner: set[str] | None = None

    def __call__(self, name: str) -> bool:
        wanted = PureWindowsPath(str(name)).name.strip().casefold()
        if not wanted:
            return False
        if self._files is None:
            self._files = self._read()
            self._names = {path.stem.strip().casefold() for path in self._files}
        if not self._files or wanted in self._names:
            return False
        if self._inner is None:  # Forge also finds a LoRA by the name written inside its file
            self._inner = {name for path in self._files if (name := _name_inside(path))}
        return wanted not in self._inner

    def _read(self) -> list[Path]:
        found: list[Path] = []
        try:
            for root in (self._folders or lora_folders)():
                if not root.is_dir():
                    continue
                for folder, _folders, files in os.walk(root, onerror=_raise, followlinks=True):
                    found.extend(
                        Path(folder, file) for file in files if file.lower().endswith(_SUFFIXES)
                    )
        except (OSError, ValueError) as error:
            log.info("The LoRA folders could not be read (%s)", type(error).__name__)
            return []
        return found


def _name_inside(path: Path) -> str:
    if path.suffix.lower() != ".safetensors":
        return ""
    try:
        stat = path.stat()
    except OSError:
        return ""
    return _inner_name(str(path), stat.st_size, stat.st_mtime_ns).casefold()


def engine_refuses_missing(model: str | None, picture_stages: Collection[str] = ()) -> bool:
    """True when the engine that makes ``model``'s picture refuses a missing LoRA itself (every engine but the WebUI).

    ``picture_stages``: the stages of work on an existing picture, which may need another engine than a new picture.
    """

    from src.image_backends.image_backend_types import (
        A1111_IMAGE_BACKEND_ID,
        FORGE_IMAGE_BACKEND_ID,
        configured_image_backend_id,
    )
    from src.image_backends.model_backend_routing import required_backend_for_model
    from src.pipeline.image_engine_choice import image_engine_is_automatic, picture_work_engine

    try:
        if picture_stages:
            engine = picture_work_engine(model, picture_stages).engine
        elif (required := required_backend_for_model(model)) is not None:
            engine = required
        elif image_engine_is_automatic():
            return False  # the WebUI engine, unless everything is proven; a LoRA left out is said either way
        else:
            engine = configured_image_backend_id()
    except (OSError, RuntimeError, ValueError):  # the compile itself reports an unusable setting
        return True
    return engine not in (FORGE_IMAGE_BACKEND_ID, A1111_IMAGE_BACKEND_ID)


__all__ = ["MissingLoras", "engine_refuses_missing", "lora_folders"]
