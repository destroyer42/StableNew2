"""What the Preview's details say about a job's stages and its acting stage-card settings."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.pipeline.card_settings import (
    card_setting_lines,
    hires_request_settings,
    upscale_request_settings,
)


def _enabled_stages(job: Any) -> list[Any]:
    return [s for s in getattr(job, "stage_chain", None) or () if getattr(s, "enabled", True)]


def job_stage_names(job: Any) -> list[str]:
    """The stages the job runs, in order."""

    names = [
        stage.get("name", "?") if isinstance(stage, dict) else stage.stage_type
        for stage in _enabled_stages(job)
    ]
    return names or ["txt2img"]


def job_setting_lines(job: Any) -> list[str]:
    """The settings frozen in ``job`` that act."""

    extras = (s.extra for s in _enabled_stages(job) if getattr(s, "stage_type", "") == "upscale")
    return card_setting_lines(getattr(job, "config", None), next(extras, None))


def pack_setting_lines(
    config: Mapping[str, Any], txt2img: Mapping[str, Any], stage_flags: Mapping[str, Any]
) -> list[str]:
    """The settings of a pack in the draft that will act once it is compiled."""

    upscale = (config.get("upscale") or {}) if stage_flags.get("upscale") else {}
    return card_setting_lines(
        hires_request_settings(txt2img), {**upscale, **upscale_request_settings(upscale)}
    )
