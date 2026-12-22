# Subsystem: Queue
# Role: Which failed ComfyUI video jobs say the backend failed under them, read from the typed failure (GPU-LOSS-HOLD).

"""A ComfyUI video job whose backend would not start, or stopped answering, is not an ordinary job failure.

The pipeline records the exception's class name in its failure evidence, so no message is parsed. A GPU that dropped
off the bus shows up exactly this way: the running prompt loses its server, and every later launch exits at start-up.
The GPU-loss check reads the fault of a video or a picture (``comfy_backend_fault``); the video-backend hold reads only
a video's (``video_backend_fault``).
A plain ``ComfyStartupError`` (launch flags, auto-start off, an unusable workflow) refuses one job and is not listed.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from typing import Any

from src.api.webui_failure_evidence import METADATA_KEY
from src.queue.backend_dependency import classify_job


class VideoBackendFault(str, Enum):
    #: The backend never became ready, so nothing of this attempt was dispatched.
    START_FAILED = "backend_start_failed"
    #: The backend stopped answering, or exited, under a job that was using it.
    LOST = "backend_lost"


_FAULTS = {
    "ComfyLaunchFailed": VideoBackendFault.START_FAILED,
    "ComfyHealthCheckTimeout": VideoBackendFault.START_FAILED,
    "ComfyProcessExited": VideoBackendFault.LOST,
    "EndpointUnavailable": VideoBackendFault.LOST,
    "DispatchOutcomeUnknown": VideoBackendFault.LOST,
}

#: ``classify_job`` reason codes of the work that runs on ComfyUI.
_COMFY_REASONS = frozenset({"comfy_video_workflow", "comfy_image"})


def runs_comfy_video(job: Any) -> bool:
    return classify_job(job).reason == "comfy_video_workflow"


def comfy_backend_fault(
    job: Any, *, result: Mapping[str, Any] | None = None, exc: BaseException | None = None
) -> VideoBackendFault | None:
    """The backend fault of one failed ComfyUI video or picture job, or ``None`` for any other job or failure."""

    if classify_job(job).reason not in _COMFY_REASONS:
        return None
    if exc is not None:
        name = type(exc).__name__
    else:
        metadata = (result or {}).get("metadata")
        evidence = metadata.get(METADATA_KEY) if isinstance(metadata, Mapping) else None
        name = str(evidence.get("exception_type")) if isinstance(evidence, Mapping) else ""
    return _FAULTS.get(name)


def video_backend_fault(
    job: Any, *, result: Mapping[str, Any] | None = None, exc: BaseException | None = None
) -> VideoBackendFault | None:
    """The backend fault of one failed ComfyUI video job, or ``None`` for any other job or failure."""

    return comfy_backend_fault(job, result=result, exc=exc) if runs_comfy_video(job) else None


__all__ = ["VideoBackendFault", "comfy_backend_fault", "runs_comfy_video", "video_backend_fault"]
