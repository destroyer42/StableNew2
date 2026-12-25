"""A job whose saved model reference or step count takes no negative prompt leaves it out (KLEIN-NAG-DEFAULT)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from src.image_backends.comfy_klein_profile import frozen_klein_comfy_profile
from src.image_backends.comfy_qwen_image_profile import (
    QwenImageProfileError,
    frozen_qwen_image_profile,
    qwen_image_profile_for_reference,
)
from src.image_backends.model_policy import FeaturePolicy, ModelPolicy, Support


def _without(policy: ModelPolicy, reason: str = "") -> ModelPolicy:
    return replace(
        policy,
        features={
            **policy.features,
            "negative_prompt": FeaturePolicy(Support.UNSUPPORTED, reason=reason),
        },
        negative_prompt_note="",
        global_negative_applies=False,
    )


def _qwen_at_its_steps(policy: ModelPolicy, config: Mapping[str, Any]) -> ModelPolicy:
    """Qwen-Image 20B at 8 steps runs at CFG 1: the negative is left out, and the reason says so."""

    try:
        profile = frozen_qwen_image_profile(
            config.get("backend_options")
        ) or qwen_image_profile_for_reference(policy.profile_ref)
    except QwenImageProfileError:
        return policy  # the compile policy refuses it with its own words
    if profile is None or profile.fast is None or profile.profile_id != policy.policy_id:
        return policy
    if profile.takes_negative(profile.resolved_steps(config)):
        return policy
    return _without(policy, profile.fast.negative_note)


def without_unfrozen_negative(policy: ModelPolicy, source_config: Any) -> ModelPolicy:
    """``policy`` for this job: a saved Comfy Klein reference without NAG, or a Qwen-Image 20B job at its fast step
    count, takes no negative prompt."""

    if not policy.feature("negative_prompt").supported:
        return policy
    config = source_config if isinstance(source_config, Mapping) else {}
    if policy.family == "qwen_image":
        return _qwen_at_its_steps(policy, config)
    if policy.family != "flux2_klein":
        return policy
    frozen = frozen_klein_comfy_profile(config.get("backend_options"))
    if frozen is None or frozen.supports_negative_prompt:
        return policy
    return _without(policy)


def policy_at_saved_steps(policy: ModelPolicy, preset: Any) -> ModelPolicy:
    """``policy`` for a pack that saved its own step count; without one nothing is claimed about the steps."""

    if policy.family != "qwen_image" or not isinstance(preset, Mapping):
        return policy
    nested = preset.get("txt2img")
    section = nested if isinstance(nested, Mapping) else preset
    if section.get("steps") is None:
        return policy
    return without_unfrozen_negative(policy, {"txt2img": {"steps": section["steps"]}})
