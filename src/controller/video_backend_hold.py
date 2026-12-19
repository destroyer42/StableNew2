# Subsystem: Controller
# Role: Keep a ComfyUI that cannot start from failing every queued video job one after another (GPU-LOSS-HOLD).

"""What happens to a ComfyUI video job whose backend never started.

With the GPU quarantine in force (the GPU coordinator runs first), the job goes back to QUEUED and is held by it.
Without that proof (the host probe was unavailable, or called the GPU healthy), one failed start is the job's own
failure; a failed start straight after another ComfyUI backend failure holds the queue and returns the job. That hold
reuses the queue's admission hold. No check proves ComfyUI will start and the WebUI admission re-check says nothing
about it, so only the operator releases it: "Try again" on the PC and the phone (``try_again``), or a restart. A
release is a trial, not a promise: the next ComfyUI start that fails puts the hold straight back, with the job
returned to the queue. A GPU quarantine is a different hold and still wins: ``try_again`` never touches it.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from src.api.webui_failure_evidence import DispatchCertainty, FailureAssessment, FailureCategory
from src.queue.dispatch_evidence import withhold_requeue_after_progress
from src.queue.job_queue import JobQueue
from src.queue.video_backend_failure import (
    VideoBackendFault,
    runs_comfy_video,
    video_backend_fault,
)
from src.utils import LogContext, log_with_ctx

logger = logging.getLogger(__name__)

#: Who placed the hold; only this name may release it (``JobQueue.release_admission_dispatch``).
HOLD_OWNER = "video_backend"
#: The operator's words for it, on the PC and the phone. "Looks fine" is the absence of a GPU quarantine, nothing more.
HOLD_REASON = "ComfyUI didn't start; GPU looks fine"
HOLD_REMEDY = "Try again, or check the ComfyUI log"

TRIED = "tried"  # the hold is released: the next waiting job starts ComfyUI again
NOT_HELD = "not_held"
# A real GPU fault holds the queue: confirm recovery in Readiness first.
GPU_QUARANTINED = "gpu_quarantined"


def _completed_segments(result: Mapping[str, Any] | None) -> int:
    metadata = (result or {}).get("metadata")
    sequence = metadata.get("sequence_artifact") if isinstance(metadata, Mapping) else None
    return int(sequence.get("completed_segments") or 0) if isinstance(sequence, Mapping) else 0


class VideoBackendHold:
    """Tracks whether the last ComfyUI video job found its backend gone. Called by the one queue worker."""

    def __init__(self, job_queue: JobQueue) -> None:
        self._queue = job_queue
        self._backend_failed = False

    def try_again(self) -> str:
        """Release the hold so the next waiting job starts ComfyUI again (``TRIED``), or say why not.

        ``assess`` keeps its memory of the last failed start, so a start that fails again places the hold once more.
        """

        if self._queue.is_gpu_quarantined() is True:
            return GPU_QUARANTINED
        if not self._queue.release_admission_dispatch(HOLD_OWNER):
            return NOT_HELD
        log_with_ctx(
            logger,
            logging.INFO,
            "VIDEO_BACKEND_HOLD | hold_released: the operator tried again",
            ctx=LogContext(subsystem="video_backend"),
            extra_fields={"event": "hold_released"},
        )
        return TRIED

    def observe_success(self, job: Any) -> None:
        if runs_comfy_video(job):
            self._backend_failed = False

    def assess(
        self, job: Any, *, result: dict[str, Any] | None = None, exc: BaseException | None = None
    ) -> FailureAssessment | None:
        """The assessment under which a failed job goes back to QUEUED, or ``None`` to publish its failure."""

        if not runs_comfy_video(job):
            return None
        fault = video_backend_fault(job, result=result, exc=exc)
        failed_before, self._backend_failed = self._backend_failed, fault is not None
        if fault is not VideoBackendFault.START_FAILED:
            return None
        if self._queue.is_gpu_quarantined() is not True:
            if not failed_before:
                return None
            if self._queue.hold_admission_dispatch(
                reason=HOLD_REASON, until_restart=True, owner=HOLD_OWNER
            ):
                log_with_ctx(
                    logger,
                    logging.WARNING,
                    f"VIDEO_BACKEND_HOLD | hold_placed: {HOLD_REASON}",
                    ctx=LogContext(job_id=job.job_id, subsystem="video_backend"),
                    extra_fields={"event": "hold_placed"},
                )
        if _completed_segments(result):
            return (
                None  # re-running would repeat finished segments; the sequence is resumed instead
            )
        assessment = withhold_requeue_after_progress(
            FailureAssessment(
                FailureCategory.READINESS_FAILURE,
                DispatchCertainty.NOT_DISPATCHED,
                safe_to_requeue=True,
            ),
            job,
            result,
        )
        return assessment if assessment.safe_to_requeue else None


def video_backend_hold_info(queue: Any) -> dict[str, Any] | None:
    """The queue's admission hold when this module placed it (and a GPU quarantine does not outrank it), else ``None``."""

    info = queue.admission_hold_info()
    held = isinstance(info, Mapping) and info.get("owner") == HOLD_OWNER
    return dict(info) if held and queue.is_gpu_quarantined() is not True else None


__all__ = [
    "GPU_QUARANTINED",
    "HOLD_OWNER",
    "HOLD_REASON",
    "HOLD_REMEDY",
    "NOT_HELD",
    "TRIED",
    "VideoBackendHold",
    "video_backend_hold_info",
]
