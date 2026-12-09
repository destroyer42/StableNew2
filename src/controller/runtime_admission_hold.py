# Subsystem: Controller
# Role: Queue hold for a runtime-level admission refusal, released by a fresh admission check (POISON-HOLD).

"""A refusal that is the runtime's fault holds the queue instead of failing every queued job one after another.

The queue owns the hold (``JobQueue.hold_admission_dispatch``: in memory, never a lifecycle status). This object
decides what it covers (everything, or only the jobs that need the WebUI) and when it goes: it repeats the read-only
part of runtime admission and releases once nothing poisons the runtime. It restarts, kills and launches nothing, and
it does not change how poisoning is detected.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

from src.controller.webui_runtime_probe import ProbeResult
from src.queue.job_queue import JobQueue
from src.utils import LogContext, log_with_ctx

logger = logging.getLogger(__name__)

AdmissionAssess = Callable[..., Mapping[str, Any]]

#: Poison that only says "the runtime is not answering". For a runtime that is not up, the WebUI outage hold and the
#: pre-claim runtime handoff own that state, and an admission hold would stop the handoff from launching it.
_DOWN_CODES = frozenset({"connection_dead", "startup_backoff", "stale_progress"})
_REASONS = {
    "connection_dead": "the WebUI does not answer the connection check",
    "startup_backoff": "the WebUI is backing off after failed starts",
    "stale_progress": (
        "the WebUI still reports an old job as running and nothing restarts it: "
        "restart the WebUI (if StableNew started it, close and reopen StableNew)"
    ),
}
_UNKNOWN_REASON = "the image runtime refused new work"
#: A job refused this often while the WebUI answers fails: the re-check and the executor disagree.
MAX_REFUSALS_PER_JOB = 3


class _NotProbed:
    """Stands in for the client of a runtime that is down, so the check records no readiness failure against it."""

    def check_connection(self, timeout: float | None = None) -> bool:
        return True


class RuntimeAdmissionCheck:
    """The default re-check: the executor's own ``RuntimeAdmission.assess_runtime_state``, outside any job."""

    def __init__(self) -> None:
        self._client: Any = None

    def _webui_client(self) -> Any:
        if self._client is None:
            from src.controller.ports.default_runtime_ports import DefaultImageRuntimePorts

            ports = DefaultImageRuntimePorts()
            self._client = ports.create_client(base_url=ports.base_url())
        return self._client

    def __call__(self, *, runtime_up: bool) -> Mapping[str, Any]:
        from src.api.webui_process_manager import get_global_webui_process_manager
        from src.pipeline.runtime_admission import RuntimeAdmission
        from src.utils.process_inspector_v2 import collect_process_risk_snapshot

        client = self._webui_client() if runtime_up else _NotProbed()
        admission = RuntimeAdmission(
            client=lambda: client,
            image_performance=lambda: None,
            job_id=lambda: None,
            remaining_stages=list,
            recover=lambda **_: False,
            process_manager=get_global_webui_process_manager,
            gpu_snapshot=lambda: None,
            process_risk=collect_process_risk_snapshot,
        )
        return admission.assess_runtime_state(stage_name="queue_recheck")


def _describe(cause: Mapping[str, Any], state: Mapping[str, Any]) -> str:
    code = str(cause.get("code") or "")
    if code == "duplicate_process":
        risk = state.get("process_risk") or {}
        return (
            "more than one StableNew or WebUI is running "
            f"({int(risk.get('significant_main_tree_count') or 0)} StableNew and "
            f"{int(risk.get('webui_runtime_tree_count') or 0)} WebUI process trees, "
            f"{len(risk.get('suspicious_processes') or [])} suspicious processes); close the extra one"
        )
    return _REASONS.get(code) or str(cause.get("message") or _UNKNOWN_REASON)


