"""PromptPack editor readiness (PR-IMG-MODELS-158): structure and target readiness are different answers.

*Structural validity* says the authored pack is well formed. *Target readiness* says what the selected target's exact
profile will refuse or adapt when the compiler later runs. This module evaluates both from the editor's **in-memory**
pack (never an older on-disk copy) and from the canonical ``ModelPolicy``/adaptation/profile validators, and it is pure:
no Tk, file, network, scan, hash or write. It never mutates, adapts or saves the pack and it states its own limits.

It deliberately does *not* claim execution readiness. The compiler consumes the pack's saved file plus the Pipeline-tab
stage selection and the Override-pack-configs choice, which an editor does not own. Rebuilding that controller-owned
configuration here would be a second compile authority, so the final answer stays with Preview/the compiler.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from src.conditioning.openpose import declaration_enabled, declaration_problems, parse_declaration
from src.image_backends.comfy_klein_profile import (
    KleinComfyProfile,
    KleinComfyProfileError,
    check_klein_comfy_negative,
)
from src.image_backends.comfy_zimage_pose import pose_unit_problems
from src.image_backends.comfy_zimage_profile import ZImageComfyProfile
from src.image_backends.exact_model_profile import profile_prompt_refusal
from src.image_backends.forge_zimage_profile import ZImageProfile, zimage_size_swap
from src.image_backends.frozen_negative import policy_at_saved_steps
from src.image_backends.model_policy import (
    CONTROL_GEOMETRY,
    ModelPolicy,
    resolve_model_profile_for_policy,
)
from src.image_backends.openpose_capability import (
    STATUS_UNVERIFIED as OPENPOSE_TARGET_UNVERIFIED,
)
from src.image_backends.openpose_capability import (
    assess_openpose_target,
    assess_zimage_pose_target,
)
from src.image_backends.operation_compatibility import (
    GEOMETRY_UNSUPPORTED,
    OperationRequest,
    assess_operation,
)
from src.image_backends.size_range import SizeRange, nearest_size
from src.prompting.prompt_adaptation import (
    EFFECT_DROPPED,
    EFFECT_REWRITTEN,
    PromptAdaptationInput,
    adapt_prompt_for_target,
)
from src.prompting.prompt_compatibility import target_is_unverified, target_label
from src.utils.negative_helpers_v2 import new_global_terms

_MATRIX_MARKER = re.compile(r"\[\[\s*([^\[\]\n]+?)\s*\]\]")
_MAX_VARIANTS = 64
#: ``((width, height) of the pack, (width, height) to use instead)``.
SizeOffer = tuple[tuple[int, int], tuple[int, int]]


@dataclass(frozen=True, slots=True)
class PackStructure:
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def valid(self) -> bool:
        return not self.errors


@dataclass(frozen=True, slots=True)
class PackReadiness:
    #: ``"unsaved editor state"`` or ``"saved pack file"``: exactly which version was evaluated.
    evaluated: str
    structure: PackStructure
    target_label: str
    #: What the target's exact profile/compiler will refuse for this pack as authored.
    refusals: tuple[str, ...] = ()
    #: What the compiler will adapt or omit (the saved pack is never changed): stable operation codes, and a size swap.
    notes: tuple[str, ...] = ()
    #: ``False`` when no exact evidence exists for the target (nothing is claimed or refused).
    target_checked: bool = False
    limits: str = ""
    #: ``(the pack's size, the nearest one the target supports)`` when its size is refused. An offer: nothing is changed.
    size_offer: SizeOffer | None = None

    @property
    def clean(self) -> bool:
        return self.structure.valid and not self.refusals

    def lines(self) -> tuple[str, ...]:
        out = [
            f"Evaluated: {self.evaluated}.",
            "Structure: valid." if self.structure.valid else "Structure: INVALID.",
        ]
        out.extend(f"  - {item}" for item in (*self.structure.errors, *self.structure.warnings))
        out.append(self.target_label)
        if not self.target_checked:
            out.append(
                "  - No exact capability evidence for this target; nothing is claimed or refused here."
            )
        out.extend(f"  - Will be refused: {item}" for item in self.refusals)
        out.extend(
            f"  - Will be adapted at compile (pack unchanged): {item}" for item in self.notes
        )
        if self.limits:
            out.append(self.limits)
        return tuple(out)


def validate_pack_structure(pack: Any) -> PackStructure:
    """Structural checks of the in-memory pack's Matrix (the checks Validate was always meant to run)."""

    errors: list[str] = []
    warnings: list[str] = []
    matrix = getattr(pack, "matrix", None)
    if matrix is not None and getattr(matrix, "enabled", False):
        slots = list(getattr(matrix, "slots", []) or [])
        if not slots:
            warnings.append("Matrix enabled but no slots defined")
        for slot in slots:
            name = str(getattr(slot, "name", "") or "")
            if not name:
                errors.append("Matrix slot missing name")
            elif not getattr(slot, "values", None):
                warnings.append(f"Matrix slot '{name}' has no values")
    for prompt_slot in getattr(pack, "slots", []) or []:
        from src.conditioning.controlnet import declaration_problems as unit_problems

        multi = getattr(prompt_slot, "controlnet_units", None)
        if multi is not None:
            if getattr(prompt_slot, "openpose", None) is not None:
                errors.append(
                    f"Slot {int(prompt_slot.index) + 1}: choose either legacy OpenPose or ordered ControlNet units"
                )
            errors.extend(
                f"Slot {int(prompt_slot.index) + 1}: {problem}" for problem in unit_problems(multi)
            )
        raw = getattr(prompt_slot, "openpose", None)
        if raw is None:
            continue
        row = int(getattr(prompt_slot, "index", 0)) + 1
        problems = declaration_problems(raw)
        if problems:
            errors.append(f"Slot {row}: OpenPose conditioning is invalid: {'; '.join(problems)}")
        elif declaration_enabled(raw) and not parse_declaration(raw).model:
            warnings.append(f"Slot {row}: OpenPose conditioning has no ControlNet model selected")
    return PackStructure(tuple(errors), tuple(warnings))


