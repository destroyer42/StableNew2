"""Admit received batches to the queue in windows, at ``LOW`` priority (IDLE-GPU-100 slice IG-3).

One ``tick`` is one pass: pick up new files, take the oldest batch with work left, plan it (once per batch and digest),
then admit its next records through ``JobService.submit_njrs`` until at most ``window`` of its jobs wait or run (OD-4:
a window of 10, topped up as they finish). Only one batch is active at a time; the next starts when the current one
has nothing left to admit and every job it queued has finished.

Restart reconciliation needs no state of its own: the job ids are deterministic, so a tick after a restart re-plans
the batch, finds the ids already in the repository and admits only the rest. A batch the owner holds is not topped up;
a batch whose plan raised warnings it did not accept waits as "needs your OK"; a batch whose model is missing is
refused (``model_missing``, nothing downloaded) if none of its jobs exist yet, and stalls otherwise.

The service runs off the Tk thread and never touches a backend: the queue's runner does the work.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from src.app.batch_inbox.pickup import InboxPickup
from src.app.batch_inbox.planning import (
    BatchPlan,
    IntentPlanner,
    PlannedJob,
    declared_warnings,
    inbox_job_id,
    plan_batch,
)
from src.app.batch_inbox.reasons import BatchRejected, RejectReason
from src.app.batch_inbox.store import (
    STATUS_NEEDS_OK,
    STATUS_RECEIVED,
    BatchRecord,
    InboxStore,
)
from src.controller.continue_clip import ContinueRefused
from src.controller.submission_policy_v26 import SubmissionPolicy
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.queue.batch_membership import BatchKey, BatchKind
from src.queue.job_model import JobPriority, JobStatus
from src.utils.thread_registry import get_thread_registry

logger = logging.getLogger(__name__)

#: OD-4: at most this many of a batch's jobs wait or run at once.
DEFAULT_WINDOW = 10
#: OD-4 (c): a job the existing estimates put over 20 minutes needs one owner tap, as a warning would (N1).
LONG_JOB_SECONDS = 20 * 60
LONG_JOB_WARNING = "long_job_over_20_min"
#: Per-user setting (``ConfigManager``) that turns the inbox service on. Off unless it is exactly ``True``.
SETTING_KEY = "batch_inbox_enabled"
#: Repository setting (beside ``queue_paused`` and the held batches): while ``True`` every inbox batch is held as the
#: service reaches it, so batches that arrive after "Hold all batches" start held (IG-4).
HOLD_ALL_SETTING = "hold_all_inbox_batches"
TERMINAL_STATUSES = frozenset({JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED})


@dataclass(frozen=True)
class TickResult:
    """What one pass did. ``state`` is one of ``idle``, ``admitted``, ``waiting``, ``held``, ``fenced``, ``done``,
    ``needs_ok``, ``rejected``, ``stalled`` or ``error``."""

    state: str
    batch_id: str | None = None
    admitted: tuple[str, ...] = ()
    detail: str = ""


def batch_token(batch_id: str) -> str:
    return BatchKey(BatchKind.INBOX, batch_id).to_token()


def _status_of(entry: Any) -> JobStatus | None:
    status = getattr(entry, "status", None)
    if isinstance(status, JobStatus):
        return status
    try:
        return JobStatus(str(getattr(status, "value", status)))
    except ValueError:
        return None


def is_reprocess(record: NormalizedJobRecord) -> bool:
    """An image record re-working sources: admitted through ``submit_reprocess_njrs`` as Reprocess admits it."""

    workload = getattr(getattr(record, "workload_kind", None), "value", "")
    return workload == "image" and bool(getattr(record, "input_image_paths", None))


def with_long_job_warnings(
    plan: BatchPlan,
    estimate: Callable[[NormalizedJobRecord], float | None] | None,
    allowed: Collection[str],
) -> BatchPlan:
    """OD-4 (c): add ``long_job_over_20_min`` to what the plan needs approved when an estimate says so."""

    if estimate is None or LONG_JOB_WARNING in allowed:
        return plan
    for job in plan.jobs:
        try:
            seconds = estimate(job.record)
        except Exception:  # noqa: BLE001 - an estimate is advice; a broken one never blocks a batch
            logger.debug("No estimate for inbox job %s", job.job_id, exc_info=True)
            continue
        if seconds is not None and seconds > LONG_JOB_SECONDS:
            return BatchPlan(
                batch_id=plan.batch_id,
                digest=plan.digest,
                jobs=plan.jobs,
                needs_ok=tuple(sorted({*plan.needs_ok, LONG_JOB_WARNING})),
                warnings=tuple(sorted({*plan.warnings, LONG_JOB_WARNING})),
            )
    return plan


class BatchInboxService:
    """The one admission path for inbox batches: ``JobService.submit_njrs`` (or Reprocess's wrapper of it)."""

    def __init__(
        self,
        store: InboxStore,
        job_service: Any,
        planners: Mapping[str, IntentPlanner],
        *,
        source_roots: Iterable[str | os.PathLike[str]],
        window: int = DEFAULT_WINDOW,
        estimate: Callable[[NormalizedJobRecord], float | None] | None = None,
        submit_reprocess: Callable[..., Any] | None = None,
        on_done: Callable[[Any, Sequence[str]], Any] | None = None,
        on_pass: Callable[[], Any] | None = None,
    ) -> None:
        if window < 1:
            raise ValueError("the admission window is at least one job")
        self.store = store
        self.source_roots = tuple(source_roots)
        self.pickup = InboxPickup(store, source_roots=self.source_roots)
        self._jobs = job_service
        self._planners = dict(planners)
        self._window = window
        self._estimate = estimate
        self._submit_reprocess = submit_reprocess
        #: IG-5: called once with the batch file and its job ids as the batch finishes (the To Rate sitting).
        self._on_done = on_done
        #: IG-7: called on every pass, to hand over the outcome of a batch rated since the last one.
        self._on_pass = on_pass
        self._policy = SubmissionPolicy(priority=JobPriority.LOW)
        self._plans: dict[tuple[str, str, tuple[str, ...]], BatchPlan] = {}
        #: Job ids of each batch this process has planned, for the Queue panel's counts (read-only elsewhere).
        self._job_ids: dict[str, tuple[str, ...]] = {}
        self._lock = threading.Lock()

    # -- one pass --------------------------------------------------------------------------------

    def tick(self) -> TickResult:
        with self._lock:
            if self._on_pass is not None:
                try:
                    self._on_pass()
                except (OSError, RuntimeError, ValueError):
                    logger.warning("Batch outcomes could not be handed over", exc_info=True)
            try:
                self.pickup.scan()
            except OSError:
                logger.warning("The batch inbox could not be scanned this pass", exc_info=True)
            try:
                records, _unreadable = self.store.records()
            except OSError:
                logger.warning("The batch inbox state could not be read", exc_info=True)
                return TickResult("error", detail="state unreadable")
            record = next((item for item in records if item.status == STATUS_RECEIVED), None)
            if record is None:
                return TickResult("idle")
            try:
                return self._advance(record)
            except BatchRejected as rejection:
                return self._refuse(record, rejection)

    def _advance(self, record: BatchRecord) -> TickResult:
        batch_id = record.batch_id
        plan = self._plan(record)
        self._job_ids[batch_id] = plan.job_ids
        if plan.needs_ok:
            if self._existing(plan.job_ids):
                # Planned and partly queued before (an older build, or approvals cleared): the rest waits.
                self.store.stall(batch_id, "needs your OK: " + ", ".join(plan.needs_ok))
                return TickResult("stalled", batch_id, detail=", ".join(plan.needs_ok))
            self.store.needs_ok(batch_id, plan.needs_ok)
            return TickResult("needs_ok", batch_id, detail=", ".join(plan.needs_ok))
        existing = self._existing(plan.job_ids)
        statuses = {job_id: _status_of(entry) for job_id, entry in existing.items()}
        pending = [job for job in plan.jobs if job.job_id not in existing]
        if not pending:
            if all(status in TERMINAL_STATUSES for status in statuses.values()):
                self._finished(record, plan.job_ids)
                self.store.mark_done(batch_id)
                return TickResult("done", batch_id)
            return TickResult("waiting", batch_id)
        token = batch_token(batch_id)
        if self.hold_all_enabled():
            self._hold(token)
        if token in self._held():
            return TickResult("held", batch_id)
        active = sum(1 for status in statuses.values() if status not in TERMINAL_STATUSES)
        room = self._window - active
        if room <= 0:
            return TickResult("waiting", batch_id)
        if self._fenced():
            return TickResult("fenced", batch_id)
        admitted = self._admit(pending[:room])
        return TickResult("admitted", batch_id, admitted=admitted)

    def _finished(self, record: BatchRecord, job_ids: Sequence[str]) -> None:
        """Tell the finish hook before the batch file moves to ``done``; its failure never keeps a batch from finishing."""

        if self._on_done is None:
            return
        try:
            batch = self.store.load_batch(record.batch_id, source_roots=self.source_roots)
            self._on_done(batch, tuple(job_ids))
        except Exception:  # noqa: BLE001 - the sitting is a convenience; a batch still finishes without it
            logger.warning("Inbox batch %s: its finish hook failed", record.batch_id, exc_info=True)

    def _plan(self, record: BatchRecord) -> BatchPlan:
        key = (record.batch_id, record.digest, record.approved_warnings)
        cached = self._plans.get(key)
        if cached is not None:
            return cached
        batch = self.store.load_batch(record.batch_id, source_roots=self.source_roots)
        plan = plan_batch(batch, self._planners, approved=record.approved_warnings)
        allowed = declared_warnings(batch) | frozenset(record.approved_warnings)
        plan = with_long_job_warnings(plan, self._estimate, allowed)
        self._plans = {key: plan}  # one active batch: keep only its plan
        return plan

    def _refuse(self, record: BatchRecord, rejection: BatchRejected) -> TickResult:
        batch_id = record.batch_id
        self._plans.clear()
        if rejection.reason is RejectReason.STATE_RECORD_UNREADABLE:
            logger.warning("Inbox batch %s: %s", batch_id, rejection.detail)
            return TickResult("error", batch_id, detail=rejection.detail)
        partial = self._partial_ids(record)
        if partial:
            self.store.stall(batch_id, f"{rejection.reason.value}: {rejection.detail}")
            return TickResult("stalled", batch_id, detail=rejection.detail)
        self.store.reject_accepted(batch_id, rejection)
        logger.info("Inbox batch %s refused: %s %s", batch_id, rejection.reason, rejection.detail)
        return TickResult(
            "rejected", batch_id, detail=f"{rejection.reason.value}: {rejection.detail}"
        )

    def _partial_ids(self, record: BatchRecord) -> dict[str, Any]:
        """Whether any job of the batch is queued. Windows admit in plan order, so the first job is always first."""

        return self._existing([inbox_job_id(record.batch_id, record.digest, 0, 0)])

    # -- the queue -------------------------------------------------------------------------------

    def _existing(self, job_ids: Sequence[str]) -> dict[str, Any]:
        if not job_ids:
            return {}
        repository = getattr(self._jobs, "history_store", None)
        if repository is None:
            raise RuntimeError("the job service has no repository to look batch jobs up in")
        return dict(repository.get_job_entries(list(job_ids)))

    def _held(self) -> frozenset[str]:
        """Fails open, as the queue's own reading of the setting does: an unreadable hold holds nothing."""

        try:
            return frozenset(str(token) for token in self._jobs.queue.held_batches())
        except Exception:  # noqa: BLE001 - a damaged hold set never stops the service
            logger.warning("Held batches are unreadable; none is treated as held", exc_info=True)
            return frozenset()

    def _hold(self, token: str) -> None:
        try:
            self._jobs.queue.hold_batch(token)
        except Exception:  # noqa: BLE001 - a hold that cannot be saved is retried next pass
            logger.warning("Inbox batch %s could not be held", token, exc_info=True)

    def hold_all_enabled(self) -> bool:
        """The persisted "Hold all batches" switch; an unreadable setting reads as off, like the held set."""

        try:
            return self._jobs.history_store.get_setting(HOLD_ALL_SETTING, False) is True
        except Exception:  # noqa: BLE001 - a damaged switch never stops the service
            logger.warning(
                "The hold-all switch is unreadable; batches are not held from it", exc_info=True
            )
            return False

    def job_ids_of(self, batch_id: str) -> tuple[str, ...] | None:
        """The job ids of a batch this process has planned (a restart plans the active batch again), else ``None``."""

        return self._job_ids.get(batch_id)

    # -- owner commands (IG-4): the Queue panel's Cancel and OK, through the same lock as a pass --------

    def cancel_batch(self, batch_id: str) -> tuple[int, int]:
        """Cancel one batch: stop admitting it, then remove its waiting jobs. Returns ``(removed, still_running)``.

        The record is marked first and under the pass lock, so no pass admits another job meanwhile. The running job
        continues (the owner stops it separately); a held batch is released, so no stale hold stays behind.
        """

        from src.controller.job_service_queue_batch import remove_queued_jobs
        from src.queue.idle_batch_eligibility import batch_token_of

        token = batch_token(batch_id)
        with self._lock:
            self.store.cancel(batch_id)
            self._plans.clear()
            waiting = [
                job.job_id
                for job in self._jobs.queue.list_jobs(JobStatus.QUEUED)
                if batch_token_of(job) == token
            ]
            running = [
                job
                for job in self._jobs.queue.list_jobs(JobStatus.RUNNING)
                if batch_token_of(job) == token
            ]
            outcome = (
                remove_queued_jobs(self._jobs, waiting, "inbox batch cancelled")
                if waiting
                else None
            )
            try:
                self._jobs.queue.release_batch(token)
            except Exception:  # noqa: BLE001 - the batch is cancelled either way
                logger.warning(
                    "The hold of cancelled batch %s could not be cleared", batch_id, exc_info=True
                )
        removed = len(outcome.removed) if outcome is not None else 0
        still = len(running) + (len(outcome.running) if outcome is not None else 0)
        return removed, still

    def approve_batch(self, batch_id: str) -> bool:
        """The owner's one tap for a batch that "needs your OK": its own warnings are accepted and it is planned again.

        Returns whether the batch was waiting for that tap. The warnings are the ones the last plan raised.
        """

        with self._lock:
            record = self.store.record(batch_id)
            if record is None or record.status != STATUS_NEEDS_OK:
                return False
            codes = tuple(code.strip() for code in record.detail.split(",") if code.strip())
            self.store.approve_warnings(batch_id, codes)
            self._plans.clear()
        return True

    def _fenced(self) -> bool:
        try:
            return bool(self._jobs.queue.is_dispatch_fenced())
        except Exception:  # noqa: BLE001 - unknown means do not admit
            return True

    def _admit(self, jobs: Sequence[PlannedJob]) -> tuple[str, ...]:
        """Submit ``jobs`` in plan order. An exception after the native commit is checked against the repository."""

        admitted: list[str] = []
        for group in _groups(jobs):
            records = [job.record for job in group]
            ids = [job.job_id for job in group]
            try:
                commit = group[0].commit
                if commit is not None:
                    commit(lambda built: self._jobs.submit_njrs(built, self._policy))
                elif is_reprocess(records[0]):
                    self._reprocess_submit(records)
                else:
                    self._jobs.submit_njrs(records, self._policy)
            except (BatchRejected, ContinueRefused) as exc:
                if self._existing(ids):
                    raise  # never expected: a continuation is one job, admitted last
                index = group[0].intent_index
                if isinstance(exc, BatchRejected):
                    raise
                raise BatchRejected(
                    RejectReason.PLANNING_FAILED, str(exc), intent_index=index
                ) from exc
            except Exception:  # noqa: BLE001 - an exception can arrive after the native commit
                found = self._existing(ids)
                admitted.extend(job_id for job_id in ids if job_id in found)
                if len(found) == len(ids):
                    logger.exception(
                        "Inbox jobs were admitted but their submission reported an error"
                    )
                    continue
                logger.exception("Inbox admission failed; the batch is retried next pass")
                break
            admitted.extend(ids)
        return tuple(admitted)

    def _reprocess_submit(self, records: list[NormalizedJobRecord]) -> None:
        from src.controller.reprocess_admission import submit_reprocess_njrs
        from src.pipeline.policy_warnings import SURFACE_BATCH_INBOX

        submit = self._submit_reprocess or submit_reprocess_njrs
        submit(self._jobs, records, surface=SURFACE_BATCH_INBOX, policy=self._policy)

    # -- the background loop ---------------------------------------------------------------------

    def start(self, *, interval_s: float = 15.0) -> threading.Event:
        """Tick on a tracked thread every ``interval_s`` until the returned event is set or the app shuts down."""

        stop = threading.Event()
        registry = get_thread_registry()
        remove_listener = registry.add_shutdown_listener(stop.set)

        def loop() -> None:
            try:
                while not stop.wait(interval_s):
                    try:
                        self.tick()
                    except Exception:  # noqa: BLE001 - one bad pass never ends the service
                        logger.exception("The batch inbox pass failed")
            finally:
                remove_listener()

        try:
            registry.spawn(
                target=loop, name="batch-inbox", purpose="Idle-batch inbox admission (IG-3)"
            )
        except RuntimeError:  # the app is already shutting down: nothing to admit
            remove_listener()
            stop.set()
        return stop


def _groups(jobs: Sequence[PlannedJob]) -> list[list[PlannedJob]]:
    """Consecutive runs of jobs that share one admission call (plain or Reprocess)."""

    groups: list[list[PlannedJob]] = []
    for job in jobs:
        alone = job.commit is not None or (bool(groups) and groups[-1][0].commit is not None)
        if groups and not alone and is_reprocess(groups[-1][0].record) == is_reprocess(job.record):
            groups[-1].append(job)
        else:
            groups.append([job])
    return groups


__all__ = [
    "DEFAULT_WINDOW",
    "LONG_JOB_SECONDS",
    "LONG_JOB_WARNING",
    "SETTING_KEY",
    "BatchInboxService",
    "TickResult",
    "batch_token",
    "is_reprocess",
    "with_long_job_warnings",
]
