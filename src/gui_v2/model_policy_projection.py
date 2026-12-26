"""Toolkit-neutral projection of a model policy onto the Base Generation controls (PR-IMG-130A).

Pure (no Tk, no I/O). Given the selected checkpoint and the configured image backend it says, per value control,
whether the control is configurable, supported-but-fixed (shown disabled at its authoritative value) or unsupported,
which resolution presets are qualified, and the operator-facing note or blocking message. Every fact comes from
``ModelPolicy`` (which projects the immutable qualified profile where one exists); nothing here is a second authority,
and the compiler/backend independently enforce the same profile. It never switches the backend and never rewrites a
selection.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from math import gcd
from typing import Any

from src.image_backends.forge_klein_lora import LoraResolver
from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID
from src.image_backends.model_policy import (
    VALUE_CONTROLS,
    ControlMode,
    FamilyLookup,
    ModelPolicy,
    resolve_model_policy,
)
from src.image_backends.model_policy_lora import assess_lora_selection
from src.image_backends.openpose_capability import (
    OpenPoseTarget,
    assess_openpose_target,
    assess_zimage_pose_target,
)

_BACKEND_LABELS = {"forge_webui": "Forge WebUI", "a1111_webui": "A1111 WebUI"}


@dataclass(frozen=True, slots=True)
class ControlState:
    mode: ControlMode = ControlMode.CONFIGURABLE
    #: The authoritative value when ``FIXED``.
    value: Any = None


@dataclass(frozen=True, slots=True)
class ModelControlProjection:
    policy: ModelPolicy
    controls: Mapping[str, ControlState]
    #: The selected checkpoint this projection was made for (read-only context for other panels, such as the Prompt tab).
    model_name: str = ""
    #: Resolution presets as (label, width, height); empty when the model lists no sizes.
    presets: tuple[tuple[str, int, int], ...] = ()
    #: Set when another size may be typed beside the presets; the rule it must satisfy (``size_range.SizeRange``).
    size_rule: Any = None
    note: str = ""
    #: Non-empty when the selection cannot run with the configured backend (shown, never auto-fixed).
    blocking: str = ""
    #: Per selected LoRA: the same compatibility decision admission makes (empty = nothing selected / not applicable).
    lora_annotations: dict[str, str] = field(default_factory=dict)
    #: Non-empty when the current LoRA selection would be rejected before generation (shown, never auto-removed).
    lora_blocking: str = ""
    #: Whether this checkpoint + configured backend may run OpenPose ControlNet conditioning (PR-IMG-CNET-210).
    openpose: OpenPoseTarget | None = None

    def state(self, name: str) -> ControlState:
        return self.controls.get(name, ControlState())

    @property
    def constrained(self) -> bool:
        """Whether the panel must fix or restrict anything (an ordinary model projects as unconstrained)."""

        return self.policy.constrained


def _preset_label(width: int, height: int) -> str:
    divisor = gcd(width, height) or 1
    return f"{width}x{height} ({width // divisor}:{height // divisor})"


def _project_loras(
    policy: ModelPolicy, selected: Sequence[tuple[str, float]], resolver: LoraResolver | None
) -> tuple[dict[str, str], str]:
    """The Base Generation LoRA annotations and blocking sentence (the decision is ``assess_lora_selection``)."""

    assessment = assess_lora_selection(policy, selected, resolver)
    return dict(assessment.annotations), assessment.blocking


def project_model_controls(
    policy: ModelPolicy,
    backend_id: str | None,
    *,
    selected_loras: Sequence[tuple[str, float]] = (),
    lora_resolver: LoraResolver | None = None,
    model_name: str = "",
) -> ModelControlProjection:
    controls = {
        name: ControlState(policy.control(name).mode, policy.control(name).value)
        for name in VALUE_CONTROLS
    }
    geometry = policy.control("geometry")
    presets = tuple((_preset_label(w, h), w, h) for w, h in geometry.allowed or geometry.offered)
    blocking = ""
    required = policy.required_backend
    # Only a WebUI-family identity is an operator setting; a model-routed backend (Diffusers) is stamped with the work.
    if required in _BACKEND_LABELS and str(backend_id or "") != required:
        label = _BACKEND_LABELS.get(required, required)
        blocking = (
            f"{policy.display_name} runs only on the {label} backend, but the configured backend "
            f"is '{backend_id}'. StableNew will not switch backends for you: select the {label} "
            "runtime in settings before submitting."
        )
    note = policy.note
    if str(backend_id or "") == COMFY_IMAGE_BACKEND_ID and required != COMFY_IMAGE_BACKEND_ID:
        # PR-IMG-COMFY-381: the operator made ComfyUI the default for new still images. Show the effective backend
        # (read-only) and say plainly when this model cannot run there; the backend refuses it too, never a fallback.
        note = f"Image backend: ComfyUI (Settings). {note}".strip()
        if (
            not blocking
            and policy.allowed_backends
            and COMFY_IMAGE_BACKEND_ID not in policy.allowed_backends
        ):
            blocking = (
                f"{policy.display_name} cannot run on the ComfyUI image backend (it runs SDXL checkpoints and "
                "Qwen-Image). Switch the Image backend to Forge in Settings; StableNew will not switch for you."
            )
    if policy.refusal:
        # N1 ("warn, don't block"): a model with no qualified profile (for example an untested FLUX.2 Klein 9B file) is a
        # warning, not a refusal; Queue still runs it, and the dispatch gate settles its Forge modules.
        warning = f"Not qualified: {policy.refusal} Queue still runs it, with a warning."
        note = f"{note}\n{warning}" if note else warning
    annotations, lora_blocking = _project_loras(policy, selected_loras, lora_resolver)
    return ModelControlProjection(
        policy=policy,
        controls=controls,
        model_name=str(model_name or ""),
        presets=presets,
        size_rule=geometry.size_rule,
        note=note,
        blocking=blocking,
        lora_annotations=annotations,
        lora_blocking=lora_blocking,
        openpose=assess_zimage_pose_target(policy, backend_id)
        or assess_openpose_target(policy, backend_id),
    )


def project_model_selection(
    model_name: str | None,
    backend_id: str | None,
    *,
    selected_loras: Sequence[tuple[str, float]] = (),
    lora_resolver: LoraResolver | None = None,
    family_lookup: FamilyLookup | None = None,
) -> ModelControlProjection:
    """Resolve the selected model's policy and project it (the one call the panel makes)."""

    return project_model_controls(
        resolve_model_policy(model_name, family_lookup=family_lookup),
        backend_id,
        selected_loras=selected_loras,
        lora_resolver=lora_resolver,
        model_name=str(model_name or ""),
    )


__all__ = [
    "ControlState",
    "ModelControlProjection",
    "project_model_controls",
    "project_model_selection",
]
