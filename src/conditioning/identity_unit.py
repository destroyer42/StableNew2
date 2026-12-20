"""The face-reference (identity) ControlNet unit as the editors author it: one builder for the PC panel and the phone.

REFPACK-IDENTITY-UNIT. The compiler already reads ``identity`` units (``conditioning.controlnet``); this module is the single
place that *makes* one, so the PC units editor, the phone prompt-row sheet and the hand-written qualification JSON
(``tools/qualification/char_lib_cls1``, arm A2) all produce the same dict. It is pure: no Tk, no network, nothing is hashed.

Only the single-unit face methods are offered (IP-Adapter Plus Face, FaceID Plus v2). InstantID is two units that travel
together (adapter + keypoints) and stays a pack-JSON feature.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.assets.controlnet_identity import (
    FORGE_DATA_SUBDIRS,
    IDENTITY_MODALITY,
    IDENTITY_MODELS,
    METHOD_FACEID_PLUS_V2,
    METHOD_PLUS_FACE,
    ROOT_CONTROLNET_DIR,
    IdentityModel,
    PinnedFile,
    identity_model,
)
from src.conditioning.controlnet import UNIT_CONTRACT
from src.conditioning.openpose import OpenPoseSelection, new_declaration

#: The design's pick (ref-pack-design.md section 1): FaceID Plus v2 at 0.8 on one reference picture.
DEFAULT_MODEL = "ip-adapter-faceid-plusv2_sdxl"
DEFAULT_WEIGHT = 0.8
DEFAULT_GUIDANCE_START = 0.0
DEFAULT_GUIDANCE_END = 1.0
_FACE_METHODS = (METHOD_FACEID_PLUS_V2, METHOD_PLUS_FACE)

LABEL = "Face reference"
GUIDE = (
    "Shows one reference picture of a face to an IP-Adapter so the generated person keeps that face. "
    "Use it first, before a pose unit. It needs the face weights and encoders on disk; StableNew never downloads them."
)
RESOURCE_HINT_UNCHECKED = (
    "The encoder and face-model files live in the Forge data folder, which this editor cannot see; "
    "the run checks them by hash before it starts."
)


def face_models() -> tuple[IdentityModel, ...]:
    """The documented, hash-pinned single-unit face models, the design's pick first."""

    found = [
        item
        for item in IDENTITY_MODELS.values()
        if item.modality == IDENTITY_MODALITY and item.method in _FACE_METHODS
    ]
    return tuple(sorted(found, key=lambda item: (item.key != DEFAULT_MODEL, item.key)))


def preprocessor_for(model: str) -> str:
    """The exact Forge preprocessor the pinned model runs with (the compiler refuses any other)."""

    known = identity_model(model)
    if known is None or known.modality != IDENTITY_MODALITY:
        raise ValueError(f"not a documented face-reference model: {model}")
    return known.module


def new_identity_unit(
    asset: str,
    *,
    model: str = DEFAULT_MODEL,
    weight: float = DEFAULT_WEIGHT,
    guidance_start: float = DEFAULT_GUIDANCE_START,
    guidance_end: float = DEFAULT_GUIDANCE_END,
) -> dict[str, Any]:
    """One ``controlnet-unit.v1`` identity unit, in the shape ``parse_units`` reads (and arm A2 writes)."""

    return {
        **(
            new_declaration(asset, model=model)
            if asset
            else OpenPoseSelection(asset="", model=model).to_dict()
        ),
        "contract": UNIT_CONTRACT,
        "modality": IDENTITY_MODALITY,
        "preprocessor": preprocessor_for(model),
        "weight": float(weight),
        "guidance_start": float(guidance_start),
        "guidance_end": float(guidance_end),
    }


def with_model(unit: Mapping[str, Any], model: str) -> dict[str, Any]:
    """``unit`` with another model and the preprocessor that model needs (they always change together)."""

    return {**unit, "model": model, "preprocessor": preprocessor_for(model)}


def order_identity_first(units: list[Any]) -> list[Any]:
    """Identity units before pose units, otherwise in the order given (what the compiler's CL-0 tests expect)."""

    def is_identity(unit: Any) -> bool:
        return isinstance(unit, Mapping) and unit.get("modality") == IDENTITY_MODALITY

    return [u for u in units if is_identity(u)] + [u for u in units if not is_identity(u)]


@dataclass(frozen=True, slots=True)
class FaceModelChoice:
    key: str
    available: bool
    #: Plain words naming what is missing (empty when everything checkable is there).
    missing: tuple[str, ...] = ()
    unchecked: bool = False

    def say(self) -> str:
        if self.available:
            return f"{self.key}: installed" + (
                " (companion files checked at run)" if self.unchecked else ""
            )
        return f"{self.key}: missing {', '.join(self.missing)}"


def _where(pinned: PinnedFile) -> str:
    if pinned.root == ROOT_CONTROLNET_DIR:
        return f"models/ControlNet/{pinned.relative}"
    return "/".join((*FORGE_DATA_SUBDIRS[pinned.root], pinned.relative))


def face_model_choices(
    controlnet_root: Path | None, forge_data_dir: Path | None = None
) -> tuple[FaceModelChoice, ...]:
    """Each face model with whether its files are on disk (by name; the run verifies bytes).

    The adapter (``models/ControlNet``) decides ``available``. Companion files in the Forge data folder are checked when the
    folder is known and otherwise flagged ``unchecked``.
    """

    from src.image_backends.forge_identity_files import _locate

    choices = []
    for model in face_models():
        missing: list[str] = []
        unchecked = False
        for pinned in model.files:
            if pinned.root != ROOT_CONTROLNET_DIR and forge_data_dir is None:
                unchecked = True
                continue
            if _locate(pinned, controlnet_root, forge_data_dir) is None:
                missing.append(_where(pinned))
        choices.append(FaceModelChoice(model.key, not missing, tuple(missing), unchecked))
    return tuple(choices)


__all__ = [
    "DEFAULT_MODEL",
    "DEFAULT_WEIGHT",
    "GUIDE",
    "LABEL",
    "RESOURCE_HINT_UNCHECKED",
    "FaceModelChoice",
    "face_model_choices",
    "face_models",
    "new_identity_unit",
    "order_identity_first",
    "preprocessor_for",
    "with_model",
]