def _marker_filler(chosen: Mapping[str, str]) -> Callable[[re.Match[str]], str]:
    return lambda match: chosen.get(match.group(1).strip(), "x")


def _variants(text: str, matrix_values: Mapping[str, tuple[str, ...]]) -> Iterable[str]:
    """The authored text with each Matrix marker replaced by each of its values (bounded; one slot varied at a time)."""

    names = [match.group(1) for match in _MATRIX_MARKER.finditer(text)]
    if not names:
        yield text
        return
    firsts = {name: (matrix_values.get(name) or ("x",))[0] for name in names}
    produced = 0
    for name in dict.fromkeys(names):
        for value in matrix_values.get(name) or ("x",):
            chosen = {**firsts, name: value}
            yield _MATRIX_MARKER.sub(_marker_filler(chosen), text)
            produced += 1
            if produced >= _MAX_VARIANTS:
                return


def _klein_comfy_negative_refusal(
    profile: KleinComfyProfile,
    positive: str,
    negative: str,
    matrix_values: Mapping[str, tuple[str, ...]],
) -> str | None:
    """The job's own refusal of this row's negative prompt (too long to apply), or ``None``. Nothing is trimmed."""

    longest_positive, longest_negative = (
        max(_variants(text, matrix_values), key=len) for text in (positive, negative)
    )
    try:
        check_klein_comfy_negative(profile, longest_negative, longest_positive)
    except KleinComfyProfileError as error:
        return str(error)
    return None


def _saved_negative(preset: Mapping[str, Any], default: str = "") -> str:
    """The negative prompt a job puts before each row's own: the pack's saved one, else the application default."""

    nested = preset.get("txt2img")
    section: Mapping[str, Any] = nested if isinstance(nested, Mapping) else preset
    value = section["negative_prompt"] if "negative_prompt" in section else default
    return str(value or "").strip()


def job_negatives(config_manager: Any, switch: Mapping[str, Any] | None = None) -> dict[str, str]:
    """What a new job adds around a pack's negative, as ``assess_pack_readiness`` keywords. Read-only.

    ``switch`` is the live global negative (``enabled``, ``text``); without one the saved setting counts.
    """

    if switch is None:
        switch = {
            "enabled": config_manager.get_global_negative_enabled(),
            "text": config_manager.get_global_negative_prompt(),
        }
    section = config_manager.resolve_config().get("txt2img") or {}
    return {
        "global_negative": str(switch.get("text") or "").strip() if switch.get("enabled") else "",
        "default_negative": str(section.get("negative_prompt") or "").strip(),
    }


def _saved_geometry(preset: Mapping[str, Any]) -> tuple[int | None, int | None]:
    nested = preset.get("txt2img")
    section: Mapping[str, Any] = nested if isinstance(nested, Mapping) else preset
    try:
        return int(section["width"]), int(section["height"])
    except (KeyError, TypeError, ValueError):
        return None, None