def _concerns_webui_only(cause: Mapping[str, Any], state: Mapping[str, Any]) -> bool:
    """Whether jobs that do not use the WebUI may still run. A second StableNew (or an unknown cause) says no."""

    code = cause.get("code")
    if code == "duplicate_process":
        risk = state.get("process_risk") or {}
        return int(risk.get("significant_main_tree_count") or 0) <= 1
    return code in _DOWN_CODES


class RuntimeAdmissionHold:
    """Places the queue's admission hold and releases it when a fresh check passes (throttled, single flight)."""

    def __init__(
        self,
        job_queue: JobQueue,
        *,
        probe: Callable[[], ProbeResult],
        assess: AdmissionAssess | None = None,
        clock: Callable[[], float] = time.monotonic,
        interval_s: float = 2.0,
    ) -> None:
        self._queue = job_queue
        self._probe = probe
        self._assess = assess or RuntimeAdmissionCheck()
        self._clock = clock
        self._interval_s = max(0.0, float(interval_s))
        self._lock = threading.Lock()
        self._last_check_at = 0.0
        self._refusals: dict[str, int] = {}

    def _poison(self, runtime_up: bool) -> tuple[str, bool]:
        """The reason the runtime is poisoned (``""`` when it is not) and whether only the WebUI is concerned."""

        state = self._assess(runtime_up=runtime_up)
        causes = [
            cause
            for cause in state.get("runtime_causes") or []
            if cause.get("severity") == "poisoned"
            and (runtime_up or cause.get("code") not in _DOWN_CODES)
        ]
        reason = "; ".join(_describe(cause, state) for cause in causes)
        return reason, all(_concerns_webui_only(cause, state) for cause in causes)

    def place(self, job_id: str) -> bool:
        """Hold now, on the executor's refusal; the first check only describes the hold and never releases.

        Returns whether the refused job may go back to the queue (see ``MAX_REFUSALS_PER_JOB``).
        """

        try:
            reason, webui_only = self._poison(True)
        except Exception:  # noqa: BLE001 - an unreadable runtime still holds
            logger.warning("Could not read why runtime admission refused", exc_info=True)
            reason, webui_only = "", False
        if not reason:
            reason, webui_only = _UNKNOWN_REASON, False
        self._last_check_at = self._clock()
        if self._queue.hold_admission_dispatch(reason=reason, webui_only=webui_only):
            self._log(logging.WARNING, "hold_placed", reason, job_id)
        self._refusals[job_id] = self._refusals.get(job_id, 0) + 1
        if self._refusals[job_id] < MAX_REFUSALS_PER_JOB:
            return True
        self._log(logging.WARNING, "requeue_limit_reached", reason, job_id)
        return False

    def maybe_release(self, *, force: bool = False) -> bool:
        hold = self._queue.admission_hold_info()
        if hold is None or hold.get("until_restart"):
            return False
        if not force and self._clock() - self._last_check_at < self._interval_s:
            return False
        if not self._lock.acquire(blocking=False):
            return False  # another caller is already checking
        try:
            self._last_check_at = self._clock()
            try:
                reason, webui_only = self._poison(bool(self._probe().ready))
            except Exception:  # noqa: BLE001 - no proof, no release
                logger.debug("Runtime admission re-check failed", exc_info=True)
                return False
            if reason:
                self._queue.hold_admission_dispatch(reason=reason, webui_only=webui_only)
                return False
            if not self._queue.release_admission_dispatch():
                return False
            self._log(logging.INFO, "hold_released", "runtime admission passes", None)
            return True
        finally:
            self._lock.release()

    @staticmethod
    def _log(level: int, event: str, reason: str, job_id: str | None) -> None:
        log_with_ctx(
            logger,
            level,
            f"RUNTIME_ADMISSION_HOLD | {event}: {reason}",
            ctx=LogContext(job_id=job_id, subsystem="runtime_admission"),
            extra_fields={"event": event, "reason": reason},
        )


__all__ = ["RuntimeAdmissionCheck", "RuntimeAdmissionHold"]
