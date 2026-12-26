"""Multi-unit adapter at the existing PromptPack conditioning compile seam."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from src.assets.controlnet_identity import IDENTITY_MODALITIES
from src.conditioning.controlnet import FrozenControlNet, FrozenUnit, parse_units
from src.conditioning.pose_advisories import assess_geometry
from src.image_backends.comfy_zimage_pose import (
    POSE_MODEL,
    RATED_STRENGTH,
    pose_unit_problems,
)
from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID
from src.image_backends.openpose_capability import (
    assess_openpose_target,
    assess_zimage_pose_target,
)
from src.pipeline.openpose_compile import (
    OpenPoseCompileError,
    controlnet_sdxl_target,
    family_source,
)
from src.pipeline.policy_warnings import (
    CODE_CONTROLNET_GEOMETRY,
    CODE_CONTROLNET_PARTIAL_SLOTS,
    PolicyWarning,
)


def _slot_list(slots: tuple[int, ...]) -> str:
    """``(1, 2, 3, 5)`` -> ``"1-3, 5"`` (1-based, compact)."""

    ranges: list[str] = []
    start = previous = slots[0]
    for value in (*slots[1:], None):
        if value is not None and value == previous + 1:
            previous = value
            continue
        ranges.append(str(start) if start == previous else f"{start}-{previous}")
        if value is not None:
            start = previous = value
    return ", ".join(ranges)


def conditioning_advisories(
    conditioning: Any,
    *,
    target_size: tuple[int, int] | None,
    pose_slots: tuple[tuple[int, ...], int] | None = None,
) -> tuple[PolicyWarning, ...]:
    """CN-UX: the geometry and partial-slot warnings Preview and the Queue summary show (never a refusal).

    ``conditioning`` is a compiled slot (``CompiledConditioning`` or ``CompiledUnits``); ``pose_slots`` is the 1-based
    slots of the pack that declare enabled conditioning and the pack's slot count.
    """

    frozen = conditioning.frozen
    images = (
        [(unit.modality, unit.image) for unit in frozen.units]
        if isinstance(frozen, FrozenControlNet)
        else [("openpose", frozen)]
    )
    found: list[PolicyWarning] = []
    if target_size is not None and min(target_size) > 0:
        for modality, image in images:
            if modality in IDENTITY_MODALITIES:
                continue  # a reference picture is not a map laid over the image; its size says nothing about the result
            geometry = assess_geometry((image.width, image.height), target_size, image.resize_mode)
            if geometry is None:
                continue
            kind = "Pose" if modality == "openpose" else modality.capitalize()
            found.append(
                PolicyWarning(
                    code=CODE_CONTROLNET_GEOMETRY,
                    subject=f"{image.asset}@{target_size[0]}x{target_size[1]}",
                    title=(
                        f"{kind} map '{image.asset}' is {image.width}x{image.height} but the image is "
                        f"{target_size[0]}x{target_size[1]}."
                    ),
                    why=geometry.text,
                    fix=geometry.fix,
                    source_gate="controlnet_geometry",
                )
            )
    if pose_slots is not None:
        slots, total = pose_slots
        if slots and total > len(slots):
            found.append(
                PolicyWarning(
                    code=CODE_CONTROLNET_PARTIAL_SLOTS,
                    subject=f"slots {_slot_list(slots)} of {total}",
                    title=f"ControlNet applies to slot(s) {_slot_list(slots)} of {total}.",
                    why=(
                        "The other slots of this pack have no ControlNet unit and run without it; "
                        "each slot declares its own conditioning in the Prompt tab's Conditioning section."
                    ),
                    fix="Add the unit to the other slots if every image should follow the pose.",
                    source_gate="controlnet_partial_slots",
                )
            )
    return tuple(found)


@dataclass(frozen=True, slots=True)
class CompiledUnits:
    frozen: FrozenControlNet
    target: dict[str, Any]


def _compile_zimage_pose(
    build: Any, active: list[Any], target: Any, *, label: str, **kwargs: Any
) -> CompiledUnits:
    """One pose unit on Z-Image: its own pinned guide, on ComfyUI, the map frozen like every other."""

    from src.pipeline.image_engine_choice import image_engine_allows_comfy

    if len(active) != 1 or active[0].modality != "openpose":
        raise OpenPoseCompileError(f"{label}: Z-Image takes exactly one Pose / Body Position unit.")
    if kwargs["backend_id"] != COMFY_IMAGE_BACKEND_ID and not image_engine_allows_comfy():
        raise OpenPoseCompileError(
            f"{label}: the Z-Image pose guide runs on ComfyUI only; set the picture engine to Automatic or ComfyUI."
        )
    settings = active[0].settings
    problems = pose_unit_problems(settings)
    if problems:
        raise OpenPoseCompileError(f"{label}: {'; '.join(problems)}.")
    frozen = build.freeze_pose_map(
        replace(settings, model=POSE_MODEL.filename), label=f"{label} ControlNet unit 1 (openpose)"
    )
    warnings = []
    if settings.weight != RATED_STRENGTH:
        warnings.append(
            PolicyWarning(
                code=CODE_CONTROLNET_GEOMETRY,
                subject=f"z-image pose strength {settings.weight:g}",
                title=f"The Z-Image pose guide was rated at strength {RATED_STRENGTH:g}, not {settings.weight:g}.",
                why="It passed at 1.0 and failed at 0.65: the pose was followed less.",
                fix="Set the unit's strength to 1.",
                source_gate="zimage_pose_strength",
            )
        )
    if settings.model and settings.model != POSE_MODEL.filename:
        warnings.append(
            PolicyWarning(
                code=CODE_CONTROLNET_GEOMETRY,
                subject=f"z-image pose model {settings.model}",
                title=f"'{settings.model}' is not used: Z-Image has its own pose guide.",
                why=f"The guide is {POSE_MODEL.filename}.",
                fix="Nothing to do; the saved choice stays for other models.",
                source_gate="zimage_pose_model",
            )
        )
    return CompiledUnits(
        frozen=FrozenControlNet((FrozenUnit("openpose", frozen),)),
        target={
            "family": target.family,
            "family_source": target.evidence,
            "backend_id": COMFY_IMAGE_BACKEND_ID,
            "stage": "txt2img",
            **({"policy_warnings": [item.as_dict() for item in warnings]} if warnings else {}),
        },
    )


def compile_units(
    build: Any, raw: Any, *, stage_names: tuple[str, ...], **kwargs: Any
) -> CompiledUnits | None:
    selections = parse_units(raw)
    active = [unit for unit in selections if unit.settings.enabled]
    if not active:
        return None
    if "txt2img" not in stage_names:
        raise OpenPoseCompileError(
            f"{kwargs['label']}: ControlNet requires the base txt2img stage."
        )
    zimage = assess_zimage_pose_target(
        kwargs["policy_for"](kwargs["model_name"]), kwargs["backend_id"]
    )
    if zimage is not None:
        return _compile_zimage_pose(build, active, zimage, **kwargs)
    # N1b: an unclassified checkpoint is a warning (shown at Preview, accepted on Queue); observed runs outrank the
    # registry; a positively identified other family and a non-Forge backend stay real blocks.
    sdxl = controlnet_sdxl_target(
        kwargs["policy_for"](kwargs["model_name"]),
        kwargs["model_name"],
        kwargs["backend_id"],
        tuple(unit.modality for unit in active),
    )
    if not sdxl.allowed:
        raise OpenPoseCompileError(f"{kwargs['label']}: {sdxl.block}")
    policy = sdxl.policy
    target = assess_openpose_target(policy, kwargs["backend_id"])
    if not target.executable:
        raise OpenPoseCompileError(f"{kwargs['label']}: {target.message}")
    units = []
    for index, unit in enumerate(active):
        if unit.modality in IDENTITY_MODALITIES:
            # CL-0: the target was judged above (SDXL on Forge, txt2img); the reference is frozen from the identity folder.
            frozen_reference = build.freeze_identity_reference(
                unit.settings,
                label=f"{kwargs['label']} ControlNet unit {index + 1} ({unit.modality})",
            )
            units.append(FrozenUnit(unit.modality, frozen_reference, unit.preprocessor))
            continue
        compiled = build.compile_slot(
            unit.settings.to_dict(),
            **{
                **kwargs,
                "label": f"{kwargs['label']} ControlNet unit {index + 1} ({unit.modality})",
            },
        )
        assert compiled is not None
        units.append(FrozenUnit(unit.modality, compiled.frozen))
    return CompiledUnits(
        frozen=FrozenControlNet(tuple(units)),
        target={
            "family": policy.family,
            "family_source": family_source(policy),
            "backend_id": kwargs["backend_id"],
            "stage": "txt2img",
            **(
                {"policy_warnings": [item.as_dict() for item in sdxl.warnings]}
                if sdxl.warnings
                else {}
            ),
        },
    )
