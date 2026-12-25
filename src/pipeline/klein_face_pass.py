"""KLEIN-FACE-PASS: the switch that lets FLUX.2 Klein on ComfyUI run the face pass (off, not yet proven).

The face pass itself is switched per pack, usually for another model. Klein never took it, so it needs this second yes: with
both on, a job for Klein on ComfyUI freezes the profile that has the face pass. Without it nothing changes, and a Klein job
with the face pass on is refused before the queue, as before, by a message that names this switch.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_FACE_PASS_PROFILE,
    KLEIN_FACE_PASS_LABEL,
    KleinComfyProfile,
    frozen_klein_comfy_profile,
    klein_comfy_selected,
)
from src.pipeline.config_contract_v26 import derive_backend_options

#: The config key (pack/job ``adetailer`` section, phone setting, PC face card).
KEY: Final = "adetailer_klein_face_pass"
SWITCH_LABEL: Final = KLEIN_FACE_PASS_LABEL


def klein_face_pass_on(section: Any) -> bool:
    """True only for an explicit boolean-like yes; absent or anything else is off."""

    value = section.get(KEY) if isinstance(section, Mapping) else None
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return value is True or value == 1


def klein_face_pass_profile(config: Any) -> KleinComfyProfile | None:
    """The profile to freeze when the model, the face pass and the switch all ask for it; else ``None``."""

    if not isinstance(config, Mapping) or not klein_face_pass_on(config.get("adetailer")):
        return None
    pipeline = config.get("pipeline")
    face_pass = isinstance(pipeline, Mapping) and bool(pipeline.get("adetailer_enabled"))
    if not face_pass or klein_comfy_selected(config) is None:
        return None
    return KLEIN_COMFY_FACE_PASS_PROFILE


def with_klein_face_pass(config: dict[str, Any]) -> dict[str, Any]:
    """``config`` with that profile frozen in its backend options (in place); any other config is returned as it is."""

    profile = klein_face_pass_profile(config)
    if profile is None:
        return config
    options = dict(config.get("backend_options") or {})
    image = options.get("image")
    options["image"] = {
        **(image if isinstance(image, Mapping) else {}),
        "backend_id": profile.backend_id,
        "model_profile": profile.reference(),
    }
    config["backend_options"] = options
    return config


def pack_backend_options(config: Mapping[str, Any]) -> dict[str, Any]:
    """A pack job's derived options plus the face pass profile its config froze; it takes no other image option there."""

    options = derive_backend_options(config)
    frozen = config.get("backend_options")
    profile = frozen_klein_comfy_profile(frozen)
    if profile is None or not profile.supports_face_pass:
        return options
    image = {"backend_id": profile.backend_id, "model_profile": profile.reference()}
    return {**options, "image": image}


__all__ = [
    "KEY",
    "SWITCH_LABEL",
    "klein_face_pass_on",
    "klein_face_pass_profile",
    "pack_backend_options",
    "with_klein_face_pass",
]
