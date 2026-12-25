"""Opt-in, read-only-evidence recovery on the existing queue; no dispatch or scheduler."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar

from src.queue.job_model import JobStatus
from src.queue.mac_hold_watch import MacHoldWatch
from src.queue.serial_attempt import (
    IMAGE_TARGET,
    MAC_TARGETS,
    AttemptConflict,
    chosen_worker,
    worker_of,
)
from src.queue.serial_attempt_repository import (
    pending_attempt_ids,
    read_attempt,
    withdraw_unsent,
)
from src.services.serial_attempt_service import (
    PublicationReader,
    ReceiptReader,
    SerialAttemptService,
)

if TYPE_CHECKING:
    from src.queue.job_model import Job
    from src.queue.job_queue import JobQueue

logger = logging.getLogger(__name__)

RELEASE_BUTTON = "I checked the Mac: release this job"
#: The one sentence every Cancel, Remove and hold line uses for a job that belongs to the Mac.
MAC_JOB_WAY_OUT = (
    "in Engine Settings, open Mac pilot and press 'Check again', or look at ComfyUI on the Mac "
    f"and press '{RELEASE_BUTTON}'"
)
MAC_CANCEL_ANSWER = (
    "Not cancelled: this job was handed to the Mac, and StableNew cannot stop it there. "
    f"To end it here: {MAC_JOB_WAY_OUT}."
)

#: FARM-2C-1: the answer while both computers have their own job. It promises no stop: the Mac confirmed none.
MAC_STOPPED_WAITING = (
    "The PC no longer waits for this job. It was handed to the Mac, which may still finish it, and it keeps its "
    f"place there. To end it here: {MAC_JOB_WAY_OUT}."
)


def is_mac_attempt(queue: object, job_id: str | None) -> bool:
    """Projection only (no database read): may this job's render be on the Mac right now?"""
    held = getattr(queue, "_serial_attempt_ids", None)
    return isinstance(held, frozenset) and job_id in held


def mac_picture_words(queue: object, job_id: str | None = None) -> str:
    """Our own words for why a picture on the Mac is still open, or nothing. Projection only.

    The video pilot shows its reasons in its own window, so its texts do not change.
    """
    routes = getattr(queue, "serial_routes", None)
    route = routes.get(IMAGE_TARGET) if isinstance(routes, SerialRoutes) else None
    held: frozenset[str] = getattr(queue, "_serial_attempt_ids", frozenset())
    wanted = sorted(held) if job_id is None else [job_id]
    holds = dict(route.holds) if isinstance(route, SerialRoute) else {}
    return next((holds[found] for found in wanted if found in held and found in holds), "")


def mac_age_words(queue: object) -> str:
    """How long the open Mac job is open, and what is wrong once a limit has passed. No database read."""
    routes = getattr(queue, "serial_routes", None)
    if not isinstance(routes, SerialRoutes):
        return ""
    return "; ".join(hold.late or hold.age_words() for hold in routes.watch.holds())


@dataclass(frozen=True)
class SerialRecoveryAdapters:
    """Explicit caller-owned bounded readers for the original target. No settings activation."""

    authorized_target_id: str
    receipts: ReceiptReader
    publications: PublicationReader
    enabled: bool = False


#: Pauses between two looks at a Mac that cannot be reached, doubling from the first to the longest.
FIRST_PAUSE_SECONDS = 30.0
MAX_PAUSE_SECONDS = 600.0


class SerialRoute:
    """One way to a named worker: the video pilot or the picture route. ``SerialRoutes`` holds them."""

    __slots__ = ()
    target_id: ClassVar[str]
    #: True when a send without an answer can be looked up on the Mac. Looking up never sends.
    finds_lost_send: ClassVar[bool] = False
    enabled: bool
    busy: threading.Lock
    holds: dict[str, str]

    def execute(self, queue: JobQueue, job: Job, stopping: Callable[[], bool]) -> None:
        raise NotImplementedError

    def recover(self, queue: JobQueue, job_id: str, stopping: Callable[[], bool]) -> None:
        raise NotImplementedError


