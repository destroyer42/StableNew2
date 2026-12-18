# Subsystem: Queue
# Role: Provides the runnable projection of the durable job repository.

"""Thread-safe runnable projection with priority + FIFO behavior.

PR-CORE1-060: queue runtime is NJR-only for active jobs. Queue items rely on
`_normalized_record`, `config_snapshot`, and `snapshot`, not `pipeline_config`.
"""

from __future__ import annotations

import copy
import heapq
import logging
import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Event, Lock
from typing import Any

from src.api.webui_failure_evidence import FailureAssessment
from src.queue.backend_dependency import DependencyAssessment, classify_job
from src.queue.dispatch_evidence import (
    NO_EVIDENCE,
    REFUSAL_MESSAGE,
    refusal_envelope,
    withhold_requeue_after_progress,
)
from src.queue.idle_batch_eligibility import (
    DEFER_HELD_HIGHER,
    DEFER_PHONE_CONFIRM,
    HELD_BATCHES_SETTING,
    PRIORITY_ADMISSION_BOUND_S,
    PriorityAdmissionGate,
    batch_token_of,
    clean_token,
    held_batches_from_setting,
    is_low,
    sorted_tokens,
)
from src.queue.job_history_store import (
    APP_CLOSE_REQUEUE_CONTROL_ACTION,
    RETURN_REFUSED_CONTROL_ACTION,
)
from src.queue.job_model import Job, JobStatus, StageCheckpoint
from src.queue.job_repository import InvalidLifecycleTransition, JobRepository, JobStatusChanged
from src.utils.contention_lock import ContentionLock

logger = logging.getLogger(__name__)

#: Repository setting that persists the GPU device-loss dispatch quarantine (PR-QUEUE-GPU-180).
GPU_QUARANTINE_SETTING = "gpu_dispatch_quarantine"
# A RUNNING job's progress is live in memory on every report; its row is written at most this often (AUDIT-01).
PROGRESS_WRITE_INTERVAL_S = 5.0


@dataclass(frozen=True, slots=True)
class QueuedCancelOutcome:
    """What a guarded queued-only cancel actually did to one job."""

    job_id: str
    #: ``cancelled`` (this call performed QUEUED -> CANCELLED), ``skipped`` (not QUEUED at the transition
    #: or unknown to the queue) or ``error`` (the repository refused the write).
    outcome: str
    #: The status the job was observed in when it was skipped.
    observed_status: JobStatus | None = None
    detail: str = ""


@dataclass(frozen=True, slots=True)
class RemoveManyOutcome:
    """What ``JobQueue.remove_many`` did: every requested id lands in exactly one list."""

    removed: tuple[str, ...] = ()
    #: Left alone because the job is RUNNING (or was claimed by the worker before the batch committed).
    running: tuple[str, ...] = ()
    #: Not in the runnable projection (already finished, already removed, or never known).
    missing: tuple[str, ...] = ()
    #: The repository refused the transition for another reason (job id -> detail).
    errors: tuple[tuple[str, str], ...] = ()


