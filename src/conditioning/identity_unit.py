"""The face-reference (identity) ControlNet unit as the editors author it: one builder for the PC panel and the phone.

REFPACK-IDENTITY-UNIT. The compiler already reads ``identity`` units (``conditioning.controlnet``); this module is the single
place that *makes* one, so the PC units editor, the phone prompt-row sheet and the hand-written qualification JSON
(``tools/qualification/char_lib_cls1``, arm A2) all produce the same dict. It is pure: no Tk, no network, nothing is hashed.

The single-unit face methods (IP-Adapter Plus Face, FaceID Plus v2) make one unit. InstantID (INSTANTID-USE) is two units
that travel together, the face adapter and the face keypoints: the user picks one model and one picture, and
``new_identity_units``, ``with_face_model`` and ``unit_groups`` make, switch and move both halves as one.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.assets.controlnet_identity import (
    FORGE_DATA_SUBDIRS,
    IDENTITY_KEYPOINTS_MODALITY,
    IDENTITY_MODALITIES,
    IDENTITY_MODALITY,
    IDENTITY_MODELS,
    METHOD_FACEID_PLUS_V2,
    METHOD_INSTANTID,
    METHOD_PLUS_FACE,
    ROOT_CONTROLNET_DIR,
    IdentityModel,
    PinnedFile,
    identity_model,
)
from src.conditioning.controlnet import MAX_TOTAL_UNITS, UNIT_CONTRACT
from src.conditioning.openpose import OpenPoseSelection, new_declaration

#: The design's pick (ref-pack-design.md section 1): FaceID Plus v2 at 0.8 on one reference picture.
DEFAULT_MODEL = "ip-adapter-faceid-plusv2_sdxl"
DEFAULT_WEIGHT = 0.8
DEFAULT_GUIDANCE_START = 0.0
DEFAULT_GUIDANCE_END = 1.0
_FACE_METHODS = (METHOD_FACEID_PLUS_V2, METHOD_PLUS_FACE, METHOD_INSTANTID)

#: InstantID's own defaults: variant V4 of ID-COLOUR (docs/work_packages/ID-COLOUR_instantid_colour_check.md).
INSTANTID_MODEL = "instant-id_face-adapter_sdxl"
INSTANTID_KEYPOINTS_MODEL = "instant-id_controlnet_sdxl"
INSTANTID_WEIGHT = 0.6
KEYPOINTS_WEIGHT = 0.7
KEYPOINTS_GUIDANCE_START = 0.0
KEYPOINTS_GUIDANCE_END = 0.6
#: The CFG those settings were checked with. CFG is a setting of the whole run, so it is only ever suggested.
INSTANTID_CFG = 4.5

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
    """The documented, hash-pinned face models: the design's pick first, InstantID (two units) last."""

    found = [
        item
        for item in IDENTITY_MODELS.values()
        if item.modality == IDENTITY_MODALITY and item.method in _FACE_METHODS
    ]
    return tuple(
        sorted(
            found,
            key=lambda item: (item.key != DEFAULT_MODEL, is_instantid(item.key), item.key),
        )
    )


def is_instantid(model: Any) -> bool:
    """Whether ``model`` names InstantID's face adapter, the half the user picks."""

    known = identity_model(str(model or ""))
    return known is not None and known.key == INSTANTID_MODEL


def default_weight(model: str) -> float:
    return INSTANTID_WEIGHT if is_instantid(model) else DEFAULT_WEIGHT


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


def _keypoints_unit(
    adapter: Mapping[str, Any],
    *,
    weight: float = KEYPOINTS_WEIGHT,
    guidance_start: float = KEYPOINTS_GUIDANCE_START,
    guidance_end: float = KEYPOINTS_GUIDANCE_END,
) -> dict[str, Any]:
    """InstantID's second half, on the adapter's own picture and switched on or off with it."""

    known = IDENTITY_MODELS[INSTANTID_KEYPOINTS_MODEL]
    return {
        **OpenPoseSelection(
            asset=str(adapter.get("asset") or ""), model=INSTANTID_KEYPOINTS_MODEL
        ).to_dict(),
        "enabled": adapter.get("enabled", True),
        "contract": UNIT_CONTRACT,
        "modality": IDENTITY_KEYPOINTS_MODALITY,
        "preprocessor": known.module,
        "weight": float(weight),
        "guidance_start": float(guidance_start),
        "guidance_end": float(guidance_end),
    }


