# Subsystem: Queue
# Role: Lends the queue's one dispatch slot to work that must not run beside a job.

"""The queue's dispatch slot, taken for a moment by something that is not a job."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from threading import Event, Lock
from typing import Any

from src.queue.admission_holds import GPU_PROBE_OWNER, AdmissionHolds
from src.queue.job_model import Job, JobStatus
from src.utils.contention_lock import ContentionLock


class DispatchSlot:
    """The part of ``JobQueue`` that lends its slot. The state is the queue's own, under the queue's own locks."""

    _lock: Lock | ContentionLock
    _transition_lock: Lock | ContentionLock
    _jobs: dict[str, Job]
    _paused: bool
    _dispatch_fenced: Event
    _admission: AdmissionHolds
    _update_hold: Mapping[str, Any] | None
    _gpu_quarantine: Mapping[str, Any] | None
    _serial_attempt_ids: Collection[str]
    _dispatch_reserved: bool = False

    def _notify_state_listeners(self) -> None:
        raise NotImplementedError

    def _claims_closed(self) -> bool:
        """Whether no job may be claimed at all: the process is closing, or the slot is lent."""

        return self._dispatch_fenced.is_set() or self._dispatch_reserved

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
        """Take the one dispatch slot for work that must not run beside a job (a held backend's re-check).

        Refused while a job runs, while the slot is taken, and while the queue is paused, fenced, held for an
        update, or held for a graphics card that is lost or gives no answer. Until ``release_dispatch_reservation`` no job is claimed; everything else (cancel, submit, pause)
        works as usual. In memory only.
        """

        with self._transition_lock, self._lock:
            if (
                self._claims_closed()
                or self._paused
                or self._update_hold is not None
                or self._gpu_quarantine is not None
                or self._admission.info(GPU_PROBE_OWNER) is not None  # the card may be lost
                or self._serial_attempt_ids
                or any(job.status == JobStatus.RUNNING for job in self._jobs.values())
            ):
                return False
            self._dispatch_reserved = True
            return True

    def release_dispatch_reservation(self) -> None:
        with self._lock:
            self._dispatch_reserved = False
        self._notify_state_listeners()


__all__ = ["DispatchSlot"]
