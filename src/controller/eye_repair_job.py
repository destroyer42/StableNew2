"""EYE-REPAIR-PASS: "repair the eyes of this picture" as a Review job, for the PC's Review and for the phone."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from src.controller.review_batch_service import (
    AdetailerPasses,
    ReviewBatchPreview,
    prepare_review_batch,
)
from src.pipeline.eye_repair import DEFAULT_STRENGTH, NEGATIVE_KEY, PROMPT_KEY, STRENGTH_KEY


class EyeRepairRefused(ValueError):
    """A picture whose eyes cannot be repaired; the message is the plain reason."""


def prepare_eye_repair(
    controller: Any,
    picture: Path,
    fallback: Mapping[str, Any],
    *,
    strength: float = DEFAULT_STRENGTH,
    prompt: str = "",
    negative: str = "",
    metadata: Mapping[str, Any] | None = None,
) -> ReviewBatchPreview:
    """The job that repairs only the eyes of ``picture``, with its own checkpoint. Nothing is queued.

    The caller admits ``jobs`` the way Review does. ``EyeRepairRefused`` says why a picture cannot be repaired.
    ``fallback`` is ``build_reprocess_config(["adetailer"])``, read on the UI thread.
    Blank words are the standard ones, not the words an earlier repair of this picture used.
    """

    preview = prepare_review_batch(
        controller,
        image_paths=[str(picture)],
        stages=["adetailer"],
        fallback_config=dict(fallback),
        adetailer_passes=AdetailerPasses(eyes=True),
        config_overrides={
            "adetailer": {STRENGTH_KEY: strength, PROMPT_KEY: prompt, NEGATIVE_KEY: negative}
        },
        extra_metadata=dict(metadata or {}),
    )
    for item in preview.blocked:
        raise EyeRepairRefused(str(item.error))
    return preview
