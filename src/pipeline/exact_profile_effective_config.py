"""Effective-configuration preparation for the generic (non-PromptPack) NJR builder (PR-IMG-MODELS-159).

The PromptPack compiler adapts structured intent and composes global positive terms itself. The generic builder has only a
merged configuration and one prompt string, so this module gives it the same normalization and global-term composition
for an exact Z-Image selection (the terms use the shared prose rules; the manual prompt itself is validated, not adapted): inherited values the profile owns (sampling, CLIP skip, VAE, prompt optimizer, global terms) and the seed variation it cannot apply and a size it does not admit are
replaced through the one profile projection, and enabled stored global positive terms are composed in front of the prompt
with the executor's own merge rule so neither the executor nor the backend applies them again. Unresolved inline syntax and
every genuine envelope conflict are left for the profile validator, which still refuses them.

Qwen-Image, Ideogram 4 and non-SDXL checkpoints on ComfyUI get only the seed-variation swap (their frozen graphs
take one seed); the notice is the same ``profile_value_normalized`` record. Pure over the config copy it is given.
Every other model is returned untouched.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.image_backends.model_policy import (
    normalize_profile_owned_values,
)
from src.pipeline.global_prompt_policy import (
    GLOBAL_NEGATIVE_STAGE_FLAGS,
    GLOBAL_POSITIVE_STAGE_FLAG,
    has_frozen_global_prompt_policy,
)
from src.pipeline.hires_steps_limit import swap_unsupported_values
from src.pipeline.klein_face_pass import with_klein_face_pass
from src.utils.negative_helpers_v2 import merge_global_positive

EFFECTIVE_CONFIGURATION_CONTRACT = "effective_configuration/1"


@dataclass(frozen=True, slots=True)
class EffectiveProfileConfig:
    config: dict[str, Any]
    #: Content-free records of inherited profile-owned values that were replaced.
    normalizations: tuple[dict[str, Any], ...] = ()
    #: ``"composed"``, ``"not_applied"`` (stored terms, disabled) or ``""``.
    global_positive: str = ""
    #: ``"omitted"`` only when stored global negative terms would have applied; disabled terms make no claim.
    global_negative: str = ""
    #: Content-free shared-adaptation operations (weighted/BREAK rewrites of the composed terms), in the same
    #: ``{code, scope, effect, details}`` vocabulary as ``prompt_adaptation`` manifests.
    operations: tuple[dict[str, Any], ...] = ()

    def evidence(self) -> dict[str, Any] | None:
        """Frozen, content-free provenance, or ``None`` when nothing was adapted."""

        if not (
            self.normalizations or self.global_positive or self.global_negative or self.operations
        ):
            return None
        return {
            "contract": EFFECTIVE_CONFIGURATION_CONTRACT,
            "normalized": [dict(change) for change in self.normalizations],
            "global_positive": self.global_positive,
            "global_negative": self.global_negative,
            "operations": [dict(operation) for operation in self.operations],
        }


def _selected_model(config: dict[str, Any]) -> str | None:
    for section in (config.get("txt2img"), config):
        if isinstance(section, dict):
            for key in ("model", "model_name", "base_model", "sd_model_checkpoint"):
                value = str(section.get(key) or "").strip()
                if value:
                    return value
    return None


def _global_negative_applies(config: dict[str, Any]) -> bool:
    """Whether stored global negative terms would reach this job."""

    if not has_frozen_global_prompt_policy(config):
        return False
    applies = bool((config.get("pipeline") or {}).get(GLOBAL_NEGATIVE_STAGE_FLAGS[0], True))
    return applies and bool(str(config.get("global_negative_prompt") or "").strip())


def _unused_negative(config: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    """The notice that a Qwen-Image 20B job's step count leaves its negative words out (never their content)."""

    from src.image_backends.comfy_qwen_image_profile import unused_negative_note
    from src.prompting.prompt_adaptation import (
        EFFECT_DROPPED,
        OP_NEGATIVE_DROPPED,
        SCOPE_NEGATIVE,
        AdaptationOperation,
    )

    note = unused_negative_note(config)
    if not note:
        return ()
    sections = [item for item in (config, config.get("txt2img")) if isinstance(item, dict)]
    own = any(str(section.get("negative_prompt") or "").strip() for section in sections)
    if not own and not _global_negative_applies(config):
        return ()
    operation = AdaptationOperation(
        OP_NEGATIVE_DROPPED, SCOPE_NEGATIVE, EFFECT_DROPPED, {"reason": note}
    )
    return (operation.to_dict(),)


def prepare_effective_config(config: dict[str, Any]) -> EffectiveProfileConfig:
    """Prepare one merged generic configuration for its exact profile (in place on the supplied copy)."""

    from src.image_backends.comfy_zimage_profile import zimage_comfy_selected
    from src.image_backends.forge_zimage_profile import zimage_selected

    on_comfy = zimage_comfy_selected(config)
    if not (zimage_selected(config) or on_comfy):
        # Qwen-Image, Ideogram 4 and non-SDXL ComfyUI checkpoints cannot apply a variation seed: it is switched off with a notice
        # (LIM-IMAGE item 2), the same swap Z-Image makes below. Everything else is returned untouched.
        swapped: list[dict[str, Any]] = []
        swap_unsupported_values(config, swapped)
        with_klein_face_pass(config)
        return EffectiveProfileConfig(config, tuple(swapped), operations=_unused_negative(config))
    status = ""
    if has_frozen_global_prompt_policy(config):
        terms = str(config.get("global_positive_prompt") or "").strip()
        enabled = bool((config.get("pipeline") or {}).get(GLOBAL_POSITIVE_STAGE_FLAG, False))
        if terms and enabled:
            status = "composed"
        elif terms:
            status = "not_applied"
    else:
        terms, enabled = "", False
    negative_status = "omitted" if _global_negative_applies(config) else ""
    changes: list[dict[str, Any]] = []
    operations: tuple[dict[str, Any], ...] = ()
    sections = [item for item in (config, config.get("txt2img")) if isinstance(item, dict)]
    prompts = [(section, section.get("prompt")) for section in sections if "prompt" in section]
    normalize_profile_owned_values(config, changes)
    if on_comfy:
        drop_unsupported_seed_variation(config, changes)
    # The projection blanks prompt channels; here the prompt is the real executable text.
    for section, prompt in prompts:
        section["prompt"] = prompt
    if status == "composed":
        from src.image_backends.model_policy import resolve_model_policy
        from src.prompting.prompt_adaptation import PromptAdaptationInput, adapt_prompt_for_target

        # The terms follow the same shared prose rules (weighted syntax, BREAK) as in the PromptPack compiler.
        policy = resolve_model_policy(_selected_model(config))
        plan = adapt_prompt_for_target(policy, PromptAdaptationInput(positive_text=terms))
        terms = plan.positive_text.strip()
        operations = tuple(operation.to_dict() for operation in plan.operations)
        for section, _prompt in prompts:
            if str(section.get("prompt") or "").strip():
                section["prompt"] = merge_global_positive(section["prompt"], terms)[1]
    return EffectiveProfileConfig(config, tuple(changes), status, negative_status, operations)


__all__ = ["EFFECTIVE_CONFIGURATION_CONTRACT", "EffectiveProfileConfig", "prepare_effective_config"]
