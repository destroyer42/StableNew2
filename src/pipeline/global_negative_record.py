"""KLEIN-GLOBAL-NEGATIVE: the global negative words of a new Klein (ComfyUI) picture job, at compile time.

The shared rendering puts the words in front of the pack's or typed negative (``new_global_terms``: none twice), as for an
SDXL pack job. The job stores that final text, so a queued or replayed record never gains a word later. This module says
which words were added, for the record, and judges the final text against the profile's limit while the row is known.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from src.image_backends.comfy_klein_profile import (
    KleinComfyProfileError,
    check_klein_comfy_negative,
    klein_comfy_profile_for_reference,
)
from src.image_backends.model_policy import ModelPolicy
from src.pipeline.njr_core_v26 import StagePromptInfo
from src.pipeline.resolution_layer import PackPromptIntent, render_pack_intent
from src.utils.negative_helpers_v2 import new_global_terms

#: Provenance key, ``{"terms": words}``; present only on a job the words were added to.
GLOBAL_NEGATIVE_KEY = "global_negative"


def record_global_negative(
    metadata: dict[str, Any],
    policy: ModelPolicy,
    intent: PackPromptIntent,
    resolved: Any,
    entry: Any,
) -> str:
    """The global words in this Klein (ComfyUI) job's negative (``""``: none, or another model), noted in ``metadata``.

    ``resolved`` holds the job's final ``positive`` and ``negative``. Raises ``KleinComfyProfileError`` naming the pack
    row when that text cannot be applied; nothing is trimmed.
    """

    profile = klein_comfy_profile_for_reference(policy.profile_ref)
    if profile is None or not profile.supports_negative_prompt:
        return ""
    try:
        check_klein_comfy_negative(profile, resolved.negative, resolved.positive)
    except KleinComfyProfileError as error:
        row = (entry.pack_row_index or 0) + 1
        name = entry.pack_name or entry.pack_id
        raise KleinComfyProfileError(f"PromptPack '{name}' row {row}: {error}") from error
    if not intent.global_negative_applied:
        return ""
    own = render_pack_intent(replace(intent, apply_global_negative=False)).negative
    words = new_global_terms(intent.global_negative, own)
    if words:
        metadata[GLOBAL_NEGATIVE_KEY] = {"terms": words}
    return words


def with_global_negative(prompt_info: StagePromptInfo, words: str) -> StagePromptInfo:
    """``prompt_info`` naming the added ``words``; unchanged without any."""

    if not words:
        return prompt_info
    return replace(prompt_info, global_negative_applied=True, global_negative_terms=words)


__all__ = ["GLOBAL_NEGATIVE_KEY", "record_global_negative", "with_global_negative"]