class SerialRoutes:
    """``JobQueue.serial_routes``: the routes that are switched on, by target. Holding one contacts nothing.

    It is a lookup, not a scheduler: the job's own frozen choice names the route, and the queue still runs one
    job at a time. A job whose route is missing here is held or refused; it never runs on this PC.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._routes: dict[str, SerialRoute] = {}
        self._clock = clock
        self._waits: dict[str, tuple[float, float]] = {}  # target -> (not before, the pause so far)
        self.watch = MacHoldWatch()
        self.refused = ""  # already in the log: an idle queue asks again every second

    def wait(self, target_id: str) -> float:
        """This worker could not be reached: ask it again after a pause that grows up to a limit."""
        _until, last = self._waits.get(target_id, (0.0, 0.0))
        pause = min(MAX_PAUSE_SECONDS, last * 2 or FIRST_PAUSE_SECONDS)
        self._waits[target_id] = (self._clock() + pause, pause)
        return pause

    def answered(self, target_id: str) -> None:
        self._waits.pop(target_id, None)

    def pausing(self, job: Job) -> bool:
        """The job waits because its worker could not be reached a moment ago."""
        until, _pause = self._waits.get(chosen_worker(job._normalized_record), (0.0, 0.0))
        return self._clock() < until

    def __bool__(self) -> bool:
        return bool(self._routes)

    def get(self, target_id: str) -> SerialRoute | None:
        return self._routes.get(target_id)

    def for_record(self, record: Any) -> SerialRoute | None:
        """The route the job itself names, or ``None``."""
        return self._routes.get(chosen_worker(record))

    def holds(self, job: Job) -> bool:
        """The job names a worker whose route is off, or that route's approval changed. It waits here for it;
        it never runs on this PC."""
        record = job._normalized_record
        if worker_of(record) == "local":
            return False
        route: Any = self.for_record(record)
        return route is None or not route.accepts(record) or self.pausing(job)

    def switch(self, target_id: str, route: SerialRoute | None) -> None:
        """One route on, or off with ``None``. The other route is not touched."""
        if target_id not in MAC_TARGETS or (route is not None and route.target_id != target_id):
            raise AttemptConflict("This route belongs to another worker")
        routes = {key: value for key, value in self._routes.items() if key != target_id}
        if route is not None:
            routes[target_id] = route
        self._routes = routes  # replaced whole: readers hold no lock
        self.answered(target_id)


def attempt_route(queue: JobQueue, job_id: str) -> SerialRoute | None:
    """The route a stored attempt was sent on, whatever is switched on today."""
    return queue.serial_routes.get(read_attempt(queue.repository, job_id).identity.target_id)


def refresh_serial_projection(queue: JobQueue) -> None:
    """Caller owns the transition lock (or unpublished construction). Never hold the projection lock across I/O."""
    pending = pending_attempt_ids(queue.repository)
    with queue._lock:
        previous = queue._serial_attempt_ids
        queue._serial_attempt_ids = previous | pending  # fail closed if projection fails
    unreadable: set[str] = set()
    seen: dict[str, tuple[Any, tuple[object, ...] | None]] = {}
    for job_id in previous | pending:
        try:
            row = queue.repository.get_job_model(job_id)
        except (AttemptConflict, TypeError, ValueError, sqlite3.Error):
            logger.exception("Serial attempt %s requires action; cannot project its row", job_id)
            unreadable.add(job_id)
            seen[job_id] = (None, None)
            continue
        if row is not None:
            with queue._lock:
                job = queue._jobs.get(job_id) or row
                queue._project_locked(job, row)
            if job_id in pending:
                seen[job_id] = (row.started_at, _progress(queue, job_id))
    with queue._lock:
        queue._serial_attempt_ids = pending | unreadable
    queue.serial_routes.watch.observe(seen)


def claim_refused(queue: JobQueue, job_id: str, reason: AttemptConflict) -> None:
    """The database gave this job no worker. Says so once, and shows the queue the row it may have missed."""
    message = f"{job_id} was not claimed: {reason}"
    if queue.serial_routes.refused != message:
        queue.serial_routes.refused = message
        logger.warning(message)
    refresh_serial_projection(queue)


def _progress(queue: JobQueue, job_id: str) -> tuple[object, ...] | None:
    try:
        attempt = read_attempt(queue.repository, job_id)
    except (AttemptConflict, TypeError, ValueError):
        return None
    return attempt.identity.attempt_id, attempt.revision


def return_unsent(queue: JobQueue, job_id: str, *, wait: bool) -> bool:
    """The Mac could not be reached. Without a stored send mark nothing was sent: drop the attempt, and with
    ``wait`` put the job back in its place in the queue. False: something may have been sent, or no such job."""
    with queue.repository.defer_emissions(), queue._transition_lock:
        if not withdraw_unsent(queue.repository, job_id):
            return False
        refresh_serial_projection(queue)
        if not wait:
            return False
        with queue._lock:
            job = queue._running_locked(job_id)
            counter = queue._claimed_counters.get(job_id)
        if job is None:
            return False
        # It did not start: its age counts from the claim that reaches the Mac.
        queue._commit_return(job, "mac_unreachable_wait", counter=counter, started_at=None)
    queue._notify_status(job, JobStatus.QUEUED)
    return True


def reconcile_serial_attempts(queue: JobQueue, adapters: SerialRecoveryAdapters | None) -> None:
    """One startup read pass before exposing the runner. A missing/mismatched read retains ownership.

    Readers must be bounded and authenticate the original target/prompt. No production adapters are supplied.
    Repository emissions are deferred until the queue projection is reconciled and its transition lock is released.
    """
    if adapters is None or adapters.enabled is not True:
        return
    service = SerialAttemptService(
        queue.repository, authorized_target_id=adapters.authorized_target_id, enabled=True
    )
    with queue.repository.defer_emissions():
        with queue._transition_lock:
            refresh_serial_projection(queue)
            pending = queue._serial_attempt_ids
        try:
            for job_id in sorted(pending):
                try:
                    service.reconcile(job_id, adapters.receipts, adapters.publications)
                except (AttemptConflict, OSError, TypeError, ValueError, sqlite3.Error):
                    logger.exception("Serial attempt %s remains held for recovery", job_id)
        finally:
            with queue._transition_lock:
                refresh_serial_projection(queue)
    queue._notify_state_listeners()
