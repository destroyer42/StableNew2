# Subsystem: Controller
# Role: Decides once, at application start, whether the managed WebUI (Forge) is launched with the application.

"""Leave Forge off at start when the next queued job does not need it.

One read-only decision. It launches nothing and holds nothing: a job that needs Forge later is served by the existing
runtime handoff (``webui_runtime_handoff_gate``), a button or a submission by ``WebUIConnectionController``. Which
engine a job needs is the queue's own rule (``classify_job``). Whatever cannot be told starts Forge, as before.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from src.queue.backend_dependency import classify_job
from src.queue.job_model import JobStatus

logger = logging.getLogger(__name__)

#: Lists no folder can replace. Without a recent saved copy a drop-down would be empty or stale, so Forge starts.
#: The age is proven by samplers and upscalers; the client also offers its known detectors when Forge does not answer.
REQUIRED_SAVED_LISTS = ("samplers", "upscalers", "adetailer_models")


#: A missing service, a malformed job, an unreadable list or a failed probe.
_UNDECIDED = (AttributeError, LookupError, OSError, RuntimeError, TypeError, ValueError)


@dataclass(frozen=True, slots=True)
class StartDecision:
    start: bool
    reason: str


def next_job_needs_webui(queue: Any) -> bool:
    """Whether the next waiting job needs the WebUI. An empty queue needs nothing.

    A paused or held queue names no next job; then every waiting job must be independent of the WebUI.
    """

    candidate = queue.peek_next_dispatch_candidate()
    waiting = (
        [candidate] if candidate is not None else queue.list_jobs(status_filter=JobStatus.QUEUED)
    )
    return any(classify_job(job).held_by_webui_outage for job in waiting)


def decide_webui_start(
    *,
    autostart_enabled: bool,
    handoff_armed: bool,
    queue: Any,
    saved_lists: Any,
    endpoint_present: Callable[[], bool],
) -> StartDecision:
    """``start=False`` only when everything needed to run without Forge is proven."""

    if not autostart_enabled:
        return StartDecision(
            True, "autostart_disabled"
        )  # the caller's path launches nothing in that case
    if not handoff_armed:
        return StartDecision(True, "no_launch_on_demand")
    try:
        if next_job_needs_webui(queue):
            return StartDecision(True, "next_job_needs_webui")
        if not saved_lists.usable(REQUIRED_SAVED_LISTS):
            return StartDecision(True, "saved_lists_missing_or_old")
        if endpoint_present():
            return StartDecision(
                True, "endpoint_in_use"
            )  # already running: the normal path connects to it
    except _UNDECIDED as exc:  # what cannot be told starts Forge as before
        logger.warning(
            "Could not tell whether Forge is needed (%s); starting it", type(exc).__name__
        )
        return StartDecision(True, "undecided")
    return StartDecision(False, "not_needed")


def announce_webui_not_needed(controller: Any) -> None:
    """Forge was left off at start (WebUI-Bootstrap thread): say so, and let the restored queue run."""

    outage = getattr(controller.job_service, "webui_outage", None)
    if outage is not None:
        outage.note_start_not_needed()
    coordinator = getattr(controller, "_application_runtime_coordinator", None)
    if coordinator is not None:
        coordinator.on_webui_not_needed()


__all__ = [
    "REQUIRED_SAVED_LISTS",
    "StartDecision",
    "announce_webui_not_needed",
    "decide_webui_start",
    "next_job_needs_webui",
]
