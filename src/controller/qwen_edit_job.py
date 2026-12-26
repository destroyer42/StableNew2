"""One Qwen edit of one picture as a Review job, for any part of StableNew that wants one (QWEN-EDIT-APP)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from src.controller.review_batch_service import ReviewBatchPreview, prepare_review_batch
from src.review.workflow_adapter import ReviewWorkflowAdapter


def prepare_qwen_edit(
    controller: Any,
    picture: Path,
    instruction: str,
    *,
    setting: Path | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> ReviewBatchPreview:
    """The job that changes ``picture`` as ``instruction`` says, in the place ``setting`` shows if given. Nothing is
    queued.

    The caller admits ``jobs`` the way Review does. A picture or an installation the edit cannot use is in ``blocked``
    with a plain reason, and ``jobs`` is then empty.
    """

    return prepare_review_batch(
        controller,
        image_paths=[str(picture)],
        stages=["img2img"],
        fallback_config={},  # the edit freezes its whole configuration itself
        prompt_delta=instruction,
        prompt_mode="replace",
        source_metadata_by_image=ReviewWorkflowAdapter.with_qwen_edit_request(
            None, [picture], setting=setting
        ),
        extra_metadata=dict(metadata or {}),
    )
