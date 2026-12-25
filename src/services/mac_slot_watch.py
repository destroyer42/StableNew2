# Subsystem: Services
# Role: Looks at the Mac's queue slot for the watchdog, whatever this PC does meanwhile.

"""A Mac job is judged by its own age, never by this PC's activity (FARM-2C-3).

It only reports, once per job and limit: no cancel, release, retry or move. A job with a stored attempt is judged by
``MacHoldWatch``, which nobody else asks while the PC is busy and the Mac's thread no longer waits. A job that was claimed
and has no attempt is invisible there, so its running row is timed here.
"""

from __future__ import annotations

import logging
from typing import Any

from src.queue.mac_hold_watch import STALL_SECONDS
from src.queue.serial_attempt import worker_of_job
from src.queue.two_slots import MAC

logger = logging.getLogger(__name__)

SAMPLE_EVERY_S = 5.0


class MacSlotWatch:
    def __init__(self) -> None:
        self._next = float("-inf")
        self._since: dict[str, float] = {}
        self._told: set[str] = set()

    def observe(self, now: float, job_service: Any) -> None:
        """Reads memory only. A queue it does not know is no reason to disturb the watchdog."""
        queue = getattr(job_service, "job_queue", None)
        routes = getattr(queue, "serial_routes", None)
        if queue is None or routes is None or now < self._next:
            return
        self._next = now + SAMPLE_EVERY_S
        try:
            routes.watch.holds()  # logs a job past a limit, once
            open_attempts = queue._serial_attempt_ids
            unsent = {
                job.job_id
                for job in queue.running_jobs()
                if worker_of_job(job) == MAC and job.job_id not in open_attempts
            }
        except (AttributeError, LookupError, RuntimeError, TypeError, ValueError):
            logger.debug("The Mac's slot could not be read", exc_info=True)
            return
        self._since = {job_id: self._since.get(job_id, now) for job_id in unsent}
        self._told &= unsent
        for job_id, since in self._since.items():
            if now - since >= STALL_SECONDS and job_id not in self._told:
                self._told.add(job_id)
                logger.warning(
                    "MAC_SLOT_STUCK | job %s: claimed for the Mac %d min ago and nothing was sent. It holds the Mac's "
                    "place only; Cancel ends it",
                    job_id,
                    int((now - since) // 60),
                )


__all__ = ["MacSlotWatch"]