class JobQueue:
    """Thread-safe runnable projection of one authoritative repository."""

    _FINAL_STATUSES = {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED}

    def __init__(
        self,
        *,
        repository: JobRepository | None = None,
        history_store: JobRepository | None = None,
    ) -> None:
        if repository is not None and history_store is not None and repository is not history_store:
            raise ValueError("JobQueue accepts exactly one JobRepository authority")
        selected = repository or history_store
        if selected is not None and not isinstance(selected, JobRepository):
            raise TypeError("JSON/JSONL stores cannot be attached to the live queue")
        self._repository = selected or JobRepository()
        self._queue: list[tuple[int, int, str]] = []
        self._jobs: dict[str, Job] = {}
        self._counter = 0
        # Two locks, so that reading the projection never waits for the disk (PR-QUEUE-LOCK-IO-N9):
        # * ``_transition_lock`` serializes every lifecycle writer (claim, transitions, progress, runtime checkpoints,
        #   reorders, dispatch holds) from its decision through the durable repository commit to its projection. It
        #   is the "claim lock": a holder decides, commits and projects without another writer in between.
        # * ``_lock`` guards the in-memory projection (``_jobs``, the heap, the flags). It is held only for in-memory
        #   work and NEVER across a repository call, so a reader (queue projection, GUI, runner idle checks) cannot
        #   be parked behind a commit waiting on SQLite or fsync.
        # Lock order: _quarantine_lock, then _admission_lock, then _transition_lock, then _lock.
        self._transition_lock = ContentionLock("job_queue_transition", reentrant=False)
        self._lock = ContentionLock("job_queue", reentrant=False)
        # Set whenever queue state changes (see ``_notify_state_listeners``); the runner idles on it instead of polling.
        self._wake = Event()
        # Serializes durable queue-order writers (admission and complete reorders) with the
        # projection step that follows them.  Lock order: _admission_lock, then _lock.
        self._admission_lock = Lock()
        self._paused = False
        # Process-lifetime dispatch fence (PR-RUNTIME-SHUTDOWN-140). Never persisted: unlike ``_paused`` it
        # must not survive the process, so jobs left QUEUED resume under the normal startup policy.
        self._dispatch_fenced = Event()
        # Process-lifetime, in-memory WebUI dispatch hold (PR-QUEUE-WEBUI-171). Never persisted and never a
        # lifecycle status: held jobs stay durably QUEUED in their original order, and independent work (native
        # SVD / Comfy video) remains claimable. Distinct from ``_paused`` (the user's whole-queue pause).
        self._webui_hold: dict[str, Any] | None = None
        # Process-lifetime, in-memory update hold (LAUNCH-UPDATE-1): every QUEUED job stays QUEUED in place while the
        # running job finishes before a live-update restart. Never persisted, so the restarted process resumes the
        # queue under the normal startup policy; distinct from ``_paused`` and from the shutdown fence (releasable).
        self._update_hold: dict[str, Any] | None = None
        # Process-lifetime, in-memory runtime admission hold (POISON-HOLD): the runtime itself refused work, so QUEUED
        # jobs wait in place until a fresh admission check passes. A restart checks again on the first job.
        self._admission_hold: dict[str, Any] | None = None
        # GPU device-loss dispatch quarantine (PR-QUEUE-GPU-180). Unlike the WebUI hold it IS persisted through the
        # repository's settings, so a reboot cannot silently authorize execution; it is still not a lifecycle
        # status, not the user's whole-queue pause and not the auto-run preference.
        self._gpu_quarantine: dict[str, Any] | None = None
        self._quarantine_lock = Lock()
        # IDLE-GPU-100 IG-1: the persisted held-batch set (batch tokens, beside ``queue_paused``) and the in-memory
        # phone-confirm gate. Both are eligibility only. ``_batch_hold_lock`` keeps one hold/release's durable write
        # and projection together; it is taken only before the queue locks, like ``_quarantine_lock``.
        self._held_batches: frozenset[str] = frozenset()
        self._batch_hold_lock = Lock()
        self._batch_tokens: dict[str, str | None] = {}
        self._priority_admission = PriorityAdmissionGate()
        self._dependency_cache: dict[str, DependencyAssessment] = {}
        # Heap counter of a claimed job, so an undispatched return restores its original position.
        self._claimed_counters: dict[str, int] = {}
        # ``time.monotonic()`` of each RUNNING job's last durable progress write; dropped when it leaves RUNNING.
        self._progress_written_at: dict[str, float] = {}
        self._history_store = self._repository
        # PR-MEMORY-001: Bounded finalized jobs (max 100) using deque for FIFO eviction
        self._finalized_jobs_order: deque[str] = deque(maxlen=100)
        self._finalized_jobs: dict[str, Job] = {}
        self._status_callbacks: list[Callable[[Job, JobStatus], None]] = []
        self._state_listeners: list[Callable[[], None]] = []
        self._state_notifications_suppressed = 0
        self._state_notifications_pending = False
        # The job the application close re-queued, as it was while running (see ``requeued_on_close``).
        self._requeued_on_close: Job | None = None
        self._restore_repository_projection()

    @property
    def repository(self) -> JobRepository:
        return self._repository

    @property
    def requeued_on_close(self) -> Job | None:
        """A forced exit needs this when that job's worker never stopped: it was then no normal close."""

        return self._requeued_on_close

    def _restore_repository_projection(self) -> None:
        for job in self._repository.load_runnable_jobs(recover_interrupted=True):
            job._persist_runtime_state = lambda current=job: self.persist_runtime_state(current)
            self._counter += 1
            self._jobs[job.job_id] = job
            heapq.heappush(self._queue, (-int(job.priority), self._counter, job.job_id))
        self._paused = bool(self._repository.get_setting("queue_paused", False))
        stored = self._repository.get_setting(GPU_QUARANTINE_SETTING, None)
        if isinstance(stored, dict) and stored.get("incident_id"):
            self._gpu_quarantine = dict(stored)
        self._held_batches = held_batches_from_setting(
            self._repository.get_setting(HELD_BATCHES_SETTING, None)
        )

    def submit(self, job: Job) -> None:
        self.submit_many([job])

    def submit_many(
        self, jobs: Iterable[Job], *, experiment_snapshots: Mapping[str, str] | None = None
    ) -> None:
        """Admit a batch all-or-none: durable commit first, then ONE projection step.

        The repository commits the whole batch in a single transaction.  If that raises, nothing
        was added to the runnable projection and no state change is announced.  Only after the
        commit are all new jobs made runnable together under the queue lock, so a worker can never
        observe a partially projected batch. Admissions serialize durable commit and projection
        together, preserving repository FIFO order across concurrent callers. ``experiment_snapshots``
        (hash -> canonical JSON) are stored once in the same repository transaction (LEARN-SNAPSHOT-914).
        """

        batch = list(jobs)
        if not batch:
            return
        # Keep the projection lock free for repository observers that read the queue.
        with self._admission_lock:
            if experiment_snapshots:
                self._repository.record_job_submissions(
                    batch, experiment_snapshots=experiment_snapshots
                )
            else:
                self._repository.record_job_submissions(batch)
            for job in batch:
                job._persist_runtime_state = lambda current=job: self.persist_runtime_state(current)
            with self._lock:
                for job in batch:
                    self._counter += 1
                    self._jobs[job.job_id] = job
                    heapq.heappush(self._queue, (-int(job.priority), self._counter, job.job_id))
        self._notify_state_listeners()

    def request_dispatch_fence(self) -> None:
        """Refuse new claim attempts immediately, including ones waiting for the queue lock."""
        self._dispatch_fenced.set()

    def fence_dispatch(self) -> None:
        """Fence new claims and wait for any already-authorized claim to leave its critical section."""
        self.request_dispatch_fence()
        with self._transition_lock:
            pass

    def is_dispatch_fenced(self) -> bool:
        return self._dispatch_fenced.is_set()

    def hold_webui_dispatch(self, *, reason: str, incident_id: str | None = None) -> bool:
        """Stop claiming WebUI-dependent (and unresolved) work; independent video keeps flowing.

        Returns whether the hold was newly applied. The first reason/incident is kept while a hold is active. The hold
        is read and written under the lock that makes eligibility and the QUEUED -> RUNNING transition atomic.
        """

        with self._transition_lock, self._lock:
            if self._webui_hold is not None:
                return False
            self._webui_hold = {"reason": str(reason or ""), "incident_id": incident_id}
        self._notify_state_listeners()
        return True

    def release_webui_dispatch(self) -> bool:
        """Make held jobs claimable again, in their original priority/FIFO order."""

        with self._lock:
            if self._webui_hold is None:
                return False
            self._webui_hold = None
        self._notify_state_listeners()
        return True

    def webui_hold_info(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._webui_hold) if self._webui_hold is not None else None

    def is_webui_held(self) -> bool:
        with self._lock:
            return self._webui_hold is not None

    def hold_dispatch_for_update(self, *, reason: str) -> bool:
        """Stop every new claim before a live-update restart; the running job is untouched (LAUNCH-UPDATE-1).

        Returns whether the hold was newly applied; the first reason is kept. Applied under the claim lock, so no claim
        decided before it can commit after it. In memory only.
        """

        with self._transition_lock, self._lock:
            if self._update_hold is not None:
                return False
            self._update_hold = {"reason": str(reason or "")}
        self._notify_state_listeners()
        return True

    def release_update_hold(self) -> bool:
        with self._lock:
            if self._update_hold is None:
                return False
            self._update_hold = None
        self._notify_state_listeners()
        return True

    def update_hold_info(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._update_hold) if self._update_hold is not None else None

    def is_update_held(self) -> bool:
        with self._lock:
            return self._update_hold is not None

    def hold_admission_dispatch(
        self, *, reason: str, webui_only: bool = False, until_restart: bool = False, owner: str = ""
    ) -> bool:
        """Stop new claims while runtime admission refuses work (POISON-HOLD); cancelling still works.

        ``webui_only``: every cause concerns the WebUI, so jobs proven independent of it (video) still run.
        ``until_restart``: no re-check proves it gone (GPU-LOSS-HOLD); only the named ``owner`` may release it. Returns
        whether the hold was newly applied; a later call only refreshes it. Applied under the claim lock.
        """
        record = {"reason": str(reason or ""), "webui_only": bool(webui_only)}
        if until_restart:
            record.update(until_restart=True, **({"owner": owner} if owner else {}))
        with self._transition_lock, self._lock:
            previous = self._admission_hold
            if previous and previous.get("until_restart") and not until_restart:
                return False
            self._admission_hold = record
        if previous != record:
            self._notify_state_listeners()
        return previous is None

    def release_admission_dispatch(self, owner: str = "") -> bool:
        with self._lock:  # an until_restart hold goes to its owner only
            hold = self._admission_hold or {"until_restart": True}  # no hold: nothing to release
            if hold.get("until_restart") and (not owner or hold.get("owner") != owner):
                return False
            self._admission_hold = None
        self._notify_state_listeners()
        return True

    def admission_hold_info(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._admission_hold) if self._admission_hold is not None else None

    def is_admission_held(self) -> bool:
        with self._lock:
            return self._admission_hold is not None

    # -- GPU device-loss dispatch quarantine (PR-QUEUE-GPU-180) -------------------------------------------------------

    def quarantine_gpu_dispatch(self, incident: Mapping[str, Any]) -> bool:
        """Stop claiming GPU-dependent work after a confirmed device loss; first incident wins.

        The quarantine is effective in memory under the claim lock *before* it is made durable, so there is no
        window in which a claim can slip through while the write is in flight, and a failed write cannot weaken it.
        Returns whether it was newly applied. Queued jobs keep their identity, status and order.
        """

        record = copy.deepcopy(dict(incident))
        if not str(record.get("incident_id") or ""):
            raise ValueError("a GPU quarantine requires an incident_id")
        # ``_quarantine_lock`` keeps the durable write and the projection of one apply/release together, so a
        # concurrent release can never leave the persisted record and the in-memory flag disagreeing. It is only
        # ever taken before the queue locks and never held across a listener notification. The transition lock makes
        # the in-memory apply wait for a claim already deciding or committing, exactly like the WebUI hold.
        with self._quarantine_lock:
            with self._transition_lock, self._lock:
                if self._gpu_quarantine is not None:
                    return False
                self._gpu_quarantine = record
            try:
                self._repository.set_setting(GPU_QUARANTINE_SETTING, record)
            except Exception:  # noqa: BLE001 - containment must hold even when it cannot be made durable
                logger.exception("GPU quarantine %s could not be persisted", record["incident_id"])
                with self._lock:
                    if self._gpu_quarantine is not None:
                        self._gpu_quarantine = {**self._gpu_quarantine, "persisted": False}
        self._notify_state_listeners()
        return True

    def release_gpu_quarantine(self, incident_id: str | None = None) -> bool:
        """Make GPU work claimable again, in original priority/FIFO order (durable first, then in memory).

        ``incident_id`` (when given) must name the active incident, so a stale approval releases nothing. Policy
        (positive evidence, operator confirmation) belongs to the caller; this only performs the transition.
        """

        with self._quarantine_lock:
            with self._lock:
                current = self._gpu_quarantine
                if current is None or (
                    incident_id is not None and current.get("incident_id") != incident_id
                ):
                    return False
            try:
                self._repository.set_setting(GPU_QUARANTINE_SETTING, None)
            except Exception:  # noqa: BLE001 - a durable record that cannot be cleared must not be half-released
                if current.get("persisted") is not False:
                    logger.exception(
                        "GPU quarantine %s could not be durably released",
                        current.get("incident_id"),
                    )
                    return False
                # The apply never became durable, so no record exists to clear: the in-memory flag stays releasable.
                logger.warning(
                    "GPU quarantine %s was never persisted; releasing in memory",
                    current.get("incident_id"),
                )
            with self._lock:
                self._gpu_quarantine = None
        self._notify_state_listeners()
        return True

    def gpu_quarantine_info(self) -> dict[str, Any] | None:
        with self._lock:
            return copy.deepcopy(self._gpu_quarantine) if self._gpu_quarantine is not None else None

    def is_gpu_quarantined(self) -> bool:
        with self._lock:
            return self._gpu_quarantine is not None

    # -- idle batches: held batches and the phone-confirm gate (IDLE-GPU-100 IG-1) -------------------------------------

    def hold_batch(self, token: str) -> bool:
        """Hold every QUEUED job of one batch (``BatchKey.to_token()``) in place; durable first, then in memory.

        Returns whether the hold was newly applied. The running job is not touched. Survives a restart.
        """

        token = clean_token(token)
        with self._batch_hold_lock:
            with self._lock:
                if token in self._held_batches:
                    return False
                updated = self._held_batches | {token}
            self._repository.set_setting(HELD_BATCHES_SETTING, sorted_tokens(updated))
            with self._transition_lock, self._lock:
                self._held_batches = updated
        self._notify_state_listeners()
        return True

    def release_batch(self, token: str) -> bool:
        """Make a held batch claimable again in its original place (durable first, then in memory)."""

        token = clean_token(token)
        with self._batch_hold_lock:
            with self._lock:
                if token not in self._held_batches:
                    return False
                updated = self._held_batches - {token}
            self._repository.set_setting(HELD_BATCHES_SETTING, sorted_tokens(updated))
            with self._lock:
                self._held_batches = updated
        self._notify_state_listeners()
        return True

    def held_batches(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._held_batches))

    def begin_priority_admission(
        self, token: str, *, bound_s: float = PRIORITY_ADMISSION_BOUND_S
    ) -> None:
        """A confirmed phone request is being compiled and admitted: ``LOW`` jobs wait, for at most 30 s.

        Applied under the claim lock, so no ``LOW`` claim already deciding slips past it. Never persisted.
        """

        token = clean_token(token)
        with self._transition_lock, self._lock:
            self._priority_admission.begin(token, bound_s)

    def end_priority_admission(self, token: str) -> bool:
        with self._lock:
            ended = self._priority_admission.end(clean_token(token))
        if ended:
            self._notify_state_listeners()
        return ended

    @contextmanager
    def priority_admission(self, token: str) -> Iterator[None]:
        """``begin_priority_admission`` for the length of a block; always ended, even when the block raises."""

        self.begin_priority_admission(token)
        try:
            yield
        finally:
            self.end_priority_admission(token)

    def priority_admission_info(self) -> dict[str, float]:
        with self._lock:
            return self._priority_admission.info()

    def _batch_token_locked(self, job: Job) -> str | None:
        if job.job_id not in self._batch_tokens:
            self._batch_tokens[job.job_id] = batch_token_of(job)
        return self._batch_tokens[job.job_id]

    def _held_by_batch_locked(self, job: Job) -> bool:
        # No held batch (today's queue): no snapshot is read and nothing changes.
        return bool(self._held_batches) and self._batch_token_locked(job) in self._held_batches

    def _held_only_by_webui_locked(self, job: Job) -> bool:
        """Held by the WebUI (or startup) hold and nothing else: a transient hold a ``LOW`` job must not overtake."""

        return (
            self._held_by_webui_locked(job)
            and self._update_hold is None
            and not self._held_by_admission_locked(job)
            and not self._held_by_gpu_loss_locked(job)
            and not self._held_by_batch_locked(job)
        )

    def _low_deferral_locked(self, queued: Iterable[Job]) -> str | None:
        """Why unheld ``LOW`` jobs must wait now (section 3), or ``None``. Never touches a job."""

        if self._priority_admission.live():
            return DEFER_PHONE_CONFIRM
        if self._webui_hold is not None and any(
            not is_low(job) and self._held_only_by_webui_locked(job) for job in queued
        ):
            return DEFER_HELD_HIGHER
        return None

    def _assessment_locked(self, job: Job) -> DependencyAssessment:
        assessment = self._dependency_cache.get(job.job_id)
        if assessment is None:
            assessment = classify_job(job)
            self._dependency_cache[job.job_id] = assessment
        return assessment

    def _held_by_webui_locked(self, job: Job) -> bool:
        return self._webui_hold is not None and self._assessment_locked(job).held_by_webui_outage

    def _held_by_gpu_loss_locked(self, job: Job) -> bool:
        return self._gpu_quarantine is not None and self._assessment_locked(job).held_by_gpu_loss

    def _held_by_admission_locked(self, job: Job) -> bool:
        hold = self._admission_hold
        if hold is None:
            return False
        return not hold["webui_only"] or self._assessment_locked(job).held_by_webui_outage

    def _is_held_locked(self, job: Job) -> bool:
        return (
            self._update_hold is not None
            or self._held_by_admission_locked(job)
            or self._held_by_gpu_loss_locked(job)
            or self._held_by_webui_locked(job)
            or self._held_by_batch_locked(job)
        )

    def is_job_held(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            return bool(job is not None and self._is_held_locked(job))

    def is_job_held_by_webui(self, job_id: str) -> bool:
        """Held by the WebUI outage hold specifically (projections must not blame the WebUI for a GPU hold)."""

        with self._lock:
            job = self._jobs.get(job_id)
            return bool(job is not None and self._held_by_webui_locked(job))

    def is_job_held_by_gpu_loss(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            return bool(job is not None and self._held_by_gpu_loss_locked(job))

    def dispatch_summary(self) -> dict[str, Any]:
        """Deterministic counts of QUEUED work by dispatch eligibility (projection only)."""

        with self._lock:
            queued = [job for job in self._jobs.values() if job.status == JobStatus.QUEUED]
            held = [job for job in queued if self._is_held_locked(job)]
            deferral = self._low_deferral_locked(queued)
            deferred = (
                sum(1 for job in queued if is_low(job) and not self._is_held_locked(job))
                if deferral is not None
                else 0
            )
            return {
                "queued": len(queued),
                "held_webui": sum(1 for job in queued if self._held_by_webui_locked(job)),
                "held_gpu_loss": sum(1 for job in queued if self._held_by_gpu_loss_locked(job)),
                "held_update": len(queued) if self._update_hold is not None else 0,
                "held_admission": sum(1 for job in queued if self._held_by_admission_locked(job)),
                "admission_hold": dict(self._admission_hold)
                if self._admission_hold is not None
                else None,
                "held_batch": sum(1 for job in queued if self._held_by_batch_locked(job)),
                "held_batches": sorted(self._held_batches),
                # Unheld LOW jobs waiting behind a phone confirm or a higher job held only by the WebUI hold.
                "deferred_low": deferred,
                "deferred_low_reason": deferral if deferred else None,
                "held": len(held),
                "eligible": len(queued) - len(held) - deferred,
                "independent": sum(
                    1
                    for job in queued
                    if not self._assessment_locked(job).held_by_webui_outage
                    and not self._held_by_gpu_loss_locked(job)
                ),
                "unresolved": sum(
                    1
                    for job in held
                    if self._assessment_locked(job).dependency.value == "unresolved_dependency"
                ),
                # RUNNING work the WebUI hold does not govern: it was claimed atomically before the outage was
                # confirmed and keeps its lifecycle (requeue only on typed no-dispatch evidence, else FAILED).
                "running_webui": sum(
                    1
                    for job in self._jobs.values()
                    if job.status == JobStatus.RUNNING
                    and self._assessment_locked(job).held_by_webui_outage
                ),
                "hold": dict(self._webui_hold) if self._webui_hold is not None else None,
                "gpu_quarantine": (
                    copy.deepcopy(self._gpu_quarantine)
                    if self._gpu_quarantine is not None
                    else None
                ),
            }

    def _pop_next_eligible_locked(
        self,
    ) -> tuple[tuple[int, int, str], Job, list[tuple[int, int, str]]] | None:
        """Highest-priority, FIFO eligible QUEUED entry popped from the heap; held entries are set aside intact.

        IDLE-GPU-100 section 3: a ``LOW`` job is deferred while a phone confirm is in flight or while a higher job is
        held only by the WebUI (or startup) hold. The heap pops every higher job before any ``LOW`` one, so the second
        condition is known before the first ``LOW`` entry is reached. Today's queue has no ``LOW`` job: unchanged.
        """

        skipped: list[tuple[int, int, str]] = []
        defer_low = self._priority_admission.live()
        while self._queue:
            item = heapq.heappop(self._queue)
            job = self._jobs.get(item[2])
            if job is None or job.status != JobStatus.QUEUED:
                continue
            if self._is_held_locked(job):
                if not defer_low and not is_low(job) and self._held_only_by_webui_locked(job):
                    defer_low = True
                skipped.append(item)
                continue
            if defer_low and is_low(job):
                skipped.append(item)
                continue
            return item, job, skipped
        for item in skipped:
            heapq.heappush(self._queue, item)
        return None

    def peek_next_dispatch_candidate(self) -> Job | None:
        """The QUEUED job the next claim would take if no WebUI hold were in force (read-only; nothing is popped).

        Pause, the shutdown fence and the GPU quarantine still apply exactly as in ``claim_next_job``; only the
        WebUI hold is ignored, so the runtime layer can learn which workload is next in priority/FIFO order and
        prepare its runtime before the claim. It is an observation, never a claim: the atomic claim re-decides.
        """

        with self._lock:
            if self._paused or self._dispatch_fenced.is_set() or self._update_hold is not None:
                return None
            gated = self._priority_admission.live()
            for item in sorted(self._queue):
                job = self._jobs.get(item[2])
                if (
                    job is None
                    or job.status != JobStatus.QUEUED
                    or self._held_by_admission_locked(job)
                    or self._held_by_gpu_loss_locked(job)
                    or self._held_by_batch_locked(job)
                    or (gated and is_low(job))
                ):
                    continue
                return job
            return None

    def get_next_job(self) -> Job | None:
        """Pop the next eligible job (held jobs are skipped without losing their place)."""
        with self._transition_lock, self._lock:
            if self._paused or self._dispatch_fenced.is_set():
                return None
            found = self._pop_next_eligible_locked()
            if found is None:
                return None
            item, job, skipped = found
            for held in skipped:
                heapq.heappush(self._queue, held)
            self._claimed_counters[job.job_id] = item[1]
            return job

    def pause(self) -> None:
        self._repository.set_setting("queue_paused", True)
        with self._transition_lock, self._lock:
            self._paused = True
        self._notify_state_listeners()

    def resume(self) -> None:
        self._repository.set_setting("queue_paused", False)
        with self._lock:
            self._paused = False
        self._notify_state_listeners()

    def is_paused(self) -> bool:
        with self._lock:
            return bool(self._paused)

    def pause_running_job(self) -> Job | None:
        self.pause()
        with self._lock:
            return next(
                (job for job in self._jobs.values() if job.status == JobStatus.RUNNING), None
            )

    def resume_running_job(self) -> Job | None:
        self.resume()
        with self._lock:
            return next(
                (job for job in self._jobs.values() if job.status == JobStatus.RUNNING), None
            )

    def cancel_running_job(
        self,
        *,
        return_to_queue: bool = False,
        job_id: str | None = None,
        assessment: FailureAssessment | None = None,
    ) -> Job | None:
        """Stop the RUNNING job (``job_id``, or the one running job) for the operator.

        With ``return_to_queue`` the job goes back to QUEUED (at the back) only when ``assessment`` is positive
        evidence that no part of it was dispatched (``FailureAssessment.safe_to_requeue``) *and* it recorded no
        progress. Otherwise the request is refused: the job is CANCELLED, never requeued, and carries the
        operator-action-required envelope of ``dispatch_evidence.refusal_envelope``. Returns the settled job, or
        ``None`` when nothing was RUNNING or the job moved on first (nothing is changed then).
        """

        with self._repository.defer_emissions(), self._transition_lock:
            with self._lock:
                job = self._running_locked(job_id)
            if job is None:
                return None
            try:
                verdict = withhold_requeue_after_progress(assessment or NO_EVIDENCE, job)
                if return_to_queue and verdict.safe_to_requeue:
                    self._commit_return(job, "return_to_queue", counter=None)
                else:
                    self._commit_cancel(job, refused=verdict if return_to_queue else None)
            except JobStatusChanged:
                return None  # it finished or was cancelled first: nothing to return
        self._notify_status(job, job.status)
        self._notify_state_listeners()
        return job

    def return_undispatched_to_queue(
        self, job_id: str, *, reason: str, assessment: FailureAssessment
    ) -> Job | None:
        """Restore a RUNNING job to QUEUED with its original identity and position.

        Only the outage coordinator's decision reaches this, and the queue re-checks it under its own lock against the
        live job: ``assessment`` must be positive evidence that no part of the job was dispatched, and a job that has
        since recorded a stage checkpoint or output is never returned. Durable queue order is untouched by the
        transition, and the heap entry keeps its original counter. ``None`` means nothing was changed.
        """

        with self._repository.defer_emissions(), self._transition_lock:
            with self._lock:
                job = self._running_locked(job_id)
                counter = self._claimed_counters.get(job_id)
            if job is None or not withhold_requeue_after_progress(assessment, job).safe_to_requeue:
                return None
            try:
                self._commit_return(job, "outage_requeue_undispatched", counter=counter)
            except JobStatusChanged:
                return None  # the job moved on while the outage coordinator decided
        self._notify_status(job, JobStatus.QUEUED)
        self._notify_state_listeners()
        return job

    def requeue_for_app_close(self, job_id: str) -> Job | None:
        """Put a RUNNING job the application close interrupted back at the front of the queue.

        Owner decision 2026-11-27 ("Re-queue on restart"), for a normal close only: the same identity and NJR go back
        to QUEUED in one transaction and run again on the next start. Its unfinished result and stage checkpoints are
        dropped, so the job runs whole. Idempotent: ``None`` (nothing changed) once the job is no longer RUNNING, so
        an operator Cancel that committed first stays final.
        """

        with self._repository.defer_emissions(), self._transition_lock:
            with self._lock:
                job = self._running_locked(job_id)
                if job is None:
                    return None
                front = min((counter for _p, counter, _j in self._queue), default=self._counter) - 1
                as_running = self._candidate(job)
                candidate = self._candidate(
                    job,
                    progress=0.0,
                    eta_seconds=None,
                    error_message=None,
                    error_envelope=None,
                    result=None,
                )
            candidate.execution_metadata.last_control_action = APP_CLOSE_REQUEUE_CONTROL_ACTION
            candidate.execution_metadata.return_to_queue_count += 1
            candidate.execution_metadata.stage_checkpoints = []
            try:
                self._commit_transition(
                    job,
                    candidate,
                    JobStatus.QUEUED,
                    counter=front,
                    adopt_checkpoints=True,
                    expected_status=JobStatus.RUNNING,
                    to_queue_front=True,
                )
            except JobStatusChanged:
                return None
            self._requeued_on_close = as_running
        logger.info(
            "QUEUE_JOB_REQUEUED_ON_CLOSE | %s was interrupted and will run again on the next start",
            job_id,
        )
        self._notify_status(job, JobStatus.QUEUED)
        self._notify_state_listeners()
        return job

    def mark_running(self, job_id: str) -> Job | None:
        """Move a job to RUNNING; ``None`` when unknown or when the dispatch fence refuses a QUEUED job."""
        return self._update_status(job_id, JobStatus.RUNNING)

    def mark_completed(self, job_id: str, result: dict | None = None) -> None:
        self._update_status(job_id, JobStatus.COMPLETED, result=result)

    def mark_failed(self, job_id: str, error_message: str, result: dict | None = None) -> None:
        self._update_status(job_id, JobStatus.FAILED, error_message, result=result)

    def mark_cancelled(self, job_id: str, reason: str | None = None) -> Job | None:
        return self._update_status(job_id, JobStatus.CANCELLED, reason or "cancelled")

    def publish_result(
        self,
        job_id: str,
        *,
        status: JobStatus,
        result: dict[str, Any],
        stage_checkpoints: list[StageCheckpoint],
        error_message: str | None = None,
    ) -> Job | None:
        """Publish a terminal runner result only while the job still owns RUNNING."""
        if status not in {JobStatus.COMPLETED, JobStatus.FAILED}:
            raise ValueError("Runner results may only publish completed or failed status")
        return self._update_status(
            job_id,
            status,
            error_message,
            result=result,
            stage_checkpoints=stage_checkpoints,
            require_running=True,
        )

    def list_jobs(self, status_filter: JobStatus | None = None) -> list[Job]:
        with self._lock:
            if status_filter is None:
                return list(self._jobs.values())
            return [job for job in self._jobs.values() if job.status == status_filter]

    def list_active_jobs_ordered(self) -> list[Job]:
        """Return running + queued jobs in display order.

        Running jobs appear first, followed by queued jobs in actual queue order.
        """
        with self._lock:
            running_jobs = [job for job in self._jobs.values() if job.status == JobStatus.RUNNING]
            queued_jobs = [
                self._jobs[jid]
                for _, _, jid in self._get_ordered_queued_jobs()
                if jid in self._jobs
            ]
            return running_jobs + queued_jobs

    def get_job(self, job_id: str) -> Job | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                return job
            finalized = self._finalized_jobs.get(job_id)
        return finalized or self._repository.get_job_model(job_id)

    # -- the transition protocol ---------------------------------------------------------------------------------
    # Every lifecycle change follows one protocol, under ``_transition_lock`` (always entered inside
    # ``defer_emissions`` so the repository's observers run only after the locks are released):
    #   1. decide under ``_lock`` and prepare a *candidate*: a private copy of the live job that carries the intended
    #      change. Nothing live, nothing in the heap and nothing the repository holds is touched while preparing it.
    #   2. release ``_lock`` and commit the candidate with the repository's guarded transition. That UPDATE is the
    #      durable linearization point: if it raises, nothing was written and nothing live was edited. Readers of the
    #      projection meanwhile see the state from before the transition, never a half-applied one.
    #   3. project the committed row onto the live job and the runnable heap, under ``_lock`` again.
    # Every other writer holds ``_transition_lock`` too, so nothing a decision read can change before its projection
    # (an admission only adds new jobs). A failure in step 3 does not undo step 2. The live job and the heap are
    # re-derived from the committed row (``_reconcile``), never "rolled back".

    @staticmethod
    def _candidate(job: Job, **changes: Any) -> Job:
        """A private copy of ``job`` (its execution metadata copied, not shared) carrying ``changes``."""

        candidate = copy.copy(job)
        candidate.execution_metadata = copy.deepcopy(job.execution_metadata)
        for name, value in changes.items():
            setattr(candidate, name, value)
        return candidate

    def _running_locked(self, job_id: str | None) -> Job | None:
        if job_id is not None:
            job = self._jobs.get(job_id)
            return job if job is not None and job.status == JobStatus.RUNNING else None
        return next((job for job in self._jobs.values() if job.status == JobStatus.RUNNING), None)

    def _commit_transition(
        self,
        job: Job,
        candidate: Job,
        status: JobStatus,
        *,
        counter: int | None = None,
        adopt_checkpoints: bool = False,
        **fields: Any,
    ) -> None:
        """Commit ``candidate`` and project the committed row onto ``job``.

        The caller holds ``_transition_lock`` and must NOT hold ``_lock``: the commit waits on SQLite and the disk,
        and only the projection step takes ``_lock``.
        """

        try:
            persisted = self._repository.transition_job(candidate, status, **fields)
        except (JobStatusChanged, InvalidLifecycleTransition):
            raise  # the guard refused it: nothing was committed and nothing live was touched
        except Exception:
            # Anything else may have happened after COMMIT. Only the durable row can say.
            recovered = self._committed_row(job, status)
            if recovered is None:
                raise
            logger.exception(
                "%s: %s was committed although the repository reported a failure",
                job.job_id,
                status.value,
            )
            persisted = recovered
        try:
            with self._lock:
                self._project_locked(
                    job, persisted, counter=counter, adopt_checkpoints=adopt_checkpoints
                )
        except Exception:
            logger.exception(
                "Projecting the committed %s of %s failed; reconciling from the row",
                status.value,
                job.job_id,
            )
            self._reconcile(job, counter=counter, adopt_checkpoints=adopt_checkpoints)

    def _committed_row(self, job: Job, status: JobStatus) -> Job | None:
        """The durable row, but only when it shows that the transition to ``status`` did commit."""

        try:
            row = self._repository.get_job_model(job.job_id)
        except Exception:  # noqa: BLE001 - nothing can be established; the caller re-raises the original failure
            logger.exception("Cannot read %s to learn whether its transition committed", job.job_id)
            return None
        return (
            row if row is not None and row.status is status and job.status is not status else None
        )

    def _project_locked(
        self,
        job: Job,
        persisted: Job,
        *,
        counter: int | None = None,
        adopt_checkpoints: bool = False,
    ) -> None:
        """Make the live job and the heap show the committed row (``persisted``). The caller holds ``_lock``."""

        self._copy_persisted_state(job, persisted, adopt_checkpoints=adopt_checkpoints)
        if persisted.status is not JobStatus.RUNNING:
            self._progress_written_at.pop(job.job_id, None)
        if persisted.status is JobStatus.RUNNING and counter is not None:
            # A claim decides without popping (readers keep seeing the job QUEUED until this projection), so its
            # entry leaves the heap only now, together with the status change.
            self._discard_entries_locked(job.job_id)
        if persisted.status in self._FINAL_STATUSES:
            # PR-MEMORY-001: bounded finalized jobs; the terminal job leaves the runnable projection.
            self._add_finalized_job(job.job_id, job)
            self._prune_job(job.job_id)
            return
        self._jobs[job.job_id] = job
        if persisted.status == JobStatus.QUEUED:
            if counter is None:
                self._counter += 1
                counter = self._counter
            self._discard_entries_locked(job.job_id)
            heapq.heappush(self._queue, (-int(job.priority), counter, job.job_id))
        elif counter is not None:
            self._claimed_counters[job.job_id] = counter  # a claim: its entry was already popped
        else:
            self._discard_entries_locked(job.job_id)

    def _reconcile(
        self, job: Job, *, counter: int | None = None, adopt_checkpoints: bool = False
    ) -> None:
        """Re-derive the live job and the heap from the committed row after a projection failure.

        ``counter`` and ``adopt_checkpoints`` are what the failed projection would have applied: a claim keeps
        its heap counter, and the checkpoints of the live job are replaced only by a transition that published
        them (a concurrent writer's not-yet-persisted checkpoint list is never overwritten by an older row).
        The caller holds ``_transition_lock``, not ``_lock``: the row is read first, then projected under ``_lock``.
        """

        try:
            row = self._repository.get_job_model(job.job_id)
            if row is not None:
                with self._lock:
                    self._discard_entries_locked(
                        job.job_id
                    )  # a QUEUED row re-enters the heap below
                    if counter is None:
                        counter = self._claimed_counters.get(job.job_id)
                    self._project_locked(
                        job, row, counter=counter, adopt_checkpoints=adopt_checkpoints
                    )
        except Exception:  # noqa: BLE001 - the row is authoritative; restart recovery re-derives everything
            logger.exception("Reconciling %s from its committed row failed", job.job_id)

    def _discard_entries_locked(self, job_id: str) -> None:
        kept = [item for item in self._queue if item[2] != job_id]
        if len(kept) != len(self._queue):
            heapq.heapify(kept)
            self._queue = kept

    def _commit_return(self, job: Job, action: str, *, counter: int | None) -> None:
        candidate = self._candidate(
            job,
            progress=0.0,
            eta_seconds=None,
            error_message=None,
            error_envelope=None,
            result=None,
        )
        candidate.execution_metadata.last_control_action = action
        candidate.execution_metadata.return_to_queue_count += 1
        self._commit_transition(
            job, candidate, JobStatus.QUEUED, expected_status=JobStatus.RUNNING, counter=counter
        )

    def _commit_cancel(self, job: Job, *, refused: FailureAssessment | None) -> None:
        candidate = self._candidate(job)
        if refused is None:
            candidate.execution_metadata.last_control_action = "cancelled"
            message = "cancelled"
        else:
            candidate.execution_metadata.last_control_action = RETURN_REFUSED_CONTROL_ACTION
            candidate.error_envelope = refusal_envelope(job.job_id, refused)
            message = REFUSAL_MESSAGE
        self._commit_transition(
            job,
            candidate,
            JobStatus.CANCELLED,
            error_message=message,
            expected_status=JobStatus.RUNNING,
        )

    def _update_status(
        self,
        job_id: str,
        status: JobStatus,
        error_message: str | None = None,
        result: dict | None = None,
        stage_checkpoints: list[StageCheckpoint] | None = None,
        require_running: bool = False,
        require_queued: bool = False,
    ) -> Job | None:
        with self._repository.defer_emissions(), self._transition_lock:
            with self._lock:
                job = self._jobs.get(job_id)
                if job is None or (require_running and job.status != JobStatus.RUNNING):
                    return None
                if require_queued and job.status != JobStatus.QUEUED:
                    return None
                if status is JobStatus.RUNNING and job.status is JobStatus.QUEUED:
                    if self._dispatch_fenced.is_set() or self._is_held_locked(job):
                        return None
                candidate = self._candidate(job)
            if stage_checkpoints is not None:
                candidate.execution_metadata.stage_checkpoints = list(stage_checkpoints)
            self._commit_transition(
                job,
                candidate,
                status,
                adopt_checkpoints=stage_checkpoints is not None,
                error_message=error_message,
                result=result,
                expected_status=(
                    JobStatus.QUEUED
                    if require_queued
                    else JobStatus.RUNNING
                    if require_running
                    else None
                ),
            )
        self._notify_status(job, status)
        self._notify_state_listeners()
        return job

    def cancel_if_queued(self, job_id: str, reason: str | None = None) -> QueuedCancelOutcome:
        """Cancel ``job_id`` only if it is still QUEUED at the moment of the transition.

        The in-memory check and the durable transition both run under the lock that makes
        ``claim_next_job``'s QUEUED -> RUNNING atomic, and the repository re-checks the durable status in
        the same transaction that writes CANCELLED. A job that a worker claimed first is therefore skipped,
        never cancelled: its generation, process and cancellation token are not touched. The ordinary
        status callbacks, persistence and heap cleanup of ``mark_cancelled`` apply to a job that is cancelled.
        """

        try:
            cancelled = self._update_status(
                job_id, JobStatus.CANCELLED, reason or "cancelled", require_queued=True
            )
        except JobStatusChanged as changed:
            return QueuedCancelOutcome(job_id, "skipped", changed.actual, "status changed")
        except Exception as exc:  # noqa: BLE001 - reported per job; the rest of a batch continues
            return QueuedCancelOutcome(job_id, "error", None, f"{type(exc).__name__}: {exc}")
        if cancelled is not None:
            return QueuedCancelOutcome(job_id, "cancelled", JobStatus.CANCELLED)
        with self._lock:
            live = self._jobs.get(job_id)
            observed = live.status if live is not None else None
        if observed is None:
            stored = self._repository.get_job(job_id)
            observed = stored.status if stored is not None else None
        if observed is None:
            detail = "unknown job"
        elif observed is JobStatus.QUEUED:
            detail = "queued but not in the runnable projection"
        else:
            detail = "status changed"
        return QueuedCancelOutcome(job_id, "skipped", observed, detail)

    def cancel_queued_jobs(
        self, job_ids: Iterable[str], *, reason: str | None = None
    ) -> list[QueuedCancelOutcome]:
        """Guarded queued-only cancel of exactly ``job_ids`` (no other job is considered), in order."""

        outcomes: list[QueuedCancelOutcome] = []
        with self.coalesce_state_notifications():
            for job_id in dict.fromkeys(job_ids):
                outcomes.append(self.cancel_if_queued(job_id, reason))
        return outcomes

    def claim_next_job(self) -> Job | None:
        """Atomically claim the next runnable job for the single-node worker."""
        claimed: Job | None = None
        with self._repository.defer_emissions(), self._transition_lock:
            with self._lock:
                if self._paused or self._dispatch_fenced.is_set():
                    return None
                found = self._pop_next_eligible_locked()
                if found is not None:
                    # Decide only: every popped entry goes straight back, so while the commit is in flight the
                    # projection still shows the job QUEUED in its place, and a failed commit leaves nothing to undo.
                    queue_item, job, skipped = found
                    for item in (queue_item, *skipped):
                        heapq.heappush(self._queue, item)
                    candidate = self._candidate(job)
            if found is not None:
                self._commit_transition(
                    job,
                    candidate,
                    JobStatus.RUNNING,
                    expected_status=JobStatus.QUEUED,
                    counter=queue_item[1],
                )
                claimed = job
        if claimed is not None:
            self._notify_status(claimed, JobStatus.RUNNING)
            self._notify_state_listeners()
        return claimed

    def _add_finalized_job(self, job_id: str, job: Job) -> None:
        """Add job to bounded finalized collection.

        PR-MEMORY-001: Maintains max 100 finalized jobs. When full, evicts oldest.
        Also clears job payload to free memory.
        """
        # Clear payload to free memory (PR-MEMORY-001)
        job.payload = None

        # Check if deque is full and will evict oldest
        if len(self._finalized_jobs_order) == self._finalized_jobs_order.maxlen:
            # Get the oldest job_id that will be evicted
            oldest_jid = self._finalized_jobs_order[0] if self._finalized_jobs_order else None
            if oldest_jid and oldest_jid in self._finalized_jobs:
                self._finalized_jobs.pop(oldest_jid, None)

        # Add new job (deque will auto-evict if at maxlen)
        self._finalized_jobs_order.append(job_id)
        self._finalized_jobs[job_id] = job

    @staticmethod
    def _copy_persisted_state(target: Job, source: Job, *, adopt_checkpoints: bool = False) -> None:
        """Copy the committed lifecycle columns onto the live job.

        Execution metadata is merged in place, never replaced: a transition owns the control action, the return
        count and (when it published them) the stage checkpoints, while external pids and retry attempts belong to
        concurrent writers and must not be overwritten by an older snapshot.
        """

        for name in (
            "status",
            "updated_at",
            "started_at",
            "completed_at",
            "progress",
            "eta_seconds",
            "worker_id",
            "error_message",
            "error_envelope",
            "result",
        ):
            setattr(target, name, getattr(source, name))
        live, committed = target.execution_metadata, source.execution_metadata
        live.last_control_action = committed.last_control_action
        live.return_to_queue_count = committed.return_to_queue_count
        if adopt_checkpoints:
            live.stage_checkpoints = list(committed.stage_checkpoints)

    def persist_runtime_state(self, job: Job) -> None:
        """Durably checkpoint mutable execution metadata for an active job.

        Serialized with every transition by the transition lock: a writer that edited the live metadata in place is
        either ahead of a transition's candidate or persists after the transition's projection, never in between.
        """
        with self._transition_lock:
            self._repository.persist_runtime_state(job)

    def record_progress(
        self, job_id: str, progress: float, eta_seconds: float | None
    ) -> Job | None:
        """Record a RUNNING job's progress (the high-water mark is kept) and ETA; ``None`` once it is not RUNNING.

        Serialized with every transition by the transition lock, and the SQL update is itself guarded on RUNNING, so
        a report that arrives after the job moved on cannot write onto its new state.

        Every report updates the live job; the row is written only when the job's last progress write is at least
        ``PROGRESS_WRITE_INTERVAL_S`` old, so most reports hold the transition lock for memory work only.
        """
        with self._transition_lock:
            with self._lock:
                job = self._jobs.get(job_id)
                if job is None or job.status != JobStatus.RUNNING:
                    return None
                reported = max(job.progress, float(progress))
                written_at = self._progress_written_at.get(job_id)
            eta = float(eta_seconds) if eta_seconds is not None else None
            now = time.monotonic()
            if written_at is None or now - written_at >= PROGRESS_WRITE_INTERVAL_S:
                if not self._repository.update_progress(job_id, reported, eta):
                    return None
                written_at = now
            with self._lock:
                job.progress, job.eta_seconds = reported, eta
                self._progress_written_at[job_id] = written_at
            return job

    def register_status_callback(self, callback: Callable[[Job, JobStatus], None]) -> None:
        """Allow observers to react to job status changes."""
        self._status_callbacks.append(callback)

    def _notify_status(self, job: Job, status: JobStatus) -> None:
        """Notify registered callbacks about status transitions."""
        for callback in list(self._status_callbacks):
            try:
                callback(job, status)
            except Exception:  # noqa: BLE001 - one bad listener must not stop the others
                logger.warning(
                    "Queue status listener %r raised for job %s (%s)",
                    callback,
                    getattr(job, "job_id", "?"),
                    getattr(status, "value", status),
                    exc_info=True,
                )

    # ------------------------------------------------------------------
    # PR-GUI-F2: Queue Manipulation Methods
    # ------------------------------------------------------------------
    # Each move derives a complete durable order from the projection, so it holds the
    # admission lock to avoid ordering around rows an admission has committed but not yet
    # projected.

    def move_up(self, job_id: str) -> bool:
        """Move a queued job up one position (higher priority).

        Args:
            job_id: The ID of the job to move.

        Returns:
            True if the job was moved, False if not found or already at top.
        """
        return self._move_adjacent(job_id, -1)

    def _move_adjacent(self, job_id: str, step: int) -> bool:
        """Swap a queued job with its neighbour ``step`` positions away (same priority only)."""

        with self._admission_lock, self._transition_lock:
            with self._lock:
                queued = self._get_ordered_queued_jobs()
                index = next((i for i, item in enumerate(queued) if item[2] == job_id), None)
                if index is None or not 0 <= index + step < len(queued):
                    return False  # unknown, or already at the top / bottom
                priority, counter, _jid = queued[index]
                other_priority, other_counter, other_jid = queued[index + step]
                if priority != other_priority:
                    return False
                candidate = list(queued)
                candidate[index], candidate[index + step] = (
                    candidate[index + step],
                    candidate[index],
                )
            self._repository.update_queue_order([item[2] for item in candidate])
            with self._lock:
                self._swap_queue_positions(job_id, other_jid, counter, other_counter)
        self._notify_state_listeners()
        return True

    def move_down(self, job_id: str) -> bool:
        """Move a queued job down one position (lower priority).

        Args:
            job_id: The ID of the job to move.

        Returns:
            True if the job was moved, False if not found or already at bottom.
        """
        return self._move_adjacent(job_id, 1)

    def move_to_front(self, job_id: str) -> bool:
        """Move a queued job to the front of the queue (highest priority within its priority level).

        Args:
            job_id: The ID of the job to move.

        Returns:
            True if the job was moved, False if not found or already at front.
        """
        return self._move_to_end(job_id, front=True)

    def move_to_back(self, job_id: str) -> bool:
        """Move a queued job to the back of the queue (lowest priority within its priority level).

        Args:
            job_id: The ID of the job to move.

        Returns:
            True if the job was moved, False if not found or already at back.
        """
        return self._move_to_end(job_id, front=False)

    def _move_to_end(self, job_id: str, *, front: bool) -> bool:
        """Move a queued job to the front or back of its priority level (durable order first, then the heap)."""

        with self._admission_lock, self._transition_lock:
            with self._lock:
                queued = self._get_ordered_queued_jobs()
                job_index = next((i for i, item in enumerate(queued) if item[2] == job_id), None)
                if job_index is None:
                    return False  # Job not found
                if job_index == (0 if front else len(queued) - 1):
                    return False  # Already at the front / back
                job_priority = queued[job_index][0]
                same_level = [
                    counter for priority, counter, _jid in queued if priority == job_priority
                ]
                # A counter lower than the first (or higher than the last) job of the same priority level.
                new_counter = min(same_level) - 1 if front else max(same_level) + 1
                candidate = [item for item in queued if item[2] != job_id]
                level = [index for index, item in enumerate(candidate) if item[0] == job_priority]
                if front:
                    insert_at = level[0] if level else 0
                else:
                    insert_at = (level[-1] if level else len(candidate) - 1) + 1
                candidate.insert(insert_at, queued[job_index])
            self._repository.update_queue_order([item[2] for item in candidate])
            # Update the in-memory projection after the durable order succeeds.
            with self._lock:
                self._queue = [
                    (priority, new_counter if jid == job_id else counter, jid)
                    for priority, counter, jid in self._queue
                ]
                heapq.heapify(self._queue)
        self._notify_state_listeners()
        return True

    def remove(self, job_id: str) -> Job | None:
        """Remove a job from the queue.

        Args:
            job_id: The ID of the job to remove.

        Returns:
            The removed Job, or None if not found.
        """
        with self._lock:
            live_job = self._jobs.get(job_id)
            if live_job is None or live_job.status == JobStatus.RUNNING:
                return None
        return self.mark_cancelled(job_id, "removed from queue")

    def remove_many(
        self, job_ids: Iterable[str], reason: str = "removed from queue"
    ) -> RemoveManyOutcome:
        """Remove many jobs as ``remove`` does each of them, but in one durable transaction.

        Every removed job gets the same CANCELLED row, history entry, status callback and heap cleanup a single
        ``remove`` gives it (``reason`` is its error message); only the cost is shared: one repository COMMIT, one
        pass over the heap and one coalesced state notification instead of one of each per job. RUNNING jobs are
        never touched: they are reported in ``running`` (they must be cancelled instead). The durable status is
        re-checked in the transaction, so a job the worker claimed after the decision is reported as ``running``
        rather than cancelled. Duplicate ids count once.
        """

        requested = list(dict.fromkeys(job_ids))
        removed: list[str] = []
        running: list[str] = []
        missing: list[str] = []
        errors: list[tuple[str, str]] = []
        if not requested:
            return RemoveManyOutcome()
        with self.coalesce_state_notifications():
            changed: list[Job] = []
            with self._repository.defer_emissions(), self._transition_lock:
                targets: list[tuple[Job, Job]] = []
                with self._lock:
                    for job_id in requested:
                        live = self._jobs.get(job_id)
                        if live is None:
                            missing.append(job_id)
                        elif live.status == JobStatus.RUNNING:
                            running.append(job_id)
                        else:
                            targets.append((live, self._candidate(live)))
                if targets:
                    expected = {live.job_id: live.status for live, _ in targets}
                    outcomes = []
                    # The guard is per row, so rows are grouped by the status they were decided in.
                    for status in dict.fromkeys(expected.values()):
                        group = [cand for live, cand in targets if expected[live.job_id] is status]
                        outcomes.extend(
                            self._repository.transition_jobs(
                                group,
                                JobStatus.CANCELLED,
                                error_message=reason,
                                expected_status=status,
                            )
                        )
                    live_by_id = {live.job_id: live for live, _ in targets}
                    with self._lock:
                        for candidate, outcome in outcomes:
                            job_id = candidate.job_id
                            if isinstance(outcome, JobStatusChanged):
                                (
                                    running if outcome.actual is JobStatus.RUNNING else missing
                                ).append(job_id)
                            elif isinstance(outcome, Exception):
                                errors.append((job_id, f"{type(outcome).__name__}: {outcome}"))
                            else:
                                live = live_by_id[job_id]
                                self._copy_persisted_state(live, outcome)
                                self._add_finalized_job(job_id, live)
                                removed.append(job_id)
                                changed.append(live)
                        self._prune_jobs(removed)
            for job in changed:
                self._notify_status(job, JobStatus.CANCELLED)
            if changed:
                self._notify_state_listeners()
        return RemoveManyOutcome(tuple(removed), tuple(running), tuple(missing), tuple(errors))

    def clear(self) -> int:
        """Clear all queued jobs (not running or completed).

        Returns:
            The number of jobs removed.
        """
        with self._lock:
            queued_ids = [jid for jid, job in self._jobs.items() if job.status == JobStatus.QUEUED]
        return len(self.remove_many(queued_ids, "queue cleared").removed)

    def _get_ordered_queued_jobs(self) -> list[tuple[int, int, str]]:
        """Get queued jobs in priority order (internal, must hold lock)."""
        queued = []
        for priority, counter, jid in self._queue:
            job = self._jobs.get(jid)
            if job and job.status == JobStatus.QUEUED:
                queued.append((priority, counter, jid))
        # Sort by priority (higher first), then by counter (lower first)
        queued.sort(key=lambda x: (x[0], x[1]))
        return queued

    def _swap_queue_positions(
        self, job_id1: str, job_id2: str, counter1: int, counter2: int
    ) -> None:
        """Swap queue positions between two jobs (internal, must hold lock)."""
        # Swap counters to preserve priority ordering while reordering within priority.
        new_queue = []
        for priority, counter, jid in self._queue:
            if jid == job_id1:
                new_queue.append((priority, counter2, jid))
            elif jid == job_id2:
                new_queue.append((priority, counter1, jid))
            else:
                new_queue.append((priority, counter, jid))
        self._queue = new_queue
        heapq.heapify(self._queue)

    def _prune_jobs(self, job_ids: Iterable[str]) -> None:
        """``_prune_job`` for many terminal jobs with one pass over the heap (the caller holds ``_lock``)."""
        gone = set(job_ids)
        if not gone:
            return
        for job_id in gone:
            self._jobs.pop(job_id, None)
            self._dependency_cache.pop(job_id, None)
            self._batch_tokens.pop(job_id, None)
            self._claimed_counters.pop(job_id, None)
        self._queue = [entry for entry in self._queue if entry[2] not in gone]
        heapq.heapify(self._queue)

    def _prune_job(self, job_id: str) -> None:
        """Remove a terminal job from the queue heap."""
        self._jobs.pop(job_id, None)
        self._dependency_cache.pop(job_id, None)
        self._batch_tokens.pop(job_id, None)
        self._claimed_counters.pop(job_id, None)
        self._queue = [(p, c, jid) for (p, c, jid) in self._queue if jid != job_id]
        heapq.heapify(self._queue)

    def register_state_listener(self, callback: Callable[[], None]) -> None:
        """Register a listener for queue state changes."""
        if callback not in self._state_listeners:
            self._state_listeners.append(callback)

    def coalesce_state_notifications(self) -> _QueueStateNotificationBatch:
        return _QueueStateNotificationBatch(self)

    def is_coalescing_state_notifications(self) -> bool:
        """True while a ``coalesce_state_notifications`` batch is open (listeners run once, when it closes)."""
        with self._lock:
            return self._state_notifications_suppressed > 0

    def wake_worker(self) -> None:
        """Wake an idle runner (state changed, or the runner must re-check its stop condition)."""

        self._wake.set()

    def clear_wake(self) -> None:
        self._wake.clear()

    def wait_for_change(self, timeout: float) -> bool:
        """Block until queue state changes or ``timeout`` elapses.  Returns whether it was woken."""

        return self._wake.wait(max(0.0, timeout))

    def _notify_state_listeners(self) -> None:
        """Notify listeners that the queue state has changed."""
        self._wake.set()
        with self._lock:
            if self._state_notifications_suppressed > 0:
                self._state_notifications_pending = True
                return
            listeners = list(self._state_listeners)
        for listener in listeners:
            try:
                listener()
            except Exception:
                logger.warning(
                    "Queue state listener %r raised; the other listeners still run",
                    listener,
                    exc_info=True,
                )
                continue

    def restore_jobs(self, jobs: Iterable[Job]) -> None:
        """Submit recovered jobs through repository authority.

        Offline legacy recovery should normally use the migration tool; this
        method remains for callers that already hold valid NJR-backed jobs.
        """
        with self.coalesce_state_notifications():
            for job in jobs:
                job.status = JobStatus.QUEUED
                self.submit(job)


class _QueueStateNotificationBatch:
    def __init__(self, queue: JobQueue) -> None:
        self._queue = queue

    def __enter__(self) -> _QueueStateNotificationBatch:
        with self._queue._lock:
            self._queue._state_notifications_suppressed += 1
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        listeners: list[Callable[[], None]] = []
        with self._queue._lock:
            self._queue._state_notifications_suppressed = max(
                0,
                self._queue._state_notifications_suppressed - 1,
            )
            should_flush = (
                self._queue._state_notifications_suppressed == 0
                and self._queue._state_notifications_pending
            )
            if should_flush:
                self._queue._state_notifications_pending = False
                listeners = list(self._queue._state_listeners)
        for listener in listeners:
            try:
                listener()
            except Exception:
                logger.warning(
                    "Queue state listener %r raised; the other listeners still run",
                    listener,
                    exc_info=True,
                )
                continue
        return False
