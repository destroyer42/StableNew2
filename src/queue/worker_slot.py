# Subsystem: Queue
# Role: One worker's place in the runner: its running job, its cancel, and the Mac's own loop.

"""The runner's slots. ``local`` is the main thread's; ``mac`` has a thread only while two slots are on.

A slot is a thread of the one ``SingleNodeJobRunner``, not a second runner or queue: it claims with
``JobQueue.claim_next_job`` and reports through the runner. While one job runs in total the main thread runs the Mac's
jobs too, in its own slot, and nothing here starts a thread.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from typing import TYPE_CHECKING, Any

from src.controller.runtime_state import CancelToken
from src.queue.job_model import Job, JobStatus
from src.queue.mac_return import worker_left
from src.queue.two_slots import LOCAL, MAC
from src.utils import LogContext, log_with_ctx

if TYPE_CHECKING:
    from src.queue.single_node_runner import SingleNodeJobRunner

logger = logging.getLogger(__name__)

#: Longest an idle slot waits before it looks again on its own (queue changes wake it at once).
IDLE_HEARTBEAT_SECONDS = 1.0

#: After one of these the Mac's slot looks again. Anything else ends its thread; the PC's never notices, and the next start
#: of the queue gives the slot a new one.
SLOT_ERRORS = (
    sqlite3.Error,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
)


class WorkerSlot:
    """The state of one slot. Its own thread takes and drops the job; any thread may signal a cancel."""

    def __init__(self, worker: str) -> None:
        self.worker = worker
        self.job: Job | None = None
        self.cancel = threading.Event()
        self.token: CancelToken | None = None
        # A cancel names its job. One that lands between that job's claim and its start waits here for it, by job id,
        # with its ``return_to_queue``: the jobs of two computers can both be at that point.
        # ``lock`` makes "is it the current job?" and the signal one step.
        self.lock = threading.Lock()
        self.pending: dict[str, bool] = {}
        self.return_to_queue = False
        # The job the run callable was last invoked for: the worker's own proof of whether a stop request found
        # the job before or after anything could have been dispatched.
        self.invoked_job_id: str | None = None

    def forget_cancel(self) -> None:
        with self.lock:
            self.cancel.clear()
            self.return_to_queue = False
            self.pending = {}

    def take(self, job: Job, *, closing: bool) -> None:
        """Make ``job`` the current one, with only the cancel that names it (or the application's close)."""
        with self.lock:
            named = job.job_id in self.pending
            self.return_to_queue = self.pending.get(job.job_id, False)
            self.pending = {}
            token = CancelToken()
            job._cancel_token = self.token = token
            self.job = job
            if named or closing:
                self.cancel.set()
                token.cancel()
            else:
                self.cancel.clear()

    def drop(self, job: Job) -> None:
        with self.lock:
            job._cancel_token = None
            self.token = None
            self.job = None
            self.return_to_queue = False

    def signal(self, job_id: str, *, return_to_queue: bool) -> bool:
        """Stop ``job_id`` if it is this slot's job. Otherwise remember it for the start of that job only."""
        with self.lock:
            if self.job is None or self.job.job_id != job_id:
                # Claimed but not started yet: its own start picks this up, and any other job's start drops it.
                self.pending[job_id] = return_to_queue
                return False
            self.return_to_queue = return_to_queue
            self.cancel.set()
            if self.token is not None:
                self.token.cancel()
            return True

    def unname(self, job_id: str) -> None:
        """The other slot has this job, so its cancel must not wait here for a later run."""
        with self.lock:
            self.pending.pop(job_id, None)


class MacThread:
    """The Mac slot's thread. The runner's ``_lifecycle_lock`` guards the start and the decision to retire."""

    def __init__(self, runner: SingleNodeJobRunner, slot: WorkerSlot) -> None:
        self._runner = runner
        self._slot = slot
        self._retiring = False
        self._loop = False
        self.thread: threading.Thread | None = None

    def alive(self) -> bool:
        """It lives and has not decided to end."""
        return self.thread is not None and self.thread.is_alive() and not self._retiring

    def ensure(self, *, loop: bool, job: Job | None = None) -> bool:
        """Start the thread, or ask the living one to go on. The caller holds ``_lifecycle_lock``.

        ``job`` is one already claimed for this slot (Run Next). Without ``loop`` the thread ends after it.
        """
        if self.alive():
            self._loop = self._loop or loop
            return job is None
        self._retiring = False
        self._loop = loop
        self.thread = self._runner._start_mac_worker(self._main, job)
        return self.thread is not None

    def _retires(self) -> bool:
        runner = self._runner
        with runner._lifecycle_lock:
            stopping = runner._stop_event.is_set() or runner._shutting_down
            if (
                not stopping
                and (
                    runner._serial_recheck.is_set()  # "Check again" came meanwhile: that is answered first
                    or (
                        self._loop
                        and runner.job_queue.two_slots_on
                        and runner._can_continue_dispatching()
                    )
                )
            ):
                return False
            self._retiring = True
            return True

    def _main(self, job: Job | None) -> None:
        runner = self._runner
        while True:
            try:
                claimed, job = job, None
                if claimed is not None:
                    self._run(claimed)
                if runner._serial_recheck.is_set():
                    runner._serial_recheck.clear()
                    runner._read_serial_attempts(self._slot)
                if self._retires():
                    return
                if not runner._serial_recheck.is_set() and not self._claim_and_run():
                    runner.job_queue.wait_for_change(IDLE_HEARTBEAT_SECONDS, MAC)
            except SLOT_ERRORS:
                logger.exception(
                    "The Mac's queue slot had an unexpected error. A job it ran keeps its row until it is checked"
                )
                runner._stop_event.wait(IDLE_HEARTBEAT_SECONDS)

    def _claim_and_run(self) -> bool:
        runner = self._runner
        # Clear before claiming: a change that lands between the claim and the wait leaves the event set.
        runner.job_queue.clear_wake(MAC)
        if runner._is_paused and runner._is_paused():
            return False
        self._slot.forget_cancel()
        job = runner.job_queue.claim_next_job(MAC)
        if job is None:
            return False
        self._run(job)
        return True

    def _run(self, job: Job) -> None:
        """Run one claimed job. It is never run on this PC, and after an error its row stays as it is.

        A row that stays RUNNING keeps the Mac's slot closed, so nothing is sent twice; the PC goes on.
        """
        runner, slot = self._runner, self._slot
        log_with_ctx(
            logger,
            logging.INFO,
            "QUEUE_JOB_START | Starting execution on the Mac",
            ctx=LogContext(job_id=job.job_id, subsystem="queue_runner"),
        )
        runner._notify(job, JobStatus.RUNNING)
        slot.invoked_job_id = None
        runner._take(slot, job)
        try:
            if slot.cancel.is_set():
                worker_left(runner.job_queue, job)  # a close keeps the job's place
                runner._settle_cancel(job, slot=slot)
            elif job.status is JobStatus.RUNNING:  # a cancel may have ended it before it got here
                runner._serial_work(job, slot=slot)
        finally:
            slot.drop(job)
            worker_left(runner.job_queue, job)


def slot_field(name: str) -> Any:
    """A runner attribute that is the ``local`` slot's: the name the runner had before it had slots."""

    def read(self: Any) -> Any:
        return getattr(self._local, name)

    def write(self: Any, value: Any) -> None:
        setattr(self._local, name, value)

    return property(read, write)


__all__ = ["IDLE_HEARTBEAT_SECONDS", "LOCAL", "MAC", "MacThread", "WorkerSlot", "slot_field"]
