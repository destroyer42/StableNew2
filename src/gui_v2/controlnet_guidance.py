"""Toolkit-neutral guidance and local readiness for ordered ControlNet units (PR-GUI-UX-550).

Pure (no Tk, no I/O). It turns what the editor *already knows* (the raw ``controlnet.v1`` declaration, the scanned
reference-map listing, header evidence for installed ControlNet weights and the configured target) into plain-language
labels, help text and an editor-level readiness report. Friendly labels are presentation only: the persisted modality
identifiers stay ``openpose``, ``canny`` and ``depth``.

Nothing here edits a declaration, builds a backend payload or asserts execution eligibility. The report is the *editor*
check only; canonical Preview (the compiler freezing every enabled reference) and Forge admission remain the authorities
and are named as such in ``SCOPE_NOTE``.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from src.assets.controlnet_identity import IDENTITY_MODALITIES
from src.assets.controlnet_structure import (
    STATUS_NOT_SDXL,
    STATUS_SDXL,
    ControlNetModelOption,
    name_key,
)
from src.conditioning import identity_unit
from src.conditioning.controlnet import (
    CONTRACT,
    MAX_UNITS,
    MODALITIES,
    UNIT_CONTRACT,
    declaration_problems,
    parse_units,
)
from src.conditioning.openpose import (
    CONTROL_MODES,
    DEFAULT_CONTROL_MODE,
    DEFAULT_GUIDANCE_END,
    DEFAULT_GUIDANCE_START,
    DEFAULT_RESIZE_MODE,
    DEFAULT_WEIGHT,
    MAX_WEIGHT,
    MIN_WEIGHT,
    RESIZE_MODES,
    OpenPoseSelection,
)
from src.image_backends.comfy_zimage_pose import pose_unit_problems
from src.image_backends.forge_controlnet_units import MODEL_MODALITIES, model_problem
from src.image_backends.lora_weight_range import FAMILY_Z_IMAGE
from src.image_backends.openpose_capability import (
    REASON_CONFLICT,
    STATUS_UNSUPPORTED,
    STATUS_UNVERIFIED,
)

SEVERITY_OK = "ok"
SEVERITY_INFO = "info"
SEVERITY_WARNING = "warning"
SEVERITY_ERROR = "error"

STATE_NONE = "none"
STATE_INVALID = "invalid"
STATE_CONFLICT = "conflict"
STATE_DISABLED = "disabled"
STATE_BLOCKED = "blocked"
STATE_UNCONFIRMED = "unconfirmed"
STATE_LOCAL_OK = "local_ok"

#: The three readiness authorities are different questions; the editor only answers the first one.
SCOPE_NOTE = (
    "Editor check only. Preview (the compiler) validates the target and freezes each enabled reference with a SHA-256; "
    "Forge admission re-checks the models and modules the running Forge advertises before anything is sent."
)
EMPTY_LIBRARY_HELP = (
    "Add a pre-rendered OpenPose, Canny, or Depth reference image to the configured models/OpenPose library, then "
    "refresh, or use Create map from image to make one on request. Choosing a purpose does not prepare or generate the image."
)
NO_PREPROCESSING_NOTE = (
    "Preprocessor: None. Generation passes your saved map as-is and never detects poses, edges or depth. "
    "Create map from image makes one only when you ask, saves it to the library and queues nothing."
)
STRENGTH_HELP = (
    f"Controls how strongly the reference map influences generation ({MIN_WEIGHT:g}-{MAX_WEIGHT:g}). "
    "Higher values generally emphasize the reference more strongly. "
    "A new Edges or Depth unit starts at 0.5: in a blind test it kept the layout just as well as 1.0 "
    "and gave better pictures. A new Pose unit starts at 1.0."
)
#: What a NEW unit of a modality starts at. Edges and Depth were rated best at 0.5 (blind sitting, 2026-12-21).
#: This never changes how a saved unit without a weight reads: that stays ``DEFAULT_WEIGHT`` (1.0).
NEW_UNIT_WEIGHTS: dict[str, float] = {"canny": 0.5, "depth": 0.5}


def default_weight(modality: Any) -> float:
    """The strength a new unit of ``modality`` starts at (OpenPose and anything else: ``DEFAULT_WEIGHT``)."""

    return (
        NEW_UNIT_WEIGHTS.get(modality, DEFAULT_WEIGHT)
        if isinstance(modality, str)
        else DEFAULT_WEIGHT
    )


GUIDANCE_HELP = (
    "Start and end (0-1, start below end) are the portion of the diffusion process during which this map is applied. "
    "0 to 1 applies it throughout."
)
CONTROL_MODE_HELP: dict[str, str] = {
    "Balanced": "Balances the prompt and the reference map.",
    "My prompt is more important": "Gives the prompt more weight relative to the map.",
    "ControlNet is more important": "Gives the map priority and can overpower the prompt.",
}
RESIZE_HELP: dict[str, str] = {
    "Just Resize": "Stretches the map to the generation size; proportions can change.",
    "Crop and Resize": "Fills the generation size and crops edges; parts of the map can be lost.",
    "Resize and Fill": "Fits the whole map and pads the borders; subject scale can change.",
}


@dataclass(frozen=True, slots=True)
class ModalityGuide:
    modality: str
    label: str
    summary: str
    use_when: str
    limit: str


MODALITY_GUIDES: tuple[ModalityGuide, ...] = (
    ModalityGuide(
        "openpose",
        "Pose / Body Position",
        "Uses an existing pre-rendered OpenPose reference to guide approximate body position and limb arrangement.",
        "Use when approximate human body position or arrangement matters.",
        "Generation does not make a pose map; Create map from image makes one only when you ask.",
    ),
    ModalityGuide(
        "canny",
        "Edges / Structure",
        "Uses a pre-rendered Canny-style edge map to preserve outlines, silhouettes and structural boundaries.",
        "Use when the outlines or structure of an existing reference matter.",
        "Generation does not make an edge map; Create map from image makes one only when you ask.",
    ),
    ModalityGuide(
        "depth",
        "Depth / Spatial Layout",
        "Uses a pre-rendered depth map to guide spatial relationships and approximate scene geometry.",
        "Use when approximate spatial composition or distance relationships matter.",
        "Generation does not make a depth map; Create map from image makes one only when you ask.",
    ),
)
_GUIDES = {guide.modality: guide for guide in MODALITY_GUIDES}
MODALITY_LABELS: tuple[str, ...] = tuple(guide.label for guide in MODALITY_GUIDES)


def modality_label(modality: Any) -> str:
    """The friendly label, or the stored value untouched when it is not a supported modality."""

    if modality == "identity":
        return identity_unit.LABEL
    if modality == "identity_keypoints":
        return "Face keypoints (InstantID, same picture)"
    guide = _GUIDES.get(modality) if isinstance(modality, str) else None
    return guide.label if guide is not None else str(modality)


def modality_from_label(label: str) -> str | None:
    return next((guide.modality for guide in MODALITY_GUIDES if guide.label == label), None)


def guide_text(modality: Any) -> str:
    if modality == "identity":
        return identity_unit.GUIDE
    guide = _GUIDES.get(modality) if isinstance(modality, str) else None
    if guide is None:
        return "Unsupported modality: this unit is kept as saved and cannot run."
    return f"{guide.summary} {guide.use_when} {guide.limit}"


def new_unit(modality: str, *, asset: str = "", model: str = "") -> dict[str, Any]:
    """A fresh unit carrying the canonical defaults (``OpenPoseSelection``); the asset is still to be chosen."""

    if modality not in MODALITIES:
        raise ValueError(f"unsupported ControlNet modality: {modality}")
    return {
        **OpenPoseSelection(asset=asset, model=model, weight=default_weight(modality)).to_dict(),
        "contract": UNIT_CONTRACT,
        "modality": modality,
    }


def advanced_is_customized(unit: Mapping[str, Any]) -> bool:
    """Whether the Advanced controls hold anything but the canonical defaults (or something unreadable)."""

    defaults: dict[str, Any] = {
        "guidance_start": DEFAULT_GUIDANCE_START,
        "guidance_end": DEFAULT_GUIDANCE_END,
        "control_mode": DEFAULT_CONTROL_MODE,
        "resize_mode": DEFAULT_RESIZE_MODE,
    }
    return any(unit.get(key, default) != default for key, default in defaults.items())


# ------------------------------------------------------------------ model candidates


@dataclass(frozen=True, slots=True)
class ModelChoice:
    name: str
    #: SDXL header evidence status for the installed weight.
    evidence: str
    #: Empty when the editor sees no reason the model cannot serve the modality; otherwise why not.
    problem: str
    ambiguous: bool = False

    @property
    def compatible(self) -> bool:
        return not self.problem and not self.ambiguous


def _installed_counts(models: Sequence[ControlNetModelOption]) -> Counter[str]:
    return Counter(name_key(option.name) for option in models)


def model_choices(
    modality: str, models: Sequence[ControlNetModelOption]
) -> tuple[ModelChoice, ...]:
    """Every installed weight with its fit for ``modality`` (a projection of ``model_problem``; nothing is hidden)."""

    counts = _installed_counts(models)
    choices = []
    for option in models:
        ambiguous = counts[name_key(option.name)] > 1
        choices.append(
            ModelChoice(
                option.name,
                option.evidence.status,
                model_problem(modality, option.name, option.evidence.status),
                ambiguous,
            )
        )
    return tuple(choices)


def recommended_model(modality: str, models: Sequence[ControlNetModelOption]) -> str | None:
    """The single installed weight that is positively SDXL *and* a documented ``modality`` model, else ``None``.

    Two candidates (or an ambiguous name) is no recommendation: the operator chooses.
    """

    fits = [choice for choice in model_choices(modality, models) if choice.compatible]
    return fits[0].name if len(fits) == 1 else None


def documented_models(modality: str) -> tuple[str, ...]:
    return tuple(name for name, known in MODEL_MODALITIES.items() if known == modality)


# ------------------------------------------------------------------ readiness


@dataclass(frozen=True, slots=True)
class UnitReadiness:
    index: int
    state: str
    summary: str
    details: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ConditioningReadiness:
    state: str
    units: tuple[UnitReadiness, ...]
    message: str = ""

    @property
    def text(self) -> str:
        return self.message or "\n".join(unit.summary for unit in self.units) or "No enabled units."


def target_notice(target: Any) -> str:
    """CN-UX: the up-front sentence for a selected checkpoint or backend that cannot run ControlNet at all.

    Empty when the target can run it, or is only unverified (N1b: that is a warning Preview shows with the fix). It never
    edits or removes a saved unit; Preview and dispatch still refuse them while the target cannot run them.
    """

    if target is None or getattr(target, "executable", False):
        return ""
    if getattr(target, "status", "") != STATUS_UNSUPPORTED:
        return ""
    return (
        "ControlNet only runs on SDXL checkpoints on the Forge backend here, and the selected target cannot use it: "
        f"{target.message} Units saved in this slot are kept, but Preview will refuse them until you select an "
        "SDXL checkpoint."
    )


_UNIT_PROBLEM = re.compile(r"^ControlNet unit (\d+): ")


def _name_unit_kind(problem: str, raw: Any) -> str:
    """``ControlNet unit 1: ...`` becomes ``unit 1 (Pose / Body Position): ...`` so the unit it is about is clear."""

    found = _UNIT_PROBLEM.match(problem)
    units = raw.get("units") if isinstance(raw, Mapping) else None
    if found is None or not isinstance(units, list):
        return problem
    position = int(found.group(1))
    unit = units[position - 1] if 0 < position <= len(units) else None
    if not isinstance(unit, Mapping):
        return problem
    kind = modality_label(unit.get("modality", "?"))
    return f"unit {position} ({kind}): " + problem[found.end() :]


def _missing_picture(name: str, is_face: bool) -> str:
    if is_face:
        return f"face picture '{name}' is not in the face reference folder (kept in the pack)"
    return f"reference map '{name}' is missing from models/OpenPose (kept in the pack)"


def _model_blockers(modality: str, name: str, option: ControlNetModelOption) -> list[str]:
    """Why an installed pose or structure model (``name`` as displayed) cannot be used for ``modality``."""

    blockers: list[str] = []
    known = MODEL_MODALITIES.get(name_key(option.name))
    if option.evidence.status == STATUS_NOT_SDXL:
        blockers.append(f"'{name}' is not an SDXL ControlNet ({option.evidence.detail})")
    elif option.evidence.status != STATUS_SDXL:
        blockers.append(
            f"SDXL structure of '{name}' is unverified ({option.evidence.detail}); "
            "admission requires positive SDXL evidence"
        )
    elif known is None:
        blockers.append(
            f"'{name}' is not a documented {modality_label(modality)} model; "
            f"admission accepts: {', '.join(documented_models(modality))}"
        )
    elif known != modality:
        blockers.append(
            f"'{name}' is documented for {modality_label(known)}, not {modality_label(modality)}"
        )
    return blockers


def describe_readiness(
    raw: Any,
    *,
    target: Any = None,
    library_identities: Collection[str] | None = None,
    library_error: str = "",
    reference_identities: Collection[str] | None = None,
    models: Sequence[ControlNetModelOption] = (),
    resources_loaded: bool = False,
    legacy_present: bool = False,
    shown: Callable[[str], str] = str,
) -> ConditioningReadiness:
    """What the editor can say about the declaration. ``Cannot execute`` only for definite refusals.

    ``shown`` maps a library/model name to what may be displayed (the redaction hook). ``reference_identities`` are the
    pictures of the identity reference folder, the only one a face unit's picture is read from.
    """

    if raw is None:
        return ConditioningReadiness(
            STATE_CONFLICT if legacy_present else STATE_NONE,
            (),
            (
                "This slot also has an old OpenPose reference that could not be turned into a unit; "
                "Preview refuses this slot until it is removed."
                if legacy_present
                else "No ControlNet units. Choose what a unit should control to add one (up to two, in order)."
            ),
        )
    problems = declaration_problems(raw)
    if problems:
        pending = [
            _name_unit_kind(item.replace("asset is empty", "no reference map chosen yet"), raw)
            for item in problems
        ]
        awaiting = all(item.endswith("asset is empty") for item in problems)
        return ConditioningReadiness(
            STATE_INVALID,
            (),
            "Cannot execute: "
            + "; ".join(pending)
            + (
                ". Choose a reference map."
                if awaiting
                else ". The saved declaration is kept until you remove it."
            ),
        )
    counts = _installed_counts(models)
    installed = {name_key(option.name): option for option in models}
    # N1b: a checkpoint StableNew has not classified (or whose records conflict) is a warning, not a blocker;
    # Preview freezes it with why and the fix and Queue records it. A positively identified other family, an exact
    # profile and a non-Forge backend stay definite refusals.
    target_blocker = target_warning = ""
    if target is None:
        target_blocker = "Select an SDXL checkpoint on Forge."
    elif not target.executable:
        if target.status == STATUS_UNVERIFIED or target.reason == REASON_CONFLICT:
            target_warning = (
                "Warning: StableNew has not confirmed this checkpoint as SDXL; Preview shows why and how to fix it, "
                "and Queue runs it anyway."
            )
        else:
            target_blocker = target.message
    results = []
    for index, unit in enumerate(parse_units(raw)):
        prefix = f"Unit {index + 1} ({modality_label(unit.modality)}): "
        if not unit.settings.enabled:
            results.append(
                UnitReadiness(
                    index, STATE_DISABLED, prefix + "disabled; kept in the pack and not sent."
                )
            )
            continue
        blockers: list[str] = []
        unconfirmed: list[str] = []
        is_face = unit.modality in IDENTITY_MODALITIES
        if legacy_present:
            blockers.append(
                "a legacy OpenPose declaration is also saved in this slot; Preview refuses both together"
            )
        if not resources_loaded:
            unconfirmed.append("refresh resources to check local availability")
        elif library_error:
            unconfirmed.append("resource refresh failed: " + library_error)
        else:
            known_pictures = reference_identities if is_face else library_identities
            if known_pictures is not None and unit.settings.asset not in known_pictures:
                blockers.append(_missing_picture(shown(unit.settings.asset), is_face))
        model = unit.settings.model
        key = name_key(model)
        if getattr(target, "family", "") == FAMILY_Z_IMAGE:
            # Z-Image has one pose guide of its own, so there is no model to choose.
            if unit.modality != "openpose":
                blockers.append("Z-Image takes a Pose / Body Position unit only")
            blockers.extend(pose_unit_problems(unit.settings))
        elif not model:
            blockers.append("choose a ControlNet model")
        elif resources_loaded and not library_error:
            if counts[key] == 0:
                blockers.append(
                    f"ControlNet model '{shown(model)}' is not installed in models/ControlNet "
                    "(kept in the pack)"
                )
            elif counts[key] > 1:
                blockers.append(
                    f"more than one installed weight is named '{shown(model)}'; admission refuses "
                    "an ambiguous model"
                )
            elif not is_face:  # a face model's name is pinned: ``parse_units`` admitted it, the run checks its bytes
                blockers.extend(_model_blockers(unit.modality, shown(model), installed[key]))
        if target_blocker:
            blockers.append(target_blocker)
        if blockers:
            state, text = STATE_BLOCKED, "Cannot execute: " + "; ".join(blockers)
            if unconfirmed:
                text += " (also not yet confirmed: " + "; ".join(unconfirmed) + ")"
        elif unconfirmed:
            state, text = STATE_UNCONFIRMED, "Not yet confirmed: " + "; ".join(unconfirmed)
        else:
            state = STATE_LOCAL_OK
            text = "Local resources compatible; Preview and Forge admission remain required."
        if target_warning and not blockers:
            text += " " + target_warning
        results.append(UnitReadiness(index, state, prefix + text))
    states = {unit.state for unit in results}
    overall = next(
        (
            state
            for state in (STATE_BLOCKED, STATE_UNCONFIRMED, STATE_LOCAL_OK, STATE_DISABLED)
            if state in states
        ),
        STATE_NONE,
    )
    return ConditioningReadiness(overall, tuple(results))


def _part_of_run(settings: OpenPoseSelection) -> str:
    """Which part of the steps a unit guides, said only when it is not all of them."""

    start, end = settings.guidance_start, settings.guidance_end
    if (start, end) == (DEFAULT_GUIDANCE_START, DEFAULT_GUIDANCE_END):
        return ""
    return f", guidance {start:g} to {end:g}"


def ordered_summary(raw: Any, shown: Callable[[str], str] = str) -> str:
    """The ordered conditioning at a glance (names, no paths); empty when the declaration is not readable."""

    if declaration_problems(raw) or raw is None:
        return ""
    lines = []
    for index, unit in enumerate(parse_units(raw)):
        settings = unit.settings
        state = "" if settings.enabled else " [disabled: not sent]"
        lines.append(
            f"{index + 1}. {modality_label(unit.modality)}: {shown(settings.asset)}, "
            f"model {shown(settings.model) or '(none)'}, strength {settings.weight:g}{_part_of_run(settings)}{state}"
        )
    return "\n".join(lines)


def unit_choice_label(index: int, unit: Mapping[str, Any]) -> str:
    suffix = "" if unit.get("enabled", True) is True else " (disabled)"
    if not str(unit.get("asset", "")).strip():
        suffix += " (no picture)" if unit.get("modality") == "identity" else " (no map)"
    return f"Unit {index + 1}: {modality_label(unit.get('modality', '?'))}{suffix}"


def accepts_new_unit(raw: Any) -> bool:
    return raw is None or (
        isinstance(raw, Mapping)
        and set(raw) == {"contract", "units"}
        and raw.get("contract") == CONTRACT
        and isinstance(raw.get("units"), list)
        and all(isinstance(unit, Mapping) for unit in raw["units"])
        and len(identity_unit.unit_groups(raw["units"])) < MAX_UNITS  # an InstantID pair is one
    )


__all__ = [
    "CONTROL_MODES",
    "CONTROL_MODE_HELP",
    "EMPTY_LIBRARY_HELP",
    "GUIDANCE_HELP",
    "MODALITY_GUIDES",
    "MODALITY_LABELS",
    "NO_PREPROCESSING_NOTE",
    "RESIZE_HELP",
    "RESIZE_MODES",
    "SCOPE_NOTE",
    "STATE_BLOCKED",
    "STATE_CONFLICT",
    "STATE_DISABLED",
    "STATE_INVALID",
    "STATE_LOCAL_OK",
    "STATE_NONE",
    "STATE_UNCONFIRMED",
    "STRENGTH_HELP",
    "NEW_UNIT_WEIGHTS",
    "default_weight",
    "ConditioningReadiness",
    "ModalityGuide",
    "ModelChoice",
    "UnitReadiness",
    "accepts_new_unit",
    "advanced_is_customized",
    "describe_readiness",
    "documented_models",
    "guide_text",
    "model_choices",
    "modality_from_label",
    "modality_label",
    "new_unit",
    "ordered_summary",
    "recommended_model",
    "target_notice",
    "unit_choice_label",
]
