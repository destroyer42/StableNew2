"""A saved model reference that cannot take a negative prompt keeps leaving it out (KLEIN-NAG-DEFAULT)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from src.image_backends.comfy_klein_profile import frozen_klein_comfy_profile
from src.image_backends.model_policy import FeaturePolicy, ModelPolicy, Support


def without_unfrozen_negative(policy: ModelPolicy, source_config: Any) -> ModelPolicy:
    """A saved Comfy Klein reference without NAG keeps leaving the negative out, as before version 2 was the default."""

    if policy.family != "flux2_klein" or not policy.feature("negative_prompt").supported:
        return policy
    options = source_config.get("backend_options") if isinstance(source_config, dict) else None
    frozen = frozen_klein_comfy_profile(options)
    if frozen is None or frozen.supports_negative_prompt:
        return policy
    return replace(
        policy,
        features={**policy.features, "negative_prompt": FeaturePolicy(Support.UNSUPPORTED)},
        negative_prompt_note="",
        global_negative_applies=False,
    )