def _size_offer(policy: ModelPolicy, width: int, height: int) -> SizeOffer | None:
    control = policy.control(CONTROL_GEOMETRY)
    rule = control.size_rule if isinstance(control.size_rule, SizeRange) else None
    listed = [(int(w), int(h)) for w, h in (control.offered or control.allowed or ())]
    nearest = nearest_size(listed, rule, width, height)
    return ((width, height), nearest) if nearest is not None else None


def _zimage_pose_refusals(
    slot: Any, policy: ModelPolicy, backend_id: str | None
) -> tuple[str, ...] | None:
    """A Z-Image slot's units by the compiler's own rules; ``None`` when this is not such a slot."""

    from src.conditioning.controlnet import enabled, parse_units

    declared = getattr(slot, "controlnet_units", None)
    if not (enabled(declared) and assess_zimage_pose_target(policy, backend_id)):
        return None
    try:
        on = [unit for unit in parse_units(declared) if unit.settings.enabled]
    except ValueError:
        on = []
    problems = [text for unit in on for text in pose_unit_problems(unit.settings)]
    if len(on) != 1 or on[0].modality != "openpose":
        problems.insert(0, "Z-Image takes exactly one Pose / Body Position unit")
    row = int(getattr(slot, "index", 0)) + 1
    return (f"row {row}: {'; '.join(problems)}",) if problems else ()


