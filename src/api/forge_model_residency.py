# Subsystem: API
# Role: In-memory record of what the app last learned about the WebUI's loaded checkpoint (status display only).

"""What StableNew last saw of the WebUI's checkpoint residency, for the status bar.

The record is filled only from calls the app already makes (a model switch, an options read, the unload-checkpoint
call, a finished generation) and cleared when the owned WebUI process starts or stops. Reading it never contacts the
WebUI, and nothing here loads or unloads a model: "unknown" is the honest answer until one of those calls has run.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass

LOADED = "loaded"
UNLOADED = "unloaded"
UNKNOWN = "unknown"

_SHORT_NAME_LIMIT = 40
_HASH_SUFFIX = re.compile(r"\s*\[[0-9a-fA-F]{6,}\]\s*$")
_MODEL_EXTENSIONS = (".safetensors", ".ckpt", ".pt", ".pth", ".gguf")


@dataclass(frozen=True, slots=True)
class ModelResidency:
    state: str = UNKNOWN
    name: str | None = None


_lock = threading.Lock()
_current = ModelResidency()


def short_model_name(name: str | None) -> str | None:
    """A checkpoint's display name: no folder, extension or ``[hash]`` suffix, at most 40 characters."""

    if not name:
        return None
    text = str(name).strip().replace(chr(92), "/").rsplit("/", 1)[-1]
    text = _HASH_SUFFIX.sub("", text)
    lowered = text.lower()
    for ext in _MODEL_EXTENSIONS:
        if lowered.endswith(ext):
            text = text[: -len(ext)]
            break
    text = text.strip()
    if not text:
        return None
    if len(text) > _SHORT_NAME_LIMIT:
        text = text[: _SHORT_NAME_LIMIT - 1].rstrip() + "…"
    return text


def record_model_loaded(name: str | None = None) -> None:
    """A checkpoint is (now) loaded; ``name`` ``None`` keeps the last known name."""

    global _current
    with _lock:
        _current = ModelResidency(LOADED, name if name else _current.name)


def record_model_unloaded() -> None:
    """The unload-checkpoint call was acknowledged: no checkpoint is resident."""

    global _current
    with _lock:
        _current = ModelResidency(UNLOADED, _current.name)


def forget_model_residency() -> None:
    """The WebUI process started or stopped: what it holds is unknown again."""

    global _current
    with _lock:
        _current = ModelResidency()


def observe_response(response: object, endpoint: str, payload: object = None) -> object:
    """Note what a WebUI call that already happened says about the checkpoint; returns ``response`` unchanged."""

    if response is None:
        return response
    if endpoint.endswith("/unload-checkpoint"):
        record_model_unloaded()
    elif endpoint.endswith(("/txt2img", "/img2img")):
        record_model_loaded()
    elif endpoint.endswith("/options"):
        if isinstance(payload, dict):
            name = payload.get("sd_model_checkpoint")
            if name:
                record_model_loaded(str(name))
        else:
            try:
                name = response.json().get("sd_model_checkpoint")  # type: ignore[attr-defined]
            except (
                AttributeError,
                TypeError,
                ValueError,
            ):  # a body that is not options JSON says nothing
                name = None
            if name:
                record_model_loaded(str(name))
    return response


def get_model_residency() -> ModelResidency:
    with _lock:
        return _current