def new_identity_units(
    asset: str,
    *,
    model: str = DEFAULT_MODEL,
    weight: float | None = None,
    keypoints_weight: float = KEYPOINTS_WEIGHT,
    keypoints_start: float = KEYPOINTS_GUIDANCE_START,
    keypoints_end: float = KEYPOINTS_GUIDANCE_END,
) -> list[dict[str, Any]]:
    """Every unit ``model`` needs for one face picture: one, or both InstantID halves. No weight is the model's own."""

    unit = new_identity_unit(
        asset, model=model, weight=default_weight(model) if weight is None else weight
    )
    if not is_instantid(model):
        return [unit]
    return [
        unit,
        _keypoints_unit(
            unit,
            weight=keypoints_weight,
            guidance_start=keypoints_start,
            guidance_end=keypoints_end,
        ),
    ]


def unit_groups(units: Sequence[Any]) -> list[list[int]]:
    """The unit positions as the user sees them: each unit alone, InstantID's adapter with its keypoints.

    Half a pair (a hand-edited pack) stays a unit of its own, so it can be seen and removed.
    """

    def of(modality: str) -> list[int]:
        return [
            index
            for index, unit in enumerate(units)
            if isinstance(unit, Mapping) and unit.get("modality") == modality
        ]

    adapters = [i for i in of(IDENTITY_MODALITY) if is_instantid(units[i].get("model"))]
    keypoints = of(IDENTITY_KEYPOINTS_MODALITY)
    paired = len(adapters) == len(keypoints) == 1
    return [
        [index, keypoints[0]] if paired and index == adapters[0] else [index]
        for index in range(len(units))
        if not (paired and index == keypoints[0])
    ]


def with_face_model(units: Sequence[Any], index: int, model: str) -> list[Any]:
    """``units`` with the face unit at ``index`` on another model: InstantID brings its second half, any other drops it.

    A strength still at the old model's default follows the new model; one the user set stays. ``ValueError`` when
    there is no room for the second half.
    """

    old = units[index]
    unit = with_model(old, model)
    if old.get("weight") == default_weight(str(old.get("model") or "")):
        unit["weight"] = default_weight(model)
    group = next(group for group in unit_groups(units) if index in group)
    second = [units[i] for i in group if i != index]
    if not is_instantid(model):
        second = []
    elif not second and not any(
        isinstance(u, Mapping) and u.get("modality") == IDENTITY_KEYPOINTS_MODALITY for u in units
    ):
        second = [_keypoints_unit(unit)]
    changed = []
    for position, item in enumerate(units):
        if position == index:
            changed += [unit, *second]
        elif position not in group:
            changed.append(item)
    if len(changed) > MAX_TOTAL_UNITS:
        raise ValueError(
            f"InstantID uses two of the {MAX_TOTAL_UNITS} units; remove a pose or structure unit first"
        )
    return changed


def order_identity_first(units: list[Any]) -> list[Any]:
    """Identity units before pose units, otherwise in the order given (what the compiler's CL-0 tests expect)."""

    def is_identity(unit: Any) -> bool:
        return isinstance(unit, Mapping) and unit.get("modality") in IDENTITY_MODALITIES

    return [u for u in units if is_identity(u)] + [u for u in units if not is_identity(u)]


@dataclass(frozen=True, slots=True)
class FaceModelChoice:
    key: str
    available: bool
    #: Plain words naming what is missing (empty when everything checkable is there).
    missing: tuple[str, ...] = ()
    unchecked: bool = False

    def say(self) -> str:
        name = f"InstantID ({self.key})" if is_instantid(self.key) else self.key
        if self.available:
            return f"{name}: installed" + (
                " (companion files checked at run)" if self.unchecked else ""
            )
        return f"{name}: missing {', '.join(self.missing)}"


def model_label(model: str) -> str:
    """The name a list shows for a face model: its file name, with InstantID's in plain words."""

    return "InstantID" if is_instantid(model) else str(model)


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
        files = model.files
        if is_instantid(model.key):  # both halves' files, a shared one named once
            files = tuple(
                dict.fromkeys((*files, *IDENTITY_MODELS[INSTANTID_KEYPOINTS_MODEL].files))
            )
        for pinned in files:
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
    "INSTANTID_CFG",
    "INSTANTID_KEYPOINTS_MODEL",
    "INSTANTID_MODEL",
    "INSTANTID_WEIGHT",
    "KEYPOINTS_GUIDANCE_END",
    "KEYPOINTS_GUIDANCE_START",
    "KEYPOINTS_WEIGHT",
    "LABEL",
    "RESOURCE_HINT_UNCHECKED",
    "FaceModelChoice",
    "default_weight",
    "face_model_choices",
    "face_models",
    "is_instantid",
    "model_label",
    "new_identity_unit",
    "new_identity_units",
    "order_identity_first",
    "preprocessor_for",
    "unit_groups",
    "with_face_model",
    "with_model",
]
