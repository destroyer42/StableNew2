# Subsystem: Queue
# Role: Executes queued jobs on a single node in FIFO/priority order.

"""Single-node job runner that executes jobs from an in-memory queue."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from typing import Any

from src.api.webui_failure_evidence import FailureAssessment, completed_work
from src.controller.runtime_state import CancellationError
from src.pipeline.pipeline_runner import normalize_run_result
from src.queue.dispatch_evidence import NEVER_INVOKED, NO_EVIDENCE, assess_dispatch
from src.queue.interrupt_marks import JobDispatchRecorder
from src.queue.job_model import Job, JobStatus, StageCheckpoint
from src.queue.job_queue import JobQueue
from src.queue.mac_hold_watch import AGE_SECONDS
from src.queue.resource_peaks import RESULT_KEY as RESOURCE_PEAKS_KEY
from src.queue.serial_attempt import AttemptConflict, pc_first, targeted, worker_of_job
from src.queue.serial_attempt_repository import owns_serial_attempt
from src.queue.two_slots import LOCAL, MAC
from src.queue.worker_slot import IDLE_HEARTBEAT_SECONDS, MacThread, WorkerSlot, slot_field
from src.utils import LogContext, log_with_ctx
from src.utils.dispatch_marks import recording
from src.utils.error_envelope_v2 import get_attached_envelope, wrap_exception

logger = logging.getLogger(__name__)
QUEUE_JOB_SOFT_TIMEOUT_SECONDS = 600  # seconds
# Cooldown between reprocess jobs to let WebUI stabilize and free VRAM
REPROCESS_JOB_COOLDOWN_SECONDS = 2.0
# Between two looks at a sent Mac job once its route's own wait is over (the Mac's own thread only).
MAC_LATE_POLL_SECONDS = 60.0


def _ensure_job_envelope(job: Job | None, exc: Exception) -> None:
    envelope = get_attached_envelope(exc)
    if envelope is None:
        envelope = wrap_exception(
            exc,
            subsystem="queue",
            job_id=job.job_id if job else None,
        )
    if job is not None:
        job.error_envelope = envelope
        if job.execution_metadata.retry_attempts:
            envelope.retry_info = {
                "attempts": [asdict(attempt) for attempt in job.execution_metadata.retry_attempts]
            }


def _extract_stage_checkpoints(canonical_result: dict[str, Any]) -> list[StageCheckpoint]:
    stage_events = canonical_result.get("stage_events") or []
    variants = canonical_result.get("variants") or []
    output_paths: list[str] = []
    for variant in variants:
        if not isinstance(variant, dict):
            continue
        path = variant.get("path") or variant.get("output_path")
        if path:
            output_paths.append(str(path))
    exit_stages: list[str] = []
    for event in stage_events:
        if not isinstance(event, dict):
            continue
        if str(event.get("phase") or event.get("event") or "").lower() != "exit":
            continue
        stage_name = str(event.get("stage") or "").strip()
        if stage_name and stage_name not in exit_stages:
            exit_stages.append(stage_name)
    checkpoints: list[StageCheckpoint] = []
    for index, stage_name in enumerate(exit_stages):
        checkpoints.append(
            StageCheckpoint(
                stage_name=stage_name,
                output_paths=list(output_paths) if index == len(exit_stages) - 1 else [],
                metadata={"source": "canonical_result", "event": "exit"},
            )
        )
    if not checkpoints and output_paths:
        checkpoints.append(
            StageCheckpoint(
                stage_name="final_output",
                output_paths=list(output_paths),
                metadata={"source": "canonical_result", "event": "final_output"},
            )
        )
    return checkpoints


def _merge_stage_checkpoints(
    existing: list[StageCheckpoint], incoming: list[StageCheckpoint]
) -> list[StageCheckpoint]:
    if not existing:
        return list(incoming)
    merged: list[StageCheckpoint] = list(existing)
    by_stage = {checkpoint.stage_name: index for index, checkpoint in enumerate(merged)}
    for checkpoint in incoming:
        index = by_stage.get(checkpoint.stage_name)
        if index is None:
            merged.append(checkpoint)
            by_stage[checkpoint.stage_name] = len(merged) - 1
            continue
        current = merged[index]
        if checkpoint.output_paths and not current.output_paths:
            merged[index] = checkpoint
    return merged


#: Dispatch bookkeeping between two jobs (hold release check, runtime preparation, claim) slower than this is
#: logged with its per-phase breakdown, so dead time between consecutive jobs is attributable from the log alone.
SLOW_DISPATCH_PHASE_SECONDS = 2.0


class _WakingEvent(threading.Event):
    """A stop flag whose ``set`` also wakes the (event-driven) idle wait, so a stop never waits out the heartbeat."""

    def __init__(self, on_set: Callable[[], None]) -> None:
        super().__init__()
        self._on_set = on_set

    def set(self) -> None:
        super().set()
        try:
            self._on_set()
        except Exception:  # noqa: BLE001 - waking is best-effort; the flag is already set
            logger.debug("Could not wake the idle queue wait", exc_info=True)


class SingleNodeJobRunner:
    """Background worker that executes jobs from a JobQueue, with one slot per worker (``worker_slot``).

    The main thread has the ``local`` slot, and these older names mean that slot.
    """

    _current_job: Job | None = slot_field("job")
    _cancel_current = slot_field("cancel")
    _current_cancel_token = slot_field("token")
    _cancel_lock = slot_field("lock")
    _pending_cancel = slot_field("pending")
    _cancel_return_to_queue = slot_field("return_to_queue")
    _invoked_job_id = slot_field("invoked_job_id")

    def __init__(
        self,
        job_queue: JobQueue,
        run_callable: Callable[[Job], dict] | None,
        poll_interval: float = 0.1,
        on_status_change: Callable[[Job, JobStatus], None] | None = None,
        on_activity=None,
        is_paused: Callable[[], bool] | None = None,
        continuous_dispatch_allowed: Callable[[], bool] | None = None,
        outage_observer: Any | None = None,
        held_poll_interval: float = 1.0,
        gpu_loss_observer: Any | None = None,
    ) -> None:
        self.job_queue = job_queue
        self.run_callable = run_callable
        self.poll_interval = poll_interval
        self._stop_event = _WakingEvent(self._wake_queue)
        self._serial_recheck = threading.Event()
        self._worker: threading.Thread | None = None
        # Every worker thread this runner has launched and not yet seen exit. ``_worker`` is only the latest;
        # a worker that decided to retire can still be unwinding when its replacement starts, and the repository
        # may be closed only once *none* of them is alive (PR-RUNTIME-SHUTDOWN-140).
        self._workers: list[threading.Thread] = []
        self._shutting_down = False
        self._on_status_change = on_status_change
        self._local, self._mac = WorkerSlot(LOCAL), WorkerSlot(MAC)
        self._mac_thread = MacThread(self, self._mac)
        self._left_waiting = ""  # the sent Mac job whose Cancel ended the wait for it
        self._completion_lock = threading.RLock()
        self._launch_lock = threading.Lock()
        self._manual_dispatch_pending = False
        # PR-CORE1-D21B: Activity callback
        self._on_activity = on_activity
        # BUGFIX: Pause state callback
        self._is_paused = is_paused
        self._continuous_dispatch_allowed = continuous_dispatch_allowed or (lambda: True)
        # PR-QUEUE-WEBUI-171: typed outage assessment/recovery (duck-typed; see WebUIOutageCoordinator). The
        # runner never replays a job: a failed job is published once, or restored to QUEUED on positive
        # evidence that nothing was dispatched.
        self._outage_observer = outage_observer
        # PR-QUEUE-GPU-180: confirmed GPU device loss applies the queue's dispatch quarantine before the next claim.
        self._gpu_loss_observer = gpu_loss_observer
        # IDLE-GPU-100 IG-3: optional peak VRAM/RAM observation, written to the result metadata. None: no sampling.
        self._resource_observer: Any | None = None
        self._resource_peaks: tuple[str, dict[str, Any]] | None = None
        self._app_commit = ""
        self._held_poll_interval = max(0.01, float(held_poll_interval))
        # Worker lifecycle handoff state. All transitions happen under
        # ``_lifecycle_lock`` so a thread's decision to retire and a concurrent
        # request for continuous dispatch can never miss each other.
        self._lifecycle_lock = threading.RLock()
        self._worker_mode: str | None = (
            None  # "once" | "prepare_once" | "recheck_once" | "continuous"
        )
        self._worker_retiring = False
        self._continue_after_once = False

    def set_continuous_dispatch_allowed(self, callback: Callable[[], bool]) -> None:
        """Set the service-owned policy checked before each continuous claim."""
        self._continuous_dispatch_allowed = callback

    def set_outage_observer(self, observer: Any | None) -> None:
        """Bind the service-owned WebUI outage coordinator (assessment + bounded owned recovery)."""
        self._outage_observer = observer

    def set_resource_observer(self, observer: Any | None) -> None:
        """Bind a peak VRAM/RAM observer (``ResourcePeakObserver``); its readings are recorded, never acted on."""
        self._resource_observer = observer

    def set_app_commit(self, commit: str) -> None:
        """The commit this process runs from, recorded on every job result; empty (no Git) records nothing."""
        self._app_commit = commit

    def check_webui_hold(self) -> None:
        """BUG-FORGE-WAIT: ask for the release proof now, worker or not (an idle queue has no worker to ask)."""
        self._maybe_release_hold(force=True)

    def set_gpu_loss_observer(self, observer: Any | None) -> None:
        """Bind the service-owned GPU device-loss coordinator (assessment + queue quarantine)."""
        self._gpu_loss_observer = observer

    def _observe_gpu_loss(
        self, job: Job, *, result: dict | None = None, exc: BaseException | None = None
    ) -> None:
        observer = self._gpu_loss_observer
        if observer is None:
            return
        try:
            observer.assess_failure(job, result=result, exc=exc)
        except Exception:  # noqa: BLE001 - containment must never break the worker
            logger.exception(
                "GPU device-loss assessment failed; the job result is published unchanged"
            )

    def _observe_failure(
        self, job: Job, *, result: dict | None = None, exc: BaseException | None = None
    ) -> Any | None:
        # Device loss first: it must be in force before any other assessment or recovery can act, and before the
        # worker's next claim.
        self._observe_gpu_loss(job, result=result, exc=exc)
        observer = self._outage_observer
        if observer is None:
            return None
        try:
            return observer.assess(job, result=result, exc=exc)
        except Exception:  # noqa: BLE001 - containment must never break the worker
            logger.exception(
                "WebUI outage assessment failed; the job result is published unchanged"
            )
            return None

    def _observe_result(self, job: Job, success: bool, result: dict[str, Any]) -> Any | None:
        if not success:
            return self._observe_failure(job, result=result)
        note = getattr(self._outage_observer, "observe_success", None)
        if callable(note):
            try:
                note(job)
            except Exception:  # noqa: BLE001 - containment must never break the worker
                logger.exception("Backend success observation failed")
        return None

    def _after_failure(self, decision: Any | None) -> None:
        observer = self._outage_observer
        if observer is None or decision is None or not getattr(decision, "outage_confirmed", False):
            return
        try:
            observer.recover(decision)
        except Exception:  # noqa: BLE001
            logger.exception("WebUI outage recovery failed")

    def _restore_if_undispatched(self, job: Job, decision: Any | None) -> bool:
        """Restore a job to QUEUED only on positive evidence that nothing was dispatched."""
        if decision is None or not getattr(decision, "requeue", False):
            return False
        if job.execution_metadata.stage_checkpoints:
            return False
        assessment = getattr(decision, "assessment", None)
        if assessment is None:
            return False
        restored = self.job_queue.return_undispatched_to_queue(
            job.job_id, reason="webui_outage", assessment=assessment
        )
        if restored is None:
            return False
        self._notify(restored, JobStatus.QUEUED)
        return True

    def _maybe_release_hold(self, *, force: bool = False) -> None:
        observer = self._outage_observer
        if observer is None:
            return
        try:
            observer.maybe_release(force=force)
        except Exception:  # noqa: BLE001
            logger.debug("WebUI hold release check failed", exc_info=True)

    def _prepare_runtime(self, *, force: bool = False, allow_launch: bool = True) -> str | None:
        """Ask the coordinator to ready (or hold) the runtime the next workload needs, before the claim.

        Observation and the existing managed launch only: the claim, the lifecycle and the generation dispatch are
        untouched, and a failure of the preparation can never fail a job (the claim then proceeds as it always did).
        """

        prepare = getattr(self._outage_observer, "prepare_next_dispatch", None)
        if not callable(prepare):
            return None
        try:
            return str(prepare(force=force, allow_launch=allow_launch))
        except Exception:  # noqa: BLE001 - containment must never break the worker
            logger.exception(
                "Queue-driven runtime preparation failed; the claim proceeds unchanged"
            )
            return None

    def _idle_wait(self) -> None:
        """Wait for work; when only held work remains (a hold or the GPU quarantine), wait longer (no hot spin)."""
        try:
            held_only = False
            if getattr(self.job_queue, "_serial_attempt_ids", None):
                self.job_queue.serial_routes.watch.holds()  # logs a job past a limit, once
            # The full summary is O(queue): only build it while a hold or quarantine can be the reason for idling.
            if self.job_queue.is_webui_held() or any(
                getattr(self.job_queue, name, lambda: False)()
                for name in ("is_gpu_quarantined", "is_admission_held")
            ):
                summary = self.job_queue.dispatch_summary()
                held_only = summary["held"] > 0 and summary["eligible"] == 0
        except Exception:  # noqa: BLE001
            held_only = False
        if held_only:
            self._stop_event.wait(self._held_poll_interval)
            return
        wait_for_change = getattr(self.job_queue, "wait_for_change", None)
        if callable(wait_for_change):
            # Event-driven: the queue wakes us when work is admitted or state changes; the heartbeat only covers
            # conditions that change without a queue event.  A stop request wakes the queue (see ``_wake_queue``).
            wait_for_change(IDLE_HEARTBEAT_SECONDS)
        else:
            time.sleep(self.poll_interval)

    def _log_slow_dispatch(
        self, job: Job | None, *, hold_check_s: float, prepare_s: float, claim_s: float
    ) -> None:
        """Attribute slow between-job bookkeeping to its phase (observation only; never alters dispatch)."""

        if max(hold_check_s, prepare_s, claim_s) <= SLOW_DISPATCH_PHASE_SECONDS:
            return
        log_with_ctx(
            logger,
            logging.WARNING,
            "QUEUE_DISPATCH_SLOW | Between-job dispatch bookkeeping was slow",
            ctx=LogContext(job_id=getattr(job, "job_id", None), subsystem="queue_runner"),
            extra_fields={
                "hold_check_ms": int(hold_check_s * 1000),
                "prepare_runtime_ms": int(prepare_s * 1000),
                "claim_ms": int(claim_s * 1000),
                "claimed": job is not None,
            },
        )

    def _wake_queue(self) -> None:
        wake = getattr(self.job_queue, "wake_worker", None)
        if callable(wake):
            wake()

    def set_activity_callback(self, callback) -> None:
        """Bind the existing runner activity signal to an external observer."""
        self._on_activity = callback

    def _can_continue_dispatching(self) -> bool:
        try:
            return bool(self._continuous_dispatch_allowed())
        except Exception:
            logger.exception("Continuous queue dispatch policy failed closed")
            return False

    def _run_job_callable(self, job: Job) -> dict | None:
        """Invoke the job's callable exactly once: a failure is assessed, never replayed."""
        if self.run_callable is None:
            return None
        self._invoked_job_id = job.job_id
        self._resource_peaks = None
        observer = self._resource_observer
        with recording(JobDispatchRecorder(self.job_queue, job)):
            if observer is None:
                return self.run_callable(job)
            return self._run_observed(observer, self.run_callable, job)

    def _run_observed(
        self, observer: Any, run: Callable[[Job], dict[str, Any] | None], job: Job
    ) -> dict[str, Any] | None:
        with observer.watch() as peaks:
            try:
                return run(job)
            finally:
                self._resource_peaks = (job.job_id, peaks.to_dict())

    def _record_resource_peaks(self, job: Job, canonical_result: dict[str, Any]) -> None:
        """Observation only: the app's commit and this run's sampled peaks go into its result metadata."""
        if self._app_commit:
            metadata = canonical_result.get("metadata") or {}
            metadata["app_commit"] = self._app_commit
            canonical_result["metadata"] = metadata
        observed = self._resource_peaks
        if observed is None or observed[0] != job.job_id:
            return
        metadata = canonical_result.get("metadata") or {}
        metadata[RESOURCE_PEAKS_KEY] = observed[1]
        canonical_result["metadata"] = metadata

    def _return_evidence(
        self,
        job: Job,
        slot: WorkerSlot,
        *,
        result: dict[str, Any] | None,
        exc: BaseException | None,
    ) -> FailureAssessment:
        """Dispatch evidence for a stop request that asked to return the job (never guessed; unknown stays unknown)."""
        if slot.invoked_job_id != job.job_id:
            return NEVER_INVOKED  # the callable was never called: no stage, no backend request can have started
        try:
            return assess_dispatch(job, result=result, exc=exc)[0]
        except Exception:  # noqa: BLE001 - fail closed: an unassessable attempt is never requeued
            logger.exception(
                "Dispatch assessment failed for job %s; it will not be returned to the queue",
                job.job_id,
            )
            return NO_EVIDENCE

    def _settle_cancel(
        self,
        job: Job,
        *,
        result: dict[str, Any] | None = None,
        exc: BaseException | None = None,
        slot: WorkerSlot | None = None,
    ) -> Job:
        """Carry out the pending Cancel (and Return) of ``job`` and announce the status it actually reached.

        A return happens only on positive evidence that nothing was dispatched; otherwise the queue cancels the job
        and records the operator-action-required envelope (see ``JobQueue.cancel_running_job``).

        While the application is closing, the pending Cancel is the close itself: the job is re-queued instead. An
        operator Cancel was committed before that, so its job is no longer RUNNING and stays cancelled.
        """
        slot = slot or self._local
        if owns_serial_attempt(self.job_queue.repository, job.job_id):
            return self.job_queue.repository.get_job_model(job.job_id) or job
        if self._shutting_down:
            closed = (
                self.job_queue.requeue_for_app_close(job.job_id, worker_returned=True)
                or self.job_queue.get_job(job.job_id)
                or job
            )
            self._notify(closed, closed.status)
            return closed
        finished = self._publish_finished(job, result)
        if finished is not None:
            return finished
        evidence = (
            self._return_evidence(job, slot, result=result, exc=exc)
            if slot.return_to_queue
            else None
        )
        settled = self.job_queue.cancel_running_job(
            return_to_queue=slot.return_to_queue, job_id=job.job_id, assessment=evidence
        )
        if settled is None:  # the job moved on first: report what is durable
            settled = self.job_queue.get_job(job.job_id) or job
        self._notify(settled, settled.status)
        return settled

    def _publish_finished(self, job: Job, result: dict[str, Any] | None) -> Job | None:
        """Keep the result of a job that succeeded, with output, before its Cancel could stop it.

        Only while the job is still RUNNING: a plain Cancel that was already committed stays CANCELLED.
        """
        if not result or result.get("success") is not True or not completed_work(result):
            return None
        published = self.job_queue.publish_result(
            job.job_id,
            status=JobStatus.COMPLETED,
            result=result,
            stage_checkpoints=_merge_stage_checkpoints(
                job.execution_metadata.stage_checkpoints, _extract_stage_checkpoints(result)
            ),
        )
        if published is None:
            return None
        self._observe_result(job, True, result)
        self._notify(published, JobStatus.COMPLETED)
        return published

    def _launch_worker(self, mode: str, job: Job | None = None) -> bool:
        """Start a worker thread of ``mode``; the caller holds ``_lifecycle_lock``."""
        with self._launch_lock:
            if self._shutting_down:
                if job is None:
                    return False
                # A claim that preceded the fence still needs durable settlement.
            else:
                self._stop_event.clear()
            self._worker_mode = mode
            self._worker_retiring = False
            self._continue_after_once = False
            self._worker = self._new_worker(
                "QueueWorker" if mode == "continuous" else "QueueWorkerOnce",
                self._worker_main,
                mode,
                job,
            )
            self._worker.start()
            return True

    def _new_worker(
        self, name: str, target: Callable[..., None], *args: object
    ) -> threading.Thread:
        """PR-THREAD-001: a non-daemon thread that stop and close wait for; the caller holds ``_launch_lock``."""
        worker = threading.Thread(target=target, args=args, daemon=False, name=name)
        self._workers = [known for known in self._workers if known.is_alive()]
        self._workers.append(worker)
        return worker

    def _start_mac_worker(
        self, target: Callable[[Job | None], None], job: Job | None
    ) -> threading.Thread | None:
        """The Mac slot's thread. ``None`` while the app closes, unless ``job`` is claimed and must be settled."""
        with self._launch_lock:
            if self._shutting_down and job is None:
                return None
            if not self._shutting_down and not self._main_alive():
                self._stop_event.clear()  # a stop that has already ended every other worker
            worker = self._new_worker("QueueWorkerMac", target, job)
            worker.start()
            return worker

    def _two_slots(self) -> bool:
        return getattr(self.job_queue, "two_slots_on", False) is True

    def start(self) -> None:
        """Ensure continuous dispatch is running.

        A live continuous worker is left alone. A live one-shot worker is asked to
        hand off to continuous draining when its job retires (same thread, no gap),
        and a worker that has already decided to retire is replaced.

        PR-THREAD-001: Changed to non-daemon thread for clean shutdown.
        """
        with self._lifecycle_lock:
            if self._shutting_down:
                return
            if not self._main_alive():
                self._launch_worker("continuous")
            elif self._worker_mode != "continuous":
                self._continue_after_once = True
            if self._two_slots():
                self._mac_thread.ensure(loop=True)

    def request_continuous_dispatch(self) -> None:
        """Idempotent request used by JobService when auto-run is enabled."""
        self.start()

    def run_next_once(self) -> bool:
        """Dispatch exactly the next queued job on a worker thread; False when nothing can run right now."""
        with self._lifecycle_lock:
            if self._shutting_down or self.job_queue.is_paused():
                return False
            if self._two_slots() and (self._main_alive() or self._mac_is_next()):
                return self._run_next_on_mac()
            if self._main_alive():
                return False
            with self._launch_lock:
                if self._shutting_down:
                    return False
                self._manual_dispatch_pending = True
            try:
                if getattr(self.job_queue, "is_admission_held", lambda: False)() is True:
                    # The runtime re-check takes seconds (process scan, connection, readiness) and this caller can be
                    # the GUI thread: run it on the one-shot worker, which claims if the check releases the hold.
                    runnable = self.job_queue.peek_next_dispatch_candidate() is not None
                    return self._launch_worker("recheck_once") and runnable
                # With auto-run off there is no worker checking readiness.
                self._maybe_release_hold(force=True)
                if self._prepare_runtime(force=True, allow_launch=False) == "launch_needed":
                    return self._launch_worker("prepare_once")
                job = self.job_queue.claim_next_job()
                if job is None and self._two_slots():
                    return self._run_next_on_mac()  # the PC's job is held: the next eligible one
                return job is not None and self._launch_worker("once", job)
            finally:
                with self._launch_lock:
                    self._manual_dispatch_pending = False

    def _mac_is_next(self) -> bool:
        """Run Next takes the first job in queue order whose slot is free."""
        return not self._mac_thread.alive() and self.job_queue.mac_job_is_first()

    def _run_next_on_mac(self) -> bool:
        """One Mac job on its own slot; the caller holds ``_lifecycle_lock``. False when that slot is taken."""
        if self._mac_thread.alive():
            return False
        self._mac.forget_cancel()
        job = self.job_queue.claim_next_job(MAC)
        return job is not None and self._mac_thread.ensure(loop=False, job=job)

    def reconcile_serial(self) -> bool:
        """Schedule a receipt-only pass on the tracked worker, including during startup."""
        with self._lifecycle_lock:
            if self._shutting_down or not self.job_queue.serial_routes:
                return False
            if not self.job_queue._serial_attempt_ids:
                return False
            if (
                self._two_slots()
            ):  # its own thread waits for the Mac, so this PC's slot is free at once
                self._serial_recheck.set()
                started = self._mac_thread.ensure(loop=False)
                self.job_queue.wake_worker()
                return started
            if self._main_alive():
                return False
            return self._launch_worker("serial_read")

    def recheck_serial(self) -> bool:
        """Owner's "Check again": one more read pass on the tracked worker. Never submits."""
        self._left_waiting = ""
        if self.reconcile_serial():
            return True
        if self._shutting_down or not self.is_running():
            return False
        if not self.job_queue.serial_routes or not self.job_queue._serial_attempt_ids:
            return False
        self._serial_recheck.set()  # an idle or paused worker loop picks this up
        self.job_queue._notify_state_listeners()
        return True

    def _read_serial_attempts(self, slot: WorkerSlot | None = None) -> None:
        for job_id in self.job_queue._serial_attempt_ids:
            try:
                pending = self.job_queue.get_job(job_id)
            except AttemptConflict:
                continue  # an unreadable record: the owner releases it, and the worker must live
            if pending is not None and not self._shutting_down:
                self._serial_work(pending, recovery=True, slot=slot)

    def _longer_mac_wait(self, slot: WorkerSlot | None, wait: float) -> float:
        """The Mac's own thread has nothing else to do: a long clip's result is still read when it comes.

        On this PC's thread the jobs behind it matter more, so there the route's own wait stays the limit.
        """
        return max(0.0, AGE_SECONDS - wait) if wait > 0 and slot is self._mac else 0.0

    def _serial_work(
        self, job: Job, *, recovery: bool = False, slot: WorkerSlot | None = None
    ) -> None:
        from src.services.serial_pilot import awaiting_receipt, settle_serial

        cancel = (slot or self._local).cancel

        def stopping() -> bool:
            return (
                self._shutting_down
                or self._queue_dispatch_fenced()
                or (not recovery and cancel.is_set())
            )

        def closing() -> bool:
            # Receipt reads never submit, so cancel does not stop them; close and the dispatch fence do.
            return self._shutting_down or self._queue_dispatch_fenced()

        try:
            settle_serial(self.job_queue, job, stopping, recovery=recovery)
            pilot = self.job_queue.serial_routes.for_record(job._normalized_record)
            wait = float(getattr(pilot, "receipt_wait_seconds", 0.0) or 0.0)
            poll = max(0.01, float(getattr(pilot, "receipt_poll_seconds", 5.0) or 5.0))
            quick_until = time.monotonic() + wait
            deadline = quick_until + self._longer_mac_wait(slot, wait)
            while (
                job.status == JobStatus.RUNNING
                and time.monotonic() < deadline
                and not closing()
                and self._left_waiting != job.job_id
                and awaiting_receipt(self.job_queue, job.job_id)
            ):
                now = time.monotonic()
                pause = poll if now < quick_until else max(poll, MAC_LATE_POLL_SECONDS)
                if self._stop_event.wait(min(pause, max(0.0, deadline - now))):
                    break
                settle_serial(self.job_queue, job, closing, recovery=True)
                self.job_queue.serial_routes.watch.holds()  # logs a job past a limit, once
            if job.status in (JobStatus.COMPLETED, JobStatus.FAILED):
                self.job_queue._notify_status(job, job.status)
                self._notify(job, job.status)
        except (RuntimeError, ValueError, sqlite3.Error):
            logger.error("Serial job %s requires repository reconciliation", job.job_id)

    def _worker_main(self, mode: str, job: Job | None) -> None:
        if mode == "serial_read":
            self._read_serial_attempts()
            mode = "once"
        if mode == "recheck_once":
            self._maybe_release_hold(force=True)
            mode = "prepare_once"
        if mode == "prepare_once":
            # Manual Run Next whose runtime needs a managed launch: prepare on this worker (bounded, single flight),
            # then claim exactly like any other one-shot dispatch. A held or failed launch claims nothing.
            self._prepare_runtime(force=True)
            job = None if self._stop_event.is_set() else self.job_queue.claim_next_job()
            mode = "once"
        if mode == "once":
            failure: Exception | None = None
            if job is not None:
                try:
                    self.run_once(job)
                except Exception as exc:  # noqa: BLE001 - run_once already recorded the failure
                    failure = exc
            with self._lifecycle_lock:
                handoff = (
                    self._continue_after_once
                    and not self._shutting_down
                    and not self._stop_event.is_set()
                    and self._can_continue_dispatching()
                )
                if handoff:
                    self._worker_mode = "continuous"
                    threading.current_thread().name = "QueueWorker"
                else:
                    self._worker_retiring = True
                self._continue_after_once = False
            if not handoff:
                if failure is not None:
                    raise failure
                return
            # A failed one-shot job must not strand the remaining queue: it is already
            # persisted FAILED, so keep draining and let the loop own later failures.
        self._worker_loop()

    def request_shutdown(self) -> None:
        """Stop dispatch without waiting for a claim already writing to the repository."""
        self.job_queue.request_dispatch_fence()
        self._shutting_down = True
        self._stop_event.set()

    def begin_shutdown(self) -> None:
        """Stop new dispatch and synchronize with the queue's atomic claim boundary."""
        self.request_shutdown()
        self.job_queue.fence_dispatch()

    def is_quiescent(self) -> bool:
        """True only when no worker thread this runner launched is alive (so none can touch the repository)."""
        with self._launch_lock:
            return not self._manual_dispatch_pending and not any(
                worker.is_alive() for worker in self._workers
            )

    def active_worker_threads(self) -> tuple[threading.Thread, ...]:
        with self._launch_lock:
            return tuple(worker for worker in self._workers if worker.is_alive())

    def stop(self, timeout: float = 10.0) -> bool:
        """Ask the worker to stop and wait at most ``timeout`` seconds in total.

        Returns whether every worker has definitively quiesced: ``True`` only when no worker thread is alive. A
        join that merely returned at the timeout is not quiescence, so callers must use this result (or
        ``is_quiescent()``) before closing anything the worker may still use.

        PR-THREAD-001: the default stays 10s for clean shutdown.
        """
        self._stop_event.set()
        deadline = time.monotonic() + max(0.0, float(timeout))
        for worker in self.active_worker_threads():
            if worker is threading.current_thread():
                continue
            worker.join(timeout=max(0.0, deadline - time.monotonic()))
        return self.is_quiescent()

    def _worker_loop(self) -> None:
        logger.debug("SingleNodeJobRunner worker loop started")
        while not self._stop_event.is_set():
            if self._serial_recheck.is_set() and not self._two_slots():
                self._serial_recheck.clear()
                self._read_serial_attempts()
            # Check if queue is paused before dequeuing
            if self._is_paused and self._is_paused():
                self._stop_event.wait(self.poll_interval)
                continue
            with self._lifecycle_lock:
                if self._shutting_down or not self._can_continue_dispatching():
                    self._worker_retiring = True
                    logger.debug(
                        "SingleNodeJobRunner retiring (auto-run disabled or shutting down)"
                    )
                    break
            self._forget_cancel()
            phase_started = time.monotonic()
            self._maybe_release_hold()
            hold_checked = time.monotonic()
            self._prepare_runtime()
            prepared = time.monotonic()
            # Clear before claiming: a change that lands between the claim and the wait leaves the event set.
            clear_wake = getattr(self.job_queue, "clear_wake", None)
            if callable(clear_wake):
                clear_wake()
            job = self.job_queue.claim_next_job()
            self._log_slow_dispatch(
                job,
                hold_check_s=hold_checked - phase_started,
                prepare_s=prepared - hold_checked,
                claim_s=time.monotonic() - prepared,
            )
            if job is None:
                self._idle_wait()
                continue
            start_time = time.monotonic()
            extra = {
                "job_id": job.job_id,
                "run_mode": getattr(job, "run_mode", None),
                "prompt_pack_id": getattr(job, "prompt_pack_id", None),
                "subsystem": "queue_runner",
            }
            log_with_ctx(
                logger,
                logging.INFO,
                "QUEUE_JOB_START | Starting execution via runner",
                ctx=LogContext(job_id=job.job_id, subsystem="queue_runner"),
                extra_fields=extra,
            )
            log_with_ctx(
                logger,
                logging.INFO,
                "Dequeued job for execution",
                ctx=LogContext(job_id=job.job_id, subsystem="queue_runner"),
                extra_fields={
                    "run_mode": getattr(job, "run_mode", None),
                    "prompt_pack_id": getattr(job, "prompt_pack_id", None),
                },
            )
            self._notify(job, JobStatus.RUNNING)
            self._invoked_job_id = None
            self._take_job(job)
            try:
                if self._cancel_current.is_set():
                    self._settle_cancel(job)
                    continue
                if targeted(job._normalized_record):
                    self._serial_work(job)
                    continue
                if self.run_callable:
                    job_log = (
                        job.to_log_dict() if hasattr(job, "to_log_dict") else {"job_id": job.job_id}
                    )
                    log_with_ctx(
                        logger,
                        logging.INFO,
                        "QUEUE_JOB_PIPELINE_CALL | Invoking pipeline for job",
                        ctx=LogContext(job_id=job.job_id, subsystem="queue_runner"),
                        extra_fields=job_log,
                    )
                    logger.debug("Running job via run_callable", extra={"job_id": job.job_id})
                    result = self._run_job_callable(job)
                else:
                    result = None
                canonical_result = normalize_run_result(result, default_run_id=job.job_id)
                logger.debug(
                    "[queue/result] canonical result success=%s error=%s",
                    canonical_result.get("success"),
                    canonical_result.get("error"),
                )
                duration_ms = int((time.monotonic() - start_time) * 1000)
                metadata = canonical_result.get("metadata") or {}
                metadata["duration_ms"] = duration_ms
                canonical_result["metadata"] = metadata
                self._record_resource_peaks(job, canonical_result)
                if self._cancel_current.is_set():
                    self._settle_cancel(job, result=canonical_result)
                    continue
                error_message = canonical_result.get("error")
                success = canonical_result.get("success")
                logger.debug(
                    "[queue/result] before fallback success=%s error=%s",
                    success,
                    error_message,
                )
                if success is None:
                    success = error_message is None
                logger.debug("[queue/result] after fallback success=%s", success)
                checkpoints = _merge_stage_checkpoints(
                    job.execution_metadata.stage_checkpoints,
                    _extract_stage_checkpoints(canonical_result),
                )
                elapsed_s = duration_ms / 1000
                if elapsed_s > QUEUE_JOB_SOFT_TIMEOUT_SECONDS:
                    # This message is only truthful while this worker still owns
                    # the RUNNING job; terminal state is written immediately below.
                    logger.warning(
                        "QUEUE_JOB_WARNING | Job appears to be running for a long time",
                        extra={**extra, "elapsed_s": elapsed_s},
                    )
                notify_status = JobStatus.COMPLETED if success else JobStatus.FAILED
                error_msg = (
                    None if success else (error_message or "Job failed without error message")
                )
                decision = self._observe_result(job, success, canonical_result)
                if self._restore_if_undispatched(job, decision):
                    self._after_failure(decision)
                    continue
                publish_started = time.monotonic()
                published_job = self.job_queue.publish_result(
                    job.job_id,
                    status=notify_status,
                    result=canonical_result,
                    stage_checkpoints=checkpoints,
                    error_message=error_msg,
                )
                publish_s = time.monotonic() - publish_started
                if published_job is None:
                    durable_job = self.job_queue.get_job(job.job_id)
                    durable_status = durable_job.status if durable_job is not None else job.status
                    if durable_status in {JobStatus.CANCELLED, JobStatus.QUEUED}:
                        self._notify(durable_job or job, durable_status)
                        continue
                    raise RuntimeError(
                        f"Job {job.job_id} lost RUNNING ownership before result publication"
                    )
                status_value = notify_status.value
                log_with_ctx(
                    logger,
                    logging.INFO,
                    "QUEUE_JOB_PIPELINE_RETURN | Pipeline finished",
                    ctx=LogContext(job_id=job.job_id, subsystem="queue_runner"),
                    extra_fields={"job_id": job.job_id, "status": status_value},
                )
                log_with_ctx(
                    logger,
                    logging.INFO,
                    "QUEUE_JOB_DONE | Job execution completed",
                    ctx=LogContext(job_id=job.job_id, subsystem="queue_runner"),
                    extra_fields={
                        **extra,
                        "duration_ms": duration_ms,
                        "publish_ms": int(publish_s * 1000),
                        "status": status_value,
                    },
                )
                notify_started = time.monotonic()
                self._notify(job, notify_status)
                notify_s = time.monotonic() - notify_started
                if max(publish_s, notify_s) > SLOW_DISPATCH_PHASE_SECONDS:
                    log_with_ctx(
                        logger,
                        logging.WARNING,
                        "QUEUE_JOB_SLOW_FINISH | Result publication or completion handlers were slow",
                        ctx=LogContext(job_id=job.job_id, subsystem="queue_runner"),
                        extra_fields={
                            "publish_ms": int(publish_s * 1000),
                            "notify_ms": int(notify_s * 1000),
                        },
                    )
                self._after_failure(decision)
            except Exception as exc:  # noqa: BLE001
                if targeted(job._normalized_record):
                    logger.error(
                        "Unexpected pilot failure. Reconcile %s before continuing", job.job_id
                    )
                    break
                if self._cancel_current.is_set() or isinstance(exc, CancellationError):
                    self._settle_cancel(job, exc=exc)
                    continue
                decision = self._observe_failure(job, exc=exc)
                if self._restore_if_undispatched(job, decision):
                    self._after_failure(decision)
                    continue
                duration_ms = int((time.monotonic() - start_time) * 1000)
                log_with_ctx(
                    logger,
                    logging.ERROR,
                    "QUEUE_JOB_ERROR | Unhandled exception during job execution",
                    ctx=LogContext(job_id=job.job_id, subsystem="queue_runner"),
                    extra_fields={
                        **extra,
                        "duration_ms": duration_ms,
                        "error": str(exc),
                    },
                )
                logger.exception(
                    "QUEUE_JOB_ERROR | Unhandled exception while executing job",
                    extra={"job_id": job.job_id},
                )
                logger.debug("Queue runner exception", exc_info=exc)
                _ensure_job_envelope(job, exc)
                self.job_queue.mark_failed(job.job_id, error_message=str(exc))
                self._notify(job, JobStatus.FAILED)
                self._after_failure(decision)
            finally:
                self._drop_job(job)
                # Apply cooldown for reprocess jobs to let WebUI stabilize
                job_source = getattr(job, "source", None) or ""
                if job_source == "reprocess_panel":
                    logger.debug(
                        "Applying %.1fs cooldown after reprocess job %s",
                        REPROCESS_JOB_COOLDOWN_SECONDS,
                        job.job_id,
                    )
                    time.sleep(REPROCESS_JOB_COOLDOWN_SECONDS)
        return

    def _note_activity(self, job: Job | None) -> None:
        """Tick the watchdog's clock. It is this PC's: a Mac job must not hide a stall here."""
        if self._on_activity and worker_of_job(job) == "local":
            self._on_activity()

    def run_once(self, job: Job) -> dict | None:
        """Synchronously execute a single job (used by Run Now)."""
        # PR-CORE1-D21B: Activity after dequeue
        self._note_activity(job)
        if job is None:
            return None
        self._invoked_job_id = None
        self._take_job(job)
        already_claimed = job.status is JobStatus.RUNNING  # claimed atomically by run_next_once
        if (
            not already_claimed
            and self.job_queue.mark_running(job.job_id) is None
            and (self._queue_dispatch_fenced() or self._queue_holds(job.job_id))
        ):
            # Shutdown fenced admission, or the WebUI hold applies, between the decision and its RUNNING
            # transition: the job stays durably QUEUED.
            self._drop_job(job)
            return None
        self._notify(job, JobStatus.RUNNING)
        try:
            if self._cancel_current.is_set():
                self._settle_cancel(job)
                return None
            # PR-CORE1-D21B: Activity before running job
            self._note_activity(job)
            if targeted(job._normalized_record):
                self._serial_work(job)
                return job.result
            if self.run_callable:
                logger.debug("Running job via run_once", extra={"job_id": job.job_id})
                result = self._run_job_callable(job)
            else:
                result = None
            canonical_result = normalize_run_result(result, default_run_id=job.job_id)
            self._record_resource_peaks(job, canonical_result)
            if self._cancel_current.is_set():
                self._settle_cancel(job, result=canonical_result)
                return canonical_result
            error_message = canonical_result.get("error")
            success = canonical_result.get("success")
            if success is None:
                success = error_message is None
            checkpoints = _merge_stage_checkpoints(
                job.execution_metadata.stage_checkpoints,
                _extract_stage_checkpoints(canonical_result),
            )
            notify_status = JobStatus.COMPLETED if success else JobStatus.FAILED
            error_msg = None if success else error_message or "Job failed without error message"
            decision = self._observe_result(job, success, canonical_result)
            if self._restore_if_undispatched(job, decision):
                self._after_failure(decision)
                return None
            published_job = self.job_queue.publish_result(
                job.job_id,
                status=notify_status,
                result=canonical_result,
                stage_checkpoints=checkpoints,
                error_message=error_msg,
            )
            if published_job is None:
                durable_job = self.job_queue.get_job(job.job_id)
                durable_status = durable_job.status if durable_job is not None else job.status
                if durable_status in {JobStatus.CANCELLED, JobStatus.QUEUED}:
                    self._notify(durable_job or job, durable_status)
                    return None
                raise RuntimeError(
                    f"Job {job.job_id} lost RUNNING ownership before result publication"
                )
            log_with_ctx(
                logger,
                logging.INFO,
                "Job completed via run_once",
                ctx=LogContext(job_id=job.job_id, subsystem="queue_runner"),
                extra_fields={"status": notify_status.value},
            )
            # PR-CORE1-D21B: Activity after running job
            self._note_activity(job)
            self._notify(job, notify_status)
            self._after_failure(decision)
            return canonical_result
        except Exception as exc:  # noqa: BLE001
            if targeted(job._normalized_record):
                logger.error("Unexpected pilot failure. Reconcile %s before continuing", job.job_id)
                return None
            if self._cancel_current.is_set() or isinstance(exc, CancellationError):
                self._settle_cancel(job, exc=exc)
                return None
            # PR-CORE1-D21B: Activity on exception
            self._note_activity(job)
            logger.error("Job %s failed with error: %s", job.job_id, exc, exc_info=True)
            decision = self._observe_failure(job, exc=exc)
            if self._restore_if_undispatched(job, decision):
                self._after_failure(decision)
                return None
            _ensure_job_envelope(job, exc)
            self.job_queue.mark_failed(job.job_id, error_message=str(exc))
            self._notify(job, JobStatus.FAILED)
            self._after_failure(decision)
            raise
        finally:
            self._drop_job(job)

    def _queue_holds(self, job_id: str) -> bool:
        check = getattr(self.job_queue, "is_job_held", None)
        return callable(check) and check(job_id) is True

    def _queue_dispatch_fenced(self) -> bool:
        check = getattr(self.job_queue, "is_dispatch_fenced", None)
        return callable(check) and check() is True

    def _notify(self, job: Job, status: JobStatus) -> None:
        if self._on_status_change:
            try:
                self._on_status_change(job, status)
            except Exception:
                logger.warning(
                    "Job status handler raised for job %s (%s)",
                    job.job_id,
                    status.value,
                    exc_info=True,
                )

    @contextmanager
    def completion_turn(self) -> Iterator[None]:
        """The slots' threads take turns with the completion handlers, which append to files and never met before.

        Any other thread (a Cancel from a screen) passes at once, as always: a handler may wait for that thread.
        """
        if threading.current_thread() not in self._workers:
            yield
            return
        with self._completion_lock:
            yield

    @property
    def current_job(self) -> Job | None:
        return self._current_job

    def running_jobs(self) -> list[Job]:
        """The jobs this runner executes now, this PC's first: at most one per slot."""
        return pc_first(job for slot in (self._local, self._mac) if (job := slot.job) is not None)

    def _forget_cancel(self) -> None:
        self._local.forget_cancel()

    def _take(self, slot: WorkerSlot, job: Job) -> None:
        slot.take(job, closing=self._shutting_down)
        self._other(slot).unname(job.job_id)

    def _other(self, slot: WorkerSlot) -> WorkerSlot:
        return self._mac if slot is self._local else self._local

    def _take_job(self, job: Job) -> None:
        self._take(self._local, job)

    def _drop_job(self, job: Job) -> None:
        self._local.drop(job)

    def cancel_current(self, *, return_to_queue: bool = False, job_id: str | None = None) -> None:
        """Signal the job ``job_id`` to stop; a signal for a job that is not the current one never stops another.

        Without a ``job_id`` it means the job that runs now, and nothing when nothing runs. When both computers work
        that is this PC's job, never the Mac's.
        """
        running = self.running_jobs()
        named_id = job_id or (running[0].job_id if running else None)
        if named_id is None or owns_serial_attempt(self.job_queue.repository, named_id):
            return
        # A job that is claimed but not started yet may start in either slot while the setting changes, so both keep
        # its cancel. Each drops it at the start of another job.
        for slot in (self._local, self._mac):
            if slot.signal(named_id, return_to_queue=bool(return_to_queue)):
                self._other(slot).unname(named_id)
                return

    def stop_waiting(self, job_id: str) -> None:
        """Look at the Mac no more for this sent job. It stays open there until "Check again" or the owner's release."""
        self._left_waiting = job_id

    def is_cancel_requested(self) -> bool:
        return self._local.cancel.is_set() or self._mac.cancel.is_set()

    def _main_alive(self) -> bool:
        worker = self._worker
        return worker is not None and worker.is_alive() and not self._worker_retiring

    def is_running(self) -> bool:
        """True while every slot that should run has a worker that is alive and has not committed to retiring."""
        if not self._main_alive():
            return False
        needs_mac = self._worker_mode == "continuous" and self._two_slots()
        return not needs_mac or self._mac_thread.alive()

    @property
    def current_job_id(self) -> str | None:
        job = self._current_job
        return job.job_id if job else None

    def get_current_job(self) -> Job | None:
        """Get the currently executing job, if any."""
        return self._current_job
