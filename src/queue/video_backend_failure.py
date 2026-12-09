# Subsystem: Queue
# Role: Which failed ComfyUI video jobs say the backend failed under them, read from the typed failure (GPU-LOSS-HOLD).

"""A ComfyUI video job whose backend would not start, or stopped answering, is not an ordinary job failure.

The pipeline records the exception's class name in its failure evidence, so no message is parsed. A GPU that dropped
off the bus shows up exactly this way: the running prompt loses its server, and every later launch exits at start-up.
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


def runs_comfy_video(job: Any) -> bool:
    return classify_job(job).reason == "comfy_video_workflow"


def video_backend_fault(
    job: Any, *, result: Mapping[str, Any] | None = None, exc: BaseException | None = None
) -> VideoBackendFault | None:
    """The backend fault of one failed ComfyUI video job, or ``None`` for any other job or failure."""

    if not runs_comfy_video(job):
        return None
    if exc is not None:
        name = type(exc).__name__
    else:
        metadata = (result or {}).get("metadata")
        evidence = metadata.get(METADATA_KEY) if isinstance(metadata, Mapping) else None
        name = str(evidence.get("exception_type")) if isinstance(evidence, Mapping) else ""
    return _FAULTS.get(name)


__all__ = ["VideoBackendFault", "runs_comfy_video", "video_backend_fault"]
