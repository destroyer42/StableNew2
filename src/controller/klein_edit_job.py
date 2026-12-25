"""One Klein edit of one picture as a Review job, the way Review's own check box makes it (PHONE-KLEIN-EDIT)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from src.controller.review_batch_service import ReviewBatchPreview, prepare_review_batch
from src.review.klein_edit_engine import edit_request
from src.review.workflow_adapter import ReviewWorkflowAdapter


def prepare_klein_edit(
    controller: Any,
    picture: Path,
    instruction: str,
    *,
    metadata: Mapping[str, Any] | None = None,
    engine: str = "",
    second: Path | None = None,
) -> ReviewBatchPreview:
    """The job that changes ``picture`` as ``instruction`` says. Nothing is queued.

    The caller admits ``jobs`` the way Review does. A picture or an engine the edit cannot use is in ``blocked`` with a
    plain reason, and ``jobs`` is then empty. ``engine`` and ``second`` are ``edit_request``'s; without them it is the
    edit on Forge.
    """

    return prepare_review_batch(
        controller,
        image_paths=[str(picture)],
        stages=["img2img"],
        fallback_config={},  # the edit freezes its whole configuration itself
        prompt_delta=instruction,
        prompt_mode="replace",
        source_metadata_by_image=ReviewWorkflowAdapter.with_klein_edit_request(
            None, [picture], edit_request(engine, second)
        ),
        extra_metadata=dict(metadata or {}),
    )
