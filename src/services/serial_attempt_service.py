"""Explicit opt-in lifecycle seam; no transport or process control."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol

from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import (
    IMAGE_TARGET,
    AttemptAcknowledgement,
    AttemptConflict,
    AttemptIdentity,
    AttemptReceipt,
    AttemptState,
    ReceiptOutcome,
    SerialAttempt,
)
from src.queue.serial_attempt_repository import (
    advance_attempt,
    begin_attempt,
    finish_attempt,
    read_attempt,
    read_binding_snapshot,
)


class RecoveryAction(str, Enum):
    ACTION_REQUIRED = "action_required"
    READ_RECEIPT = "read_receipt"
    VALIDATE_PUBLICATION = "validate_publication"
    TERMINAL = "terminal"


@dataclass(frozen=True)
class AttemptRecovery:
    attempt: SerialAttempt
    action: RecoveryAction
    automatic_resubmit: bool = False


class ReceiptReader(Protocol):
    """Future authenticated read adapter must bind both target and exact prompt."""

    def read_receipt(self, acknowledgement: AttemptAcknowledgement) -> AttemptReceipt | None: ...


class PublicationReader(Protocol):
    """Trusted canonical collector seam, NOT proof supplied by a remote target.

    Read/validate an already published local artifact set against this receipt.
    Return canonical result only after content, manifest and lineage verification;
    None means incomplete. No download, encode, publish or cleanup in this method.
    SerialResultCollector supplies this validation; recovery never invokes collection.
    """

    def read_validated_publication(self, receipt: AttemptReceipt) -> dict[str, Any] | None: ...


class SerialAttemptService:
    """Explicit temporary composition only; there is no dispatch method."""

    def __init__(
        self, repository: JobRepository, *, authorized_target_id: str, enabled: bool = False
    ) -> None:
        if enabled is not True:
            raise AttemptConflict("Serial pilot lifecycle is disabled")
        self._repository = repository
        self._target_id = authorized_target_id

    def _authorize(self, attempt: SerialAttempt) -> None:
        if attempt.identity.target_id != self._target_id:
            raise AttemptConflict("Reconnect requires the originally authorized target")

    def bind(self, job_id: str, attempt_id: str) -> AttemptIdentity:
        """Derive identity only from the stored job, never a live queue projection. The target picks the binder."""
        snapshot = read_binding_snapshot(self._repository, job_id)
        if self._target_id == IMAGE_TARGET:
            from src.services.mac_image_consent import bind_mac_image

            return bind_mac_image(snapshot, job_id, attempt_id).identity
        from src.video.serial_attempt_binding import bind_fixture

        return bind_fixture(snapshot, job_id, attempt_id, self._target_id)

    def _verify_binding(self, identity: AttemptIdentity) -> None:
        if self.bind(identity.job_id, identity.attempt_id) != identity:
            raise AttemptConflict("Frozen pilot identity mismatch")

    def begin(self, identity: AttemptIdentity) -> SerialAttempt:
        self._authorize(SerialAttempt(identity))
        self._verify_binding(identity)
        return begin_attempt(self._repository, identity)

    def record_dispatch_intent(self, expected: SerialAttempt) -> SerialAttempt:
        self._authorize(expected)
        self._verify_binding(expected.identity)
        return advance_attempt(self._repository, expected)

    def acknowledge(
        self, expected: SerialAttempt, acknowledgement: AttemptAcknowledgement
    ) -> SerialAttempt:
        self._authorize(expected)
        return advance_attempt(self._repository, expected, acknowledgement)

    def recovery(self, job_id: str) -> AttemptRecovery:
        """Read-only, including on close/reopen. Never requeue, retry or cancel."""
        attempt = read_attempt(self._repository, job_id)
        self._authorize(attempt)
        actions = {
            AttemptState.ACKNOWLEDGED: RecoveryAction.READ_RECEIPT,
            AttemptState.RECEIPT_READY: RecoveryAction.VALIDATE_PUBLICATION,
            AttemptState.COMPLETED: RecoveryAction.TERMINAL,
            AttemptState.FAILED: RecoveryAction.TERMINAL,
            AttemptState.RELEASED: RecoveryAction.TERMINAL,
        }
        return AttemptRecovery(attempt, actions.get(attempt.state, RecoveryAction.ACTION_REQUIRED))

    def reconcile(
        self, job_id: str, receipts: ReceiptReader, publications: PublicationReader
    ) -> AttemptRecovery:
        """Read external evidence; persist locally only at revision-fenced commit points.

        A read exception, absent receipt or missing publication keeps the slot.
        Callers reload after a race, never replay the attempted operation blindly.
        """
        projection = self.recovery(job_id)
        attempt = projection.attempt
        if projection.action == RecoveryAction.READ_RECEIPT:
            assert attempt.acknowledgement is not None
            receipt = receipts.read_receipt(attempt.acknowledgement)
            if receipt is None:
                return projection
            attempt = advance_attempt(self._repository, attempt, receipt)
        if attempt.state == AttemptState.RECEIPT_READY:
            assert attempt.receipt is not None
            if attempt.receipt.outcome == ReceiptOutcome.FAILED:
                result: dict[str, Any] | None = {
                    "success": False,
                    "run_id": job_id,
                    "serial_attempt": attempt.receipt.to_dict(),
                }
            else:
                result = publications.read_validated_publication(attempt.receipt)
            if result is not None:
                finish_attempt(self._repository, attempt, result)
        return self.recovery(job_id)
