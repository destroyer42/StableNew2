# Subsystem: Queue
# Role: Lends this PC's place in the queue to work that must not run beside a job of this PC, and previews the next job.

"""This PC's dispatch slot, taken for a moment by something that is not a job, and the job the next claim would take."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from threading import Event, Lock
from typing import Any

from src.queue.admission_holds import GPU_PROBE_OWNER, AdmissionHolds
from src.queue.idle_batch_eligibility import PriorityAdmissionGate, is_low
from src.queue.job_model import Job, JobStatus
from src.queue.serial_attempt import worker_of_job
from src.utils.contention_lock import ContentionLock


class DispatchSlot:
    """The part of ``JobQueue`` that lends its slot. The state is the queue's own, under the queue's own locks."""

    _lock: Lock | ContentionLock
    _transition_lock: Lock | ContentionLock
    _jobs: dict[str, Job]
    _queue: list[tuple[int, int, str]]
    _paused: bool
    _dispatch_fenced: Event
    _admission: AdmissionHolds
    _priority_admission: PriorityAdmissionGate
    _update_hold: Mapping[str, Any] | None
    _gpu_quarantine: Mapping[str, Any] | None
    _serial_attempt_ids: Collection[str]
    _dispatch_reserved: bool = False

    def _notify_state_listeners(self) -> None:
        raise NotImplementedError

    def _claims_closed(self) -> bool:
        """Whether no job may be claimed at all, on any computer: the process is closing."""

        return self._dispatch_fenced.is_set()

    def _lent_from_locked(self, job: Job) -> bool:
        """The slot this job would take is lent. Only this PC's can be, so a job of the Mac is never kept back."""

        return self._dispatch_reserved and worker_of_job(job) != "mac"

    def _held_by_admission_locked(self, job: Job) -> bool:
        raise NotImplementedError

    def _held_by_gpu_loss_locked(self, job: Job) -> bool:
        raise NotImplementedError

    def _held_by_batch_locked(self, job: Job) -> bool:
        raise NotImplementedError

    def peek_next_dispatch_candidate(self, worker: str | None = None) -> Job | None:
        """The QUEUED job the next claim would take if no WebUI hold were in force (read-only; nothing is popped).

        Pause, the shutdown fence and the GPU quarantine still apply exactly as in ``claim_next_job``; only the
        WebUI hold is ignored, so the runtime layer can learn which workload is next in priority/FIFO order and
        prepare its runtime before the claim. It is an observation, never a claim: the atomic claim re-decides.
        ``worker="local"`` answers for this PC alone: its next job, also when a job of the Mac is in front of it.
        """

        with self._lock:
            if (
                self._paused
                or self._claims_closed()
                or self._update_hold is not None
                or self._serial_attempt_ids
            ):
                return None
            gated = self._priority_admission.live()
            for item in sorted(self._queue):
                job = self._jobs.get(item[2])
                if (
                    job is None
                    or job.status != JobStatus.QUEUED
                    or (worker is not None and worker_of_job(job) != worker)
                    or self._held_by_admission_locked(job)
                    or self._held_by_gpu_loss_locked(job)
                    or self._held_by_batch_locked(job)
                    or (gated and is_low(job))
                ):
                    continue
                if self._lent_from_locked(job):
                    gated = True  # as in the claim: no LOW job overtakes it
                    continue
                return job
            return None

    def hold_model_dispatch(
        self, *, reason: str, model_key: str, model: str, owner: str, comfy_only: bool
    ) -> None:
        """Stop new claims of one model's jobs on one engine (BRAKE-PER-MODEL); every other job still runs.

        ``release_admission_dispatch(owner)`` releases it. In memory only, like every admission hold.
        """

        with self._transition_lock, self._lock:
            changed = self._admission.place_model(reason, model_key, model, owner, comfy_only)
        if changed:
            self._notify_state_listeners()

    def admission_hold_infos(self, owner: str = "") -> list[dict[str, Any]]:
        """Every admission hold in force (or those ``owner`` placed), in ``admission_hold_info`` order."""

        with self._lock:
            return self._admission.infos(owner)

    def hold_kind_dispatch(self, *, reason: str, kind: str, owner: str) -> None:
        """OOM-FIRST-AID: stop new claims of one kind of in-app work (SVD, Diffusers) until ``owner`` releases it."""

        with self._transition_lock, self._lock:
            changed = self._admission.place_kind(reason, kind, owner)
        if changed:
            self._notify_state_listeners()

    def try_reserve_dispatch(self) -> bool:
        """Take this PC's dispatch slot for work that must not run beside its jobs (a held backend's re-check).

        Refused while a job runs on this PC, while the slot is taken, and while the queue is paused, fenced, held for an
        update, or held for a graphics card that is lost or gives no answer. A pending attempt on the Mac still refuses
        it too. Until ``release_dispatch_reservation`` no job of this PC is claimed; a job of the Mac may be, and
        everything else (cancel, submit, pause) works as usual. In memory only.
        """

        with self._transition_lock, self._lock:
            if (
                self._claims_closed()
                or self._dispatch_reserved
                or self._paused
                or self._update_hold is not None
                or self._gpu_quarantine is not None
                or self._admission.info(GPU_PROBE_OWNER) is not None  # the card may be lost
                or self._serial_attempt_ids
                or any(
                    job.status == JobStatus.RUNNING and worker_of_job(job) != "mac"
                    for job in self._jobs.values()
                )
            ):
                return False
            self._dispatch_reserved = True
            return True

    def release_dispatch_reservation(self) -> None:
        with self._lock:
            self._dispatch_reserved = False
        self._notify_state_listeners()


__all__ = ["DispatchSlot"]
