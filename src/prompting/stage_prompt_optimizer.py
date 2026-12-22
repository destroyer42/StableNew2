"""The one prompt optimizer step of a picture stage: the WebUI executor and the ComfyUI SDXL leg both call it."""

from __future__ import annotations

import logging
from typing import Any

from src.prompting.contracts import PromptOptimizerAnalysisBundle
from src.prompting.prompt_optimizer_config import PromptOptimizerConfig
from src.prompting.prompt_optimizer_errors import PromptConfigError
from src.prompting.prompt_optimizer_orchestrator import PromptOptimizerOrchestrator
from src.prompting.prompt_optimizer_service import PromptOptimizerService
from src.prompting.prompt_splitter import split_prompt_chunks
from src.prompting.prompt_types import PromptOptimizationPairResult

logger = logging.getLogger(__name__)


def run_prompt_optimizer(
    *,
    positive_prompt: str,
    negative_prompt: str,
    config: dict[str, Any] | None,
    stage_name: str,
    log: logging.Logger = logger,
) -> tuple[PromptOptimizationPairResult, PromptOptimizerConfig, PromptOptimizerAnalysisBundle]:
    """Optimize both prompts by ``config["prompt_optimizer"]`` (on by default; an invalid block turns it off).

    ``log`` is the caller's logger, so each engine's lines keep their own source name.
    """

    config_payload = dict((config or {}).get("prompt_optimizer") or {})
    try:
        optimizer_config = PromptOptimizerConfig.from_dict(config_payload)
    except (PromptConfigError, TypeError, ValueError) as exc:
        log.warning("Prompt optimizer disabled due to invalid config for %s: %s", stage_name, exc)
        optimizer_config = PromptOptimizerConfig(enabled=False)
    service = PromptOptimizerService(optimizer_config)
    orchestrator = PromptOptimizerOrchestrator(service=service)
    enabled = service.should_optimize_for_pipeline(stage_name)
    positive_prompt = str(positive_prompt or "")
    negative_prompt = str(negative_prompt or "")
    positive_chunks = len(split_prompt_chunks(positive_prompt))
    negative_chunks = len(split_prompt_chunks(negative_prompt))
    if enabled:
        log.info(
            "PROMPT OPTIMIZER ENABLED | pipeline=%s | positive_chunks=%d | negative_chunks=%d",
            stage_name,
            positive_chunks,
            negative_chunks,
        )
    else:
        log.info(
            "PROMPT OPTIMIZER DISABLED | pipeline=%s | positive_chunks=%d | negative_chunks=%d",
            stage_name,
            positive_chunks,
            negative_chunks,
        )
    orchestrated = orchestrator.orchestrate(
        positive_prompt=positive_prompt,
        negative_prompt=negative_prompt,
        stage_name=stage_name,
        config=config,
    )
    result = orchestrated.optimization
    log.info(
        "PROMPT OPTIMIZER RESULT | pipeline=%s | positive_changed=%s | negative_changed=%s | positive_len=%d->%d | negative_len=%d->%d",
        stage_name,
        result.positive.changed,
        result.negative.changed,
        len(result.positive.original_prompt),
        len(result.positive.optimized_prompt),
        len(result.negative.original_prompt),
        len(result.negative.optimized_prompt),
    )
    if optimizer_config.warn_on_large_chunk_count and (
        positive_chunks >= optimizer_config.large_chunk_warning_threshold
        or negative_chunks >= optimizer_config.large_chunk_warning_threshold
    ):
        log.warning(
            "PROMPT OPTIMIZER CHUNK WARNING | pipeline=%s | positive_chunks=%d | negative_chunks=%d | threshold=%d",
            stage_name,
            positive_chunks,
            negative_chunks,
            optimizer_config.large_chunk_warning_threshold,
        )
    if optimizer_config.log_before_after:
        log.debug("ORIGINAL POSITIVE: %s", result.positive.original_prompt)
        log.debug("OPTIMIZED POSITIVE: %s", result.positive.optimized_prompt)
        log.debug("ORIGINAL NEGATIVE: %s", result.negative.original_prompt)
        log.debug("OPTIMIZED NEGATIVE: %s", result.negative.optimized_prompt)
    if optimizer_config.log_bucket_assignments:
        log.debug(
            "PROMPT OPTIMIZER BUCKETS | pipeline=%s | positive=%s",
            stage_name,
            result.positive.buckets,
        )
        log.debug(
            "PROMPT OPTIMIZER BUCKETS | pipeline=%s | negative=%s",
            stage_name,
            result.negative.buckets,
        )
        if result.positive.dropped_duplicates or result.negative.dropped_duplicates:
            log.debug(
                "PROMPT OPTIMIZER DROPPED | pipeline=%s | positive=%s | negative=%s",
                stage_name,
                result.positive.dropped_duplicates,
                result.negative.dropped_duplicates,
            )
    return result, optimizer_config, orchestrated.analysis


__all__ = ["run_prompt_optimizer"]