def assess_pack_readiness(
    pack: Any,
    policy: ModelPolicy,
    *,
    model_name: str | None,
    backend_id: str | None,
    dirty: bool,
    render_text: Callable[[Any], str] = lambda slot: str(getattr(slot, "text", "") or ""),
    lora_resolver: Any = None,
    global_negative: str = "",
    default_negative: str = "",
) -> PackReadiness:
    """Evaluate one in-memory pack against one selected target. Pure; mutates nothing."""

    policy = policy_at_saved_steps(policy, getattr(pack, "preset_data", None))
    refusals: list[str] = []
    size_notes: list[str] = []
    size_offer: SizeOffer | None = None
    profile = resolve_model_profile_for_policy(policy)
    if policy.qualified:
        width, height = _saved_geometry(getattr(pack, "preset_data", {}) or {})
        if isinstance(profile, ZImageProfile) and width is not None and height is not None:
            size = zimage_size_swap(profile, width, height)
            if size is not None:  # the compiler swaps it, so it is a note here and not a refusal
                size_notes.append(f"size {width}x{height} \u2192 {size[0]}x{size[1]}")
                width, height = size
        assessment = assess_operation(
            policy,
            OperationRequest(
                stages=("txt2img",), backend_id=backend_id, width=width, height=height
            ),
        )
        refusals.extend(problem.message for problem in assessment.problems)
        if width is not None and height is not None:
            if isinstance(profile, ZImageComfyProfile):
                size = zimage_size_swap(profile.forge, width, height)
                if (
                    size is not None
                ):  # refused with the size to use instead, as for Klein on ComfyUI
                    refusals.append(
                        f"size {width}x{height} is not supported; the nearest is {size[0]}x{size[1]}"
                    )
                    size_offer = ((width, height), size)
            if any(problem.code == GEOMETRY_UNSUPPORTED for problem in assessment.problems):
                size_offer = _size_offer(policy, width, height)

    matrix_values = {
        str(getattr(slot, "name", "")): tuple(str(v) for v in (getattr(slot, "values", None) or ()))
        for slot in (getattr(getattr(pack, "matrix", None), "slots", None) or [])
        if getattr(slot, "name", "")
    }
    adapted: set[str] = set()
    incomplete = False
    preset_negative = _saved_negative(getattr(pack, "preset_data", {}) or {}, default_negative)
    # The global words as this target's compile would write them (only a model that takes them gets any).
    global_words = (
        adapt_prompt_for_target(
            policy, PromptAdaptationInput(positive_text="", negative_text=global_negative)
        ).negative_text.strip()
        if global_negative and policy.global_negative_applies
        else ""
    )
    for slot in getattr(pack, "slots", []) or []:
        text = render_text(slot)
        negative = str(getattr(slot, "negative", "") or "")
        if not (text.strip() or negative.strip()):
            continue
        plan = adapt_prompt_for_target(
            policy,
            PromptAdaptationInput(
                positive_text=text,
                negative_text=negative,
                positive_embeddings=tuple(getattr(slot, "positive_embeddings", ()) or ()),
                negative_embeddings=tuple(getattr(slot, "negative_embeddings", ()) or ()),
                loras=tuple((str(n), float(w)) for n, w in (getattr(slot, "loras", ()) or ())),
            ),
            lora_resolver=lora_resolver,
        )
        adapted.update(
            operation.code
            for operation in plan.operations
            if operation.effect in {EFFECT_REWRITTEN, EFFECT_DROPPED}
        )
        if plan.adaptable and not plan.complete:
            incomplete = True
        if isinstance(profile, KleinComfyProfile) and profile.supports_negative_prompt:
            own = ", ".join(part for part in (preset_negative, plan.negative_text.strip()) if part)
            message = _klein_comfy_negative_refusal(
                profile,
                plan.positive_text,
                ", ".join(part for part in (new_global_terms(global_words, own), own) if part),
                matrix_values,
            )
            if message:
                refusals.append(f"row {int(getattr(slot, 'index', 0)) + 1}: {message}")
        if plan.adaptable and profile is not None:
            for variant in _variants(plan.positive_text, matrix_values):
                message = profile_prompt_refusal(profile, variant, lora_resolver)
                if message:
                    refusals.append(f"row {int(getattr(slot, 'index', 0)) + 1}: {message}")
                    break
    openpose_unverified = False
    openpose_target = assess_openpose_target(policy, backend_id)
    # N1b: an unclassified checkpoint is a warning (the compiler freezes it for Preview); only a positively
    # identified other family, an exact profile or a non-Forge backend is refused.
    from src.pipeline.openpose_compile import controlnet_sdxl_target

    sdxl = controlnet_sdxl_target(policy, model_name, str(backend_id or ""))  # legacy OpenPose
    units_warned = False
    for slot in getattr(pack, "slots", []) or []:
        from src.conditioning.controlnet import enabled as units_enabled
        from src.conditioning.controlnet import parse_units

        declared = getattr(slot, "controlnet_units", None)
        zimage_pose = _zimage_pose_refusals(slot, policy, backend_id)
        refusals.extend(zimage_pose or ())
        if zimage_pose is None and units_enabled(declared):
            try:  # owner decision Q2: observed runs count per ControlNet modality
                modalities = tuple(
                    unit.modality for unit in parse_units(declared) if unit.settings.enabled
                )
            except ValueError:
                modalities = ()
            unit_sdxl = controlnet_sdxl_target(
                policy, model_name, str(backend_id or ""), modalities
            )
            units_target = (
                assess_openpose_target(unit_sdxl.policy, backend_id) if unit_sdxl.allowed else None
            )
            if units_target is None or not units_target.executable:
                reason = unit_sdxl.block or (
                    units_target.message if units_target is not None else ""
                )
                refusals.append(f"row {int(getattr(slot, 'index', 0)) + 1}: {reason}")
            elif unit_sdxl.warning is not None:
                units_warned = True
        raw = getattr(slot, "openpose", None)
        if raw is None or declaration_problems(raw) or not declaration_enabled(raw):
            continue  # invalid declarations are structural errors; disabled ones are not executed
        rescued = (
            openpose_target.reason in ("conflicting_evidence", "family") and sdxl.allowed
        )  # N1b warning
        if openpose_target.blocked and not rescued:
            refusals.append(f"row {int(getattr(slot, 'index', 0)) + 1}: {openpose_target.message}")
        elif openpose_target.status == OPENPOSE_TARGET_UNVERIFIED or rescued:
            openpose_unverified = True
    return PackReadiness(
        evaluated="unsaved editor state" if dirty else "saved pack file",
        structure=validate_pack_structure(pack),
        target_label=target_label(policy, model_name),
        refusals=tuple(dict.fromkeys(refusals)),
        notes=(
            *size_notes,
            *sorted(adapted),
            *(("lora_evidence_incomplete_kept_unchanged",) if incomplete else ()),
            *(("openpose_target_unverified_checked_at_preview",) if openpose_unverified else ()),
            *(("controlnet_target_unverified_warning_at_preview",) if units_warned else ()),
        ),
        target_checked=policy.qualified or not target_is_unverified(policy),
        limits=(
            "Execution readiness is confirmed by Preview: the compiler also applies the Pipeline-tab stages, "
            "'Override pack configs' and the saved settings. Nothing here was changed or saved."
        ),
        size_offer=size_offer,
    )


__all__ = [
    "PackReadiness",
    "PackStructure",
    "SizeOffer",
    "assess_pack_readiness",
    "validate_pack_structure",
]
