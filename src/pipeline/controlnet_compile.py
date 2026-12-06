"""Multi-unit adapter at the existing PromptPack conditioning compile seam."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.assets.controlnet_identity import IDENTITY_MODALITIES
from src.conditioning.controlnet import FrozenControlNet, FrozenUnit, parse_units
from src.conditioning.pose_advisories import assess_geometry
from src.image_backends.openpose_capability import assess_openpose_target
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
