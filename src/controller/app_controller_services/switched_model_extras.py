"""LoRAs and embeddings of a recorded prompt that a re-work cannot use (PHONE-SINGLE-LORA-FILTER, LORA-FITS-LEFT).

The rule is the pack runs' filter (``ExtrasFit``); this only hands it finished prompt words.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

from src.controller.app_controller_services.pack_run_settings import RunContext, rework_extras_fit
from src.pipeline.batch_extras_fit import describe_left_out


def switched_model_texts(
    recorded: str,
    model: str,
    texts: Sequence[str],
    config: Mapping[str, Any] | None = None,
    context: RunContext | None = None,
    stages: Collection[str] = ("img2img",),
) -> tuple[list[str], dict[tuple[str, str], str]]:
    """``texts`` as ``model`` can use them, and what was left out as ``(kind, name) -> reason``."""

    fit = rework_extras_fit(context or RunContext(), recorded, model, stages)
    if fit is None:
        return list(texts), {}
    from src.pipeline.compile_evidence import CompileEvidence

    evidence = CompileEvidence()
    policy = evidence.policy_for_job(model, dict(config or {}))
    kept = [fit.filter_text(text, policy, evidence.lora_evidence) for text in texts]
    return kept, dict(fit.left_out)


def fit_switched_rework(
    recorded: str,
    model: str,
    prompt: str,
    negative: str,
    config: Mapping[str, Any],
    context: RunContext | None = None,
    stages: Collection[str] = ("img2img",),
) -> tuple[str, str, dict[str, Any], dict[tuple[str, str], str]]:
    """A re-work's prompt, negative and every stage prompt in ``config``, filtered together."""

    slots = [
        (block, key)
        for block, values in config.items()
        if isinstance(values, Mapping)
        for key, value in values.items()
        if str(key).endswith("prompt") and isinstance(value, str) and value
    ]
    texts = [prompt, negative, *(config[block][key] for block, key in slots)]
    kept, left_out = switched_model_texts(recorded, model, texts, config, context, stages)
    result = {
        block: dict(value) if isinstance(value, Mapping) else value
        for block, value in config.items()
    }
    for (block, key), text in zip(slots, kept[2:], strict=True):
        result[block][key] = text
    return kept[0], kept[1], result, left_out


def left_out_notice(left_out: Mapping[tuple[str, str], str]) -> str:
    return f"Left out for this model: {describe_left_out(left_out)}."


__all__ = ["fit_switched_rework", "left_out_notice", "switched_model_texts"]
