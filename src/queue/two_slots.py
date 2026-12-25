# Subsystem: Queue
# Role: The two-slot setting (one job on this PC and one on the Mac at the same time) and what it changes in a claim.

"""One slot per worker, behind a setting that is off (FARM-2B-3).

A slot is a worker's one place for a running job. Off means one job in total, whichever computer runs it. The setting is
read inside the claim, so a change needs no restart and never touches a running job: switched off with two jobs running,
both end and nothing new starts before that.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from threading import Event, Lock
from typing import TYPE_CHECKING, Any

from src.queue.idle_batch_eligibility import is_low
from src.queue.job_model import Job, JobStatus
from src.queue.serial_attempt import UNREADABLE, pc_first, worker_of_job
from src.utils.contention_lock import ContentionLock

if TYPE_CHECKING:
    from src.queue.job_repository import JobRepository

SETTING = "two_worker_slots"
LOCAL = "local"
MAC = "mac"

#: The guard. While this has a text the setting cannot be on, whatever the database says. FARM-2C-3 empties it.
NOT_READY = "It cannot be turned on yet. Closing the app and noticing a stuck job are not finished for two computers."


class TwoSlotsRefused(RuntimeError):
    """The setting cannot be turned on; the text says why."""


class TwoSlots:
    """The part of ``JobQueue`` that knows its slots. The state is the queue's own, under the queue's own locks."""

    _lock: Lock | ContentionLock
    _transition_lock: Lock | ContentionLock
    _jobs: dict[str, Job]
    _repository: JobRepository
    _queue: list[tuple[int, int, str]]
    _serial_attempt_ids: Collection[str]
    _wake: Event
    _mac_wake: Event
    _two_slots: bool = False
    _requeued_on_close: dict[str, Job]

    def _notify_state_listeners(self) -> None:
        raise NotImplementedError

    def _is_held_locked(self, job: Job) -> bool:
        raise NotImplementedError

    def _low_deferral_locked(self, queued: Iterable[Job]) -> str | None:
        raise NotImplementedError

    def _restore_two_slots(self) -> None:
        self._mac_wake = Event()
        # The jobs the application close re-queued, as they were while running.
        self._requeued_on_close = {}
        self._two_slots = not NOT_READY and self._repository.get_setting(SETTING, False) is True

    @property
    def two_slots_on(self) -> bool:
        return self._two_slots

    def two_slots_state(self) -> dict[str, Any]:
        """What a screen shows: whether it is on, whether it can be turned on, and why not."""
        return {"on": self._two_slots, "available": not NOT_READY, "reason": NOT_READY}

    def set_two_slots(self, on: bool) -> None:
        """Save the setting. Use ``job_service_two_slots.switch_two_slots``, which also gives the Mac its thread."""
        if on and NOT_READY:
            raise TwoSlotsRefused(NOT_READY)
        with self._transition_lock:
            self._repository.set_setting(SETTING, bool(on))
            with self._lock:
                self._two_slots = bool(on)
        self._notify_state_listeners()

    def two_at_work(self) -> bool:
        """Each computer has its own job, or may have: a cancel must say which one it means (FARM-2C-1)."""
        with self._lock:
            return self._two_slots or len(self._busy_workers_locked()) > 1

    # -- what a slot may take -----------------------------------------------------------------------------------------

    def _slot_closed_locked(self, worker: str) -> bool:
        """``worker``'s slot may claim nothing now, whatever is queued.

        Off: only the main thread claims, for either computer. On: a slot needs its own worker free; a running row whose
        worker cannot be read counts for both. The database checks the same again.
        """
        if not self._two_slots:
            return worker != LOCAL
        busy = self._busy_workers_locked()
        return worker in busy or UNREADABLE in busy

    def _busy_workers_locked(self) -> set[str]:
        return {
            worker_of_job(job) for job in self._jobs.values() if job.status == JobStatus.RUNNING
        }

    def _second_in_total_locked(self, job: Job) -> bool:
        """Off: the other computer still works, for example just after the setting was turned off.

        The database would allow this job. A second job of the same computer it refuses itself, and says why.
        """
        return not self._two_slots and bool(self._busy_workers_locked() - {worker_of_job(job)})

    def _for_other_slot_locked(self, job: Job, worker: str) -> bool:
        """The job waits for the other slot: this one looks past it, and it keeps its place."""
        return self._two_slots and (worker_of_job(job) == MAC) != (worker == MAC)

    def _held_by_attempt_locked(self, job: Job) -> bool:
        """An open attempt on the Mac holds the Mac's slot. With one slot in total that is every job."""
        if not self._serial_attempt_ids:
            return False
        return not self._two_slots or worker_of_job(job) != LOCAL

    def _attempt_closes_pc_locked(self) -> bool:
        return bool(self._serial_attempt_ids) and not self._two_slots

    def _free_of_pc_holds_locked(self, job: Job) -> bool:
        """With two slots no hold of this PC's runtime reaches a Mac job.

        The holds of one engine, one model and the graphics card never do. The runtime hold that is not for the WebUI
        alone does while there is one slot: the Mac job would take the PC's only place, as it always has.
        """
        return self._two_slots and worker_of_job(job) == MAC

    def mac_job_is_first(self) -> bool:
        """Whether a Mac job that may start now stands before every job this PC may start (Run Next)."""
        with self._lock:
            for item in sorted(self._queue):
                job = self._jobs.get(item[2])
                if (
                    job is not None
                    and job.status == JobStatus.QUEUED
                    and not self._is_held_locked(job)
                ):
                    return worker_of_job(job) == MAC
            return False

    def _deferred_low_locked(self, queued: list[Job]) -> tuple[str | None, int]:
        """Why ``LOW`` jobs wait and how many do; each slot is judged by its own jobs (``_pop_next_eligible_locked``)."""

        lines = [queued]
        if self._two_slots:
            lines = [
                [job for job in queued if not self._for_other_slot_locked(job, worker)]
                for worker in (LOCAL, MAC)
            ]
        why: str | None = None
        count = 0
        for line in lines:
            reason = self._low_deferral_locked(line)
            waiting = [job for job in line if is_low(job) and not self._is_held_locked(job)]
            if reason is not None and waiting:
                why, count = why or reason, count + len(waiting)
        return why, count

    # -- the application's close --------------------------------------------------------------------------------------

    @property
    def requeued_on_close(self) -> Job | None:
        """A forced exit needs this when that job's worker never stopped: it was then no normal close.

        With one job from each computer it is the PC's; ``requeued_by_close`` names any of them.
        """

        return next(iter(pc_first(self._requeued_on_close.values())), None)

    def requeued_by_close(self, job_id: str) -> Job | None:
        return self._requeued_on_close.get(job_id)

    # -- one wake per slot, so one slot never swallows the other's --------------------------------------------------------

    def _wake_of(self, worker: str) -> Event:
        return self._mac_wake if worker == MAC else self._wake

    def wake_worker(self) -> None:
        """Wake every idle slot (state changed, or a slot must check its stop condition again)."""
        self._wake.set()
        self._mac_wake.set()

    def clear_wake(self, worker: str = LOCAL) -> None:
        self._wake_of(worker).clear()

    def wait_for_change(self, timeout: float, worker: str = LOCAL) -> bool:
        """Block until queue state changes or ``timeout`` elapses.  Returns whether it was woken."""
        return self._wake_of(worker).wait(max(0.0, timeout))


__all__ = ["LOCAL", "MAC", "NOT_READY", "SETTING", "TwoSlots", "TwoSlotsRefused"]
