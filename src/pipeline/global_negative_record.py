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
from src.pipeline.resolution_layer import PackPromptIntent, render_pack_intent
from src.utils.negative_helpers_v2 import new_global_terms

#: Provenance key, ``{"terms": words}``; present only on a job the words were added to.
GLOBAL_NEGATIVE_KEY = "global_negative"


def added_global_negative(
    profile_ref: Any, intent: PackPromptIntent, *, positive: str, negative: str, row: str
) -> str:
    """The global words in this Klein (ComfyUI) job's negative (``""``: none, or another model).

    Raises ``KleinComfyProfileError`` naming ``row`` when the final text cannot be applied; nothing is trimmed.
    """

    profile = klein_comfy_profile_for_reference(profile_ref)
    if profile is None or not profile.supports_negative_prompt:
        return ""
    try:
        check_klein_comfy_negative(profile, negative, positive)
    except KleinComfyProfileError as error:
        raise KleinComfyProfileError(f"{row}: {error}") from error
    if not intent.global_negative_applied:
        return ""
    own = render_pack_intent(replace(intent, apply_global_negative=False)).negative
    return new_global_terms(intent.global_negative, own)


__all__ = ["GLOBAL_NEGATIVE_KEY", "added_global_negative"]
