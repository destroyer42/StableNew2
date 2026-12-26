"""KLEIN-COMFY-NEG-LORA: a new Klein (ComfyUI) picture whose saved setting still names version 5.

Selecting the model freezes version 8, which takes a LoRA and negative words. A setting saved before that names version 5,
which refuses a LoRA. A new text-to-image job from it that has both, and whose engine the user picked, freezes version 8
instead. Every other job keeps the version it had: one with only one of the two, one that Automatic placed, one with another
version already frozen, and every stored record.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from src.image_backends.comfy_klein_lora import selection_from_config
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_LORA_NEGATIVE_PROFILE,
    KLEIN_COMFY_PROFILE_V5,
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


def lora_and_negative_parts(record: NormalizedJobRecord) -> dict[str, Any]:
    """The record parts that freeze that version when it applies; empty for any other record."""

    from src.pipeline.image_engine_choice import recorded_engine_choice

    if not is_klein_comfy_model_name(record.base_model):
        return {}
    options = thaw_json(record.workload.backend_options)
    image = options.get("image")
    if (
        not isinstance(image, Mapping)
        or image.get("model_profile") != KLEIN_COMFY_PROFILE_V5.reference()
        or resolve_image_backend_id(options) != COMFY_IMAGE_BACKEND_ID
        or (recorded_engine_choice(record) or {}).get("mode") == "automatic"
        or not has_lora_and_negative(record)
    ):
        return {}
    options["image"] = {**image, "model_profile": KLEIN_COMFY_LORA_NEGATIVE_PROFILE.reference()}
    return {"workload": replace(record.workload, backend_options=options)}


__all__ = ["has_lora_and_negative", "lora_and_negative_parts"]
