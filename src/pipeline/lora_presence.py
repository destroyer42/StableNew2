"""Whether a LoRA's file is on the PC, and what the picture engine does about one that is not (LORA-FITS-LEFT).

Forge skips a LoRA it cannot find and still makes the picture, without a word, so the compiler leaves such a LoRA out
and says which one. ComfyUI and Diffusers verify every file and refuse the job themselves, naming the LoRA; their jobs
keep it. Read-only: file names, and on a miss the names written inside the files; never a hash, a scan or a runtime.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Collection, Mapping
from functools import lru_cache
from pathlib import Path, PureWindowsPath
from typing import Any

log = logging.getLogger(__name__)

#: The file types Forge lists as a LoRA.
_SUFFIXES = (".safetensors", ".pt", ".ckpt")

NOT_ON_PC = "its file is not on the PC"
OTHER_CAPITALS = "its file name has other capitals"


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
        self._written: set[str] | None = None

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
            self._inner = {name.casefold() for path in self._files if (name := _name_inside(path))}
        return wanted not in self._inner

    def other_capitals(self, name: str) -> bool:
        """A file answers to ``name`` only when capitals are ignored: the WebUI does not ignore them, so it would skip
        the LoRA."""

        wanted = PureWindowsPath(str(name)).name.strip()
        if not wanted or self(name):
            return False
        if not self._files:
            return False
        if self._written is None:
            self._written = {path.stem.strip() for path in self._files}
        if wanted in self._written:
            return False
        return not any(_name_inside(path) == wanted for path in self._files)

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
    return _inner_name(str(path), stat.st_size, stat.st_mtime_ns)


def left_out_reason(missing: Callable[[str], bool], name: str, *, exact: bool) -> str:
    """Why the engine cannot find ``name``, or ``""``. ``exact``: the engine takes the file's capitals only."""

    if missing(name):
        return NOT_ON_PC
    other = getattr(missing, "other_capitals", None)
    return OTHER_CAPITALS if exact and other is not None and other(name) else ""


def missing_at_start(njr: Any, engine: str, stages: Collection[str]) -> str:
    """One notice naming the LoRAs a queued job asks for that the WebUI will not find now, or ``""``.

    A file can go after the job was compiled. The WebUI still makes the picture, without a word; every other engine
    refuses the job by name, so only the WebUI's jobs are read.
    """

    from src.image_backends.image_backend_types import (
        A1111_IMAGE_BACKEND_ID,
        FORGE_IMAGE_BACKEND_ID,
    )
    from src.pipeline.prompt_pack_parser import LORA_TAG_RE

    if engine not in (FORGE_IMAGE_BACKEND_ID, A1111_IMAGE_BACKEND_ID):
        return ""
    config: Mapping[str, Any] = njr.config or {}
    face = config.get("adetailer")
    texts = [njr.positive_prompt, njr.negative_prompt]
    if "adetailer" in stages:
        texts.append(config.get("adetailer_prompt"))
        texts.append(face.get("adetailer_prompt") if isinstance(face, Mapping) else None)
        texts.extend(
            stage.extra.get("prompt")
            for stage in njr.stage_chain
            if stage.stage_type == "adetailer"
        )
    if "txt2img" in stages and (config.get("pipeline") or {}).get("apply_global_positive_txt2img"):
        texts.append(config.get("global_positive_prompt"))
    missing = MissingLoras()
    found: dict[str, str] = {}
    for text in texts:
        for match in LORA_TAG_RE.finditer(str(text or "")):
            name = match.group(1)
            if name not in found and (reason := left_out_reason(missing, name, exact=True)):
                found[name] = reason
    if not found:
        return ""
    said = "; ".join(f"LoRA {name} ({reason})" for name, reason in found.items())
    return f"Left out for this model: {said}."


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


__all__ = [
    "NOT_ON_PC",
    "OTHER_CAPITALS",
    "MissingLoras",
    "engine_refuses_missing",
    "left_out_reason",
    "lora_folders",
    "missing_at_start",
]
