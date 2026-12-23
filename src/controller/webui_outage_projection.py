# Subsystem: Controller
# Role: Wording and runtime facts of the WebUI outage projection (read-only; no state, no decisions about holds).

"""What ``WebUIOutageCoordinator.snapshot`` says about each health and about the runtime it watches."""

from __future__ import annotations

from typing import Any

from src.api.webui_failure_evidence import FailureAssessment

HEALTH_MESSAGES = {
    "healthy": "WebUI is available.",
    "unverified": "WebUI is being verified; WebUI jobs stay queued until it is ready.",
    "recovering": "WebUI is being recovered; WebUI jobs stay queued.",
    "unavailable": "WebUI is unavailable; WebUI jobs stay queued and independent jobs continue.",
    "operator_action_required": (
        "WebUI needs operator action (Launch or Retry); WebUI jobs stay queued and "
        "independent jobs continue."
    ),
}
START_NOT_NEEDED_MESSAGE = (
    "Forge is off because the next job does not need it. "
    "It starts by itself when a job does, or press Launch."
)


def still_off(health: str, process_running: bool | None) -> bool:
    """Forge left off at start: any later hold, launch or proof changes the health or the process."""

    return health == "unverified" and process_running is not True


def message_for(health: str, off_not_needed: bool) -> str:
    return START_NOT_NEEDED_MESSAGE if off_not_needed else HEALTH_MESSAGES[health]


def runtime_facts(manager: Any) -> dict[str, Any]:
    owned = manager is not None and bool(getattr(manager, "owns_process", False))
    return {
        "runtime_identity": getattr(manager, "runtime_identity", None),
        "owned_runtime": owned,
        "owned_pid": getattr(manager, "pid", None) if owned else None,
    }


def first_failure_facts(assessment: FailureAssessment | None) -> dict[str, Any]:
    return {
        "first_failure_code": assessment.error_code if assessment else None,
        "dispatch_certainty": assessment.certainty.value if assessment else None,
        "identity_gap": assessment.identity_gap if assessment else None,
    }


__all__ = [
    "HEALTH_MESSAGES",
    "START_NOT_NEEDED_MESSAGE",
    "first_failure_facts",
    "message_for",
    "runtime_facts",
    "still_off",
]
