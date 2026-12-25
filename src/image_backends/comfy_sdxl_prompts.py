"""The prompt text an SDXL picture stage on ComfyUI runs with: global terms, then the prompt optimizer, as on Forge.

txt2img takes both global terms, as its two switches say. img2img takes the negative ones only, and always: Forge's
request never sees the ``apply_global_negative_img2img`` switch. The face pass is not here: it calls Forge's own
``resolve_prompts``, which adds no global terms and runs the optimizer.

A job compiled before these steps existed carries no ``PROMPT_STEPS_KEY`` in its provenance metadata and keeps running
with its prompt exactly as written, so a replay repeats the old picture. The compiler stamps every new job.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from src.image_backends.comfy_sdxl_mapping import ComfySdxlMappingError

#: ``provenance.metadata`` key of the version of the prompt steps this job was compiled for (absent: none).
PROMPT_STEPS_KEY = "comfy_sdxl_prompt_steps"
PROMPT_STEPS_VERSION = 1

#: ``(config, key) -> (terms, policy source)``: the executor's own reader, which also serves a job without frozen terms.
GlobalTerms = Callable[[Mapping[str, Any], str], tuple[str, str]]


@dataclass(frozen=True, slots=True)
class SdxlPrompts:
    """The texts to run, and the same records the Forge path saves about them (empty for an older job)."""

    positive: str
    negative: str
    records: Mapping[str, Any] = field(default_factory=dict)


def resolve_sdxl_prompts(
    prompt: str,
    negative_prompt: str,
    *,
    config: Mapping[str, Any],
    metadata: Mapping[str, Any],
    global_terms: GlobalTerms | None = None,
    stage: str = "txt2img",
) -> SdxlPrompts:
    """Apply the steps the job was compiled for. Without ``global_terms`` only terms frozen in ``config`` count."""

    version = metadata.get(PROMPT_STEPS_KEY)
    if version is None:
        return SdxlPrompts(prompt, negative_prompt)
    if version != PROMPT_STEPS_VERSION:
        raise ComfySdxlMappingError(
            f"it was made for prompt steps version {version!r}, which this StableNew does not know"
        )
    from src.pipeline.global_prompt_policy import (
        has_frozen_global_prompt_policy,
        txt2img_global_switches,
    )
    from src.prompting.prompt_optimizer_registry import (
        build_prompt_optimization_record,
        build_prompt_optimizer_analysis_record,
        build_prompt_optimizer_v3_record,
    )
    from src.prompting.stage_prompt_optimizer import run_prompt_optimizer
    from src.utils.negative_helpers_v2 import merge_global_negative, merge_global_positive

    def terms(key: str) -> tuple[str, str]:
        if global_terms is not None:
            return global_terms(config, key)
        frozen = has_frozen_global_prompt_policy(config)
        return (str(config.get(key) or "").strip() if frozen else "", "")

    use_positive, use_negative = txt2img_global_switches(config)
    if (
        stage == "img2img"
    ):  # as the Forge img2img stage: the negative terms only, whatever its switch says
        use_positive, use_negative = False, True
    positive_terms, source = terms("global_positive_prompt")
    negative_terms, _ = terms("global_negative_prompt")
    _, positive, positive_applied, positive_added = merge_global_positive(
        prompt, positive_terms if use_positive else ""
    )
    _, negative, negative_applied, negative_added = merge_global_negative(
        negative_prompt, negative_terms if use_negative else ""
    )
    result, _, analysis = run_prompt_optimizer(
        positive_prompt=positive,
        negative_prompt=negative,
        config=dict(config),
        stage_name=stage,
    )
    return SdxlPrompts(
        result.positive.optimized_prompt,
        result.negative.optimized_prompt,
        {
            "global_positive_applied": positive_applied,
            "global_positive_terms": positive_added,
            "global_positive_enabled": bool(use_positive),
            "frozen_global_positive_terms": positive_terms,
            "global_negative_applied": negative_applied,
            "global_negative_terms": negative_added,
            "global_negative_enabled": bool(use_negative),
            "frozen_global_negative_terms": negative_terms,
            "global_prompt_policy_source": source,
            "prompt_optimization": build_prompt_optimization_record(result),
            "prompt_optimizer_analysis": build_prompt_optimizer_analysis_record(analysis),
            "prompt_optimizer_v3": build_prompt_optimizer_v3_record(result, analysis),
        },
    )


__all__ = ["PROMPT_STEPS_KEY", "PROMPT_STEPS_VERSION", "SdxlPrompts", "resolve_sdxl_prompts"]
