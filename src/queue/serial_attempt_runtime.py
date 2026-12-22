"""Opt-in, read-only-evidence recovery on the existing queue; no dispatch or scheduler."""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING

from src.queue.serial_attempt import AttemptConflict
from src.queue.serial_attempt_repository import pending_attempt_ids
from src.services.serial_attempt_service import (
    PublicationReader,
    ReceiptReader,
    SerialAttemptService,
)

if TYPE_CHECKING:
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


def is_mac_attempt(queue: object, job_id: str | None) -> bool:
    """Projection only (no database read): may this job's render be on the Mac right now?"""
    held = getattr(queue, "_serial_attempt_ids", None)
    return isinstance(held, frozenset) and job_id in held


@dataclass(frozen=True)
class SerialRecoveryAdapters:
    """Explicit caller-owned bounded readers for the original target. No settings activation."""

    authorized_target_id: str
    receipts: ReceiptReader
    publications: PublicationReader
    enabled: bool = False


def refresh_serial_projection(queue: JobQueue) -> None:
    """Caller owns the transition lock (or unpublished construction). Never hold the projection lock across I/O."""
    pending = pending_attempt_ids(queue.repository)
    with queue._lock:
        previous = queue._serial_attempt_ids
        queue._serial_attempt_ids = previous | pending  # fail closed if projection fails
    unreadable: set[str] = set()
    for job_id in previous | pending:
        try:
            row = queue.repository.get_job_model(job_id)
        except (AttemptConflict, TypeError, ValueError, sqlite3.Error):
            logger.exception("Serial attempt %s requires action; cannot project its row", job_id)
            unreadable.add(job_id)
            continue
        if row is not None:
            with queue._lock:
                job = queue._jobs.get(job_id) or row
                queue._project_locked(job, row)
    with queue._lock:
        queue._serial_attempt_ids = pending | unreadable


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
