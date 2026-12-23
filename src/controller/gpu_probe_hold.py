# Subsystem: Controller
# Role: Hold GPU jobs after a graphics card fault that the health probe could not answer for (GPU-PROBE-SILENT-HOLD).

"""A device fault with no probe answer is neither a proven loss nor a healthy card, so GPU jobs wait for an answer.

The hold is one of the queue's in-memory admission holds (``AdmissionHolds``), beside the runtime's and ComfyUI's. A
read-only re-check repeats the same bounded host probe on its own timer thread until it answers: a healthy card
releases the hold, a lost one turns it into the operator-gated quarantine, and silence keeps it. The failed job keeps
its recorded failure; nothing is replayed. A restart forgets the hold, and the next faulting job places it again.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Callable
from typing import Any

from src.queue.admission_holds import GPU_PROBE_OWNER as HOLD_OWNER
from src.queue.gpu_loss_assessment import GpuLossAssessment, assess_gpu_loss
from src.utils import LogContext, log_with_ctx
from src.utils.gpu_device_health import HostGpuEvidence

logger = logging.getLogger(__name__)

HOLD_REASON = "the graphics card reported a fault and its health check gives no answer"
RECHECK_S = 30.0
RECHECK_THREAD_NAME = "GpuProbeHoldRecheck"


def _default_schedule(delay_s: float, action: Callable[[], None]) -> threading.Timer:
    timer = threading.Timer(delay_s, action)
    timer.name = RECHECK_THREAD_NAME
    timer.daemon = True
    timer.start()
    return timer


class GpuProbeHold:
    """Places the hold and re-checks it until the probe answers. Thread-safe; one pending re-check at a time."""

    def __init__(
        self,
        job_queue: Any,
        *,
        probe: Callable[[], HostGpuEvidence],
        on_confirmed: Callable[[Any, GpuLossAssessment], None],
        schedule: Callable[[float, Callable[[], None]], Any] = _default_schedule,
        recheck_s: float = RECHECK_S,
    ) -> None:
        self._queue = job_queue
        self._probe = probe
        self._on_confirmed = on_confirmed
        self._schedule = schedule
        self._recheck_s = recheck_s
        self._lock = threading.Lock()
        self._generation = 0  # a newer fault or ``close`` makes an older re-check do nothing
        self._pending: Any = None
        self._closed = False

    def place(self, job: Any, assessment: GpuLossAssessment) -> None:
        """Hold before the worker's next claim, then start the re-checks."""

        applied = self._queue.hold_admission_dispatch(
            reason=HOLD_REASON, until_restart=True, owner=HOLD_OWNER
        )
        if applied:
            self._log(logging.WARNING, "hold_placed", getattr(job, "job_id", None))
        with self._lock:
            self._cancel_pending()
            generation = self._generation
        self._arm(generation, job, assessment)

    def close(self) -> None:
        """Terminal: no further re-check. Never waits and never releases the hold."""

        with self._lock:
            self._closed = True
            self._cancel_pending()

    def _cancel_pending(self) -> None:
        self._generation += 1
        pending, self._pending = self._pending, None
        if pending is not None:
            pending.cancel()

    def _arm(self, generation: int, job: Any, assessment: GpuLossAssessment) -> None:
        with self._lock:
            if not self._closed and generation == self._generation:
                self._pending = self._schedule(
                    self._recheck_s, lambda: self._recheck(generation, job, assessment)
                )

    def _recheck(self, generation: int, job: Any, assessment: GpuLossAssessment) -> None:
        settled = False
        try:
            settled = self._settle(generation, job, assessment)
        except (RuntimeError, OSError, sqlite3.Error):
            logger.exception("GPU_PROBE_HOLD | re-check failed")
        finally:  # whatever went wrong, the hold stays and is checked again
            if not settled:
                self._arm(generation, job, assessment)

    def _settle(self, generation: int, job: Any, assessment: GpuLossAssessment) -> bool:
        """Whether the probe's answer (or a quarantine already in force) ended the hold."""

        quarantined = self._queue.is_gpu_quarantined() is True
        host = None if quarantined else self._probe()
        with self._lock:
            if self._closed or generation != self._generation:
                return True  # superseded while the probe ran
        if host is not None:
            answer = assess_gpu_loss(assessment.facts, host)
            if answer.confirmed:
                self._on_confirmed(job, answer)  # in force before this hold goes
                quarantined = True
            elif not host.positive_recovery:
                return False
        self._queue.release_admission_dispatch(HOLD_OWNER)
        event = "hold_replaced_by_quarantine" if quarantined else "hold_released"
        self._log(logging.INFO, event, getattr(job, "job_id", None))
        return True

    @staticmethod
    def _log(level: int, event: str, job_id: str | None) -> None:
        log_with_ctx(
            logger,
            level,
            f"GPU_PROBE_HOLD | {event}",
            ctx=LogContext(job_id=job_id, subsystem="gpu_device_loss"),
            extra_fields={"event": event},
        )


__all__ = ["HOLD_OWNER", "HOLD_REASON", "RECHECK_S", "RECHECK_THREAD_NAME", "GpuProbeHold"]
