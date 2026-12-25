"""KLEIN-COMFY-NEG-LORA: the Klein (ComfyUI) version of a new picture that has both a LoRA and negative words.

Selecting the model freezes version 5, which takes negative words and refuses a LoRA. A new text-to-image job that has both,
and whose engine the user picked, freezes version 8 instead. Every other job keeps the version it had: one with only one of
the two, one that Automatic placed, one with another version already frozen, and every stored record.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from src.image_backends.comfy_klein_lora import selection_from_config
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_LORA_NEGATIVE_PROFILE,
    LATEST_KLEIN_COMFY_PROFILE,
    is_klein_comfy_model_name,
)
from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID, resolve_image_backend_id
from src.pipeline.njr_core_v26 import thaw_json

if TYPE_CHECKING:
    from src.pipeline.job_models_v2 import NormalizedJobRecord


def has_lora_and_negative(record: NormalizedJobRecord) -> bool:
    """A plain text-to-image job with a LoRA (a prompt tag or a declared one) and negative words.

    A pack's explicit LoRA choice is judged for the version it was made with, so such a job is left alone.
    """

    if [stage.stage_type for stage in record.stages if stage.enabled] != ["txt2img"]:
        return False
    workload, provenance = record.workload, record.provenance
    lora = "<lora:" in workload.positive_prompt.lower() or bool(provenance.lora_tags)
    if not lora or not workload.negative_prompt.strip():
        return False
    chosen = thaw_json(provenance.metadata).get("klein_lora_selection")
    return chosen is None and selection_from_config(thaw_json(workload.config)) is None


def version_for_lora_and_negative(profile: Any, record: NormalizedJobRecord) -> Any:
    """``profile``, or the version that takes both when ``profile`` is what selecting Klein freezes and the job has both."""

    if profile == LATEST_KLEIN_COMFY_PROFILE and has_lora_and_negative(record):
        return KLEIN_COMFY_LORA_NEGATIVE_PROFILE
    return profile


def with_lora_and_negative(record: NormalizedJobRecord) -> NormalizedJobRecord:
    """A new record with that version frozen when it applies; any other record is returned as it is."""

    from src.pipeline.image_engine_choice import recorded_engine_choice

    if not is_klein_comfy_model_name(record.base_model):
        return record
    options = thaw_json(record.workload.backend_options)
    image = options.get("image")
    if (
        not isinstance(image, Mapping)
        or image.get("model_profile") != LATEST_KLEIN_COMFY_PROFILE.reference()
        or resolve_image_backend_id(options) != COMFY_IMAGE_BACKEND_ID
        or (recorded_engine_choice(record) or {}).get("mode") == "automatic"
        or not has_lora_and_negative(record)
    ):
        return record
    options["image"] = {**image, "model_profile": KLEIN_COMFY_LORA_NEGATIVE_PROFILE.reference()}
    return replace(record, workload=replace(record.workload, backend_options=options))


__all__ = ["has_lora_and_negative", "version_for_lora_and_negative", "with_lora_and_negative"]
