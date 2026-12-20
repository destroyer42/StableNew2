"""Attempt operations on JobRepository's existing transaction and job row.

This is a repository implementation facet, never an independent connection,
store, queue, lock, worker or lifecycle authority.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import TYPE_CHECKING, Any

from src.queue.serial_attempt import (
    AttemptAcknowledgement,
    AttemptConflict,
    AttemptIdentity,
    AttemptReceipt,
    AttemptState,
    SerialAttempt,
)

if TYPE_CHECKING:
    from src.queue.job_model import Job
    from src.queue.job_repository import JobRepository


KEY = "serial_attempt"


def has_serial_attempt(raw: str) -> bool:
    # Invalid/future marked records must not disappear into legacy recovery.
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        if KEY in str(raw):
            return True
        return False
    return isinstance(data, dict) and KEY in data


def pending_attempt_ids(repository: JobRepository) -> frozenset[str]:
    """Include malformed/future markers without parsing them into ordinary jobs."""
    with repository._reader() as connection:
        rows = connection.execute(
            "SELECT job_id, execution_metadata FROM jobs WHERE status = 'running'"
        )
        return frozenset(
            row["job_id"] for row in rows if has_serial_attempt(row["execution_metadata"])
        )


def owns_serial_attempt(repository: JobRepository, job_id: str) -> bool:
    """A marked row must never enter local cancellation or close replay, even with a stale projection."""
    with repository._reader() as connection:
        row = connection.execute(
            "SELECT execution_metadata FROM jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
        return row is not None and has_serial_attempt(row["execution_metadata"])


def _metadata(raw: str) -> dict[str, Any]:
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise AttemptConflict("Malformed execution metadata")
        return data
    except (TypeError, ValueError) as exc:
        raise AttemptConflict("Malformed execution metadata") from exc


def guard_attempt_write(
    raw: str, candidate: SerialAttempt | None, fence: SerialAttempt | None = None
) -> None:
    if not has_serial_attempt(raw):
        if candidate is not None or fence is not None:
            raise AttemptConflict("Attempt creation requires the dedicated repository operation")
        return
    stored = SerialAttempt.from_dict(_metadata(raw)[KEY])
    if fence is None or stored != fence or candidate != fence.finish():
        raise AttemptConflict("Attempt-owned row requires fenced reconciliation")


def guard_serial_claim(connection: sqlite3.Connection, job_id: str) -> None:
    rows = connection.execute(
        "SELECT execution_metadata FROM jobs WHERE status = 'running' AND job_id != ?", (job_id,)
    )
    if any(has_serial_attempt(row["execution_metadata"]) for row in rows):
        raise AttemptConflict("Serial attempt still owns the render slot")


def _row(connection: sqlite3.Connection, job_id: str) -> sqlite3.Row:
    row = connection.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
    if not isinstance(row, sqlite3.Row):
        raise AttemptConflict("Unknown attempt job")
    return row


def _read(row: sqlite3.Row) -> SerialAttempt:
    metadata = _metadata(row["execution_metadata"])
    if KEY not in metadata:
        raise AttemptConflict("Job has no serial attempt")
    attempt = SerialAttempt.from_dict(metadata[KEY])
    if (
        attempt.identity.job_id != row["job_id"]
        or attempt.identity.njr_fingerprint != row["njr_fingerprint"]
    ):
        raise AttemptConflict("Attempt does not match its immutable job")
    terminal = {AttemptState.COMPLETED: "completed", AttemptState.FAILED: "failed"}
    if row["status"] != terminal.get(attempt.state, "running"):
        raise AttemptConflict("Attempt and job status disagree")
    return attempt


def read_attempt(repository: JobRepository, job_id: str) -> SerialAttempt:
    with repository._reader() as connection:
        return _read(_row(connection, job_id))


def _write(connection: sqlite3.Connection, row: sqlite3.Row, attempt: SerialAttempt) -> None:
    metadata = _metadata(row["execution_metadata"])
    metadata[KEY] = attempt.to_dict()
    connection.execute(
        "UPDATE jobs SET execution_metadata = ?, updated_at = ? WHERE job_id = ?",
        (
            json.dumps(metadata, sort_keys=True, separators=(",", ":")),
            datetime.utcnow().isoformat(),
            row["job_id"],
        ),
    )


def begin_attempt(repository: JobRepository, identity: AttemptIdentity) -> SerialAttempt:
    with repository.transaction() as connection:
        row = _row(connection, identity.job_id)
        if row["status"] != "running" or row["njr_fingerprint"] != identity.njr_fingerprint:
            raise AttemptConflict("Attempt requires the claimed immutable job")
        if has_serial_attempt(row["execution_metadata"]):
            raise AttemptConflict("Job already owns an attempt; reconcile it")
        if (
            connection.execute("SELECT COUNT(*) FROM jobs WHERE status = 'running'").fetchone()[0]
            != 1
        ):
            raise AttemptConflict("Another job owns the render slot")
        attempt = SerialAttempt(identity)
        _write(connection, row, attempt)
        return attempt


def advance_attempt(
    repository: JobRepository,
    expected: SerialAttempt,
    evidence: AttemptAcknowledgement | AttemptReceipt | None = None,
) -> SerialAttempt:
    """None records dispatch intent. Evidence records ack/receipt. No I/O inside the lock."""
    with repository.transaction() as connection:
        row = _row(connection, expected.identity.job_id)
        current = _read(row)
        if current != expected:
            raise AttemptConflict("Stale attempt revision")
        if evidence is None:
            updated = current.dispatch_intent()
        elif isinstance(evidence, AttemptAcknowledgement):
            updated = current.acknowledge(evidence)
        elif isinstance(evidence, AttemptReceipt):
            updated = current.observe(evidence)
        else:
            raise AttemptConflict("Unknown attempt evidence")
        if updated != current:
            _write(connection, row, updated)
        return updated


def finish_attempt(
    repository: JobRepository, expected: SerialAttempt, result: dict[str, Any]
) -> Job:
    """Trusted collector result, identity-bound; attempt + History commit together."""
    from src.queue.job_model import JobStatus

    with repository.transaction() as connection:
        row = _row(connection, expected.identity.job_id)
        current = _read(row)
        if current.state in {AttemptState.COMPLETED, AttemptState.FAILED}:
            if current != expected or repository._read_result(row, connection) != result:
                raise AttemptConflict("Conflicting completed publication")
            return repository._row_to_job(row, connection)
        if current != expected:
            raise AttemptConflict("Stale publication revision")
        finished = current.finish()
        assert current.receipt is not None
        success = finished.state == AttemptState.COMPLETED
        if (
            result.get("success") is not success
            or result.get("run_id") != current.identity.job_id
            or result.get(KEY) != current.receipt.to_dict()
        ):
            raise AttemptConflict("Publication does not match the receipt")
        job = repository._row_to_job(row, connection)
        job.execution_metadata.serial_attempt = finished
        status = JobStatus.COMPLETED if success else JobStatus.FAILED
        committed, entry = repository._apply_transition(
            connection,
            job,
            status,
            expected_status=JobStatus.RUNNING,
            serial_attempt_fence=current,
            result=result,
            error_message=None if success else "External attempt reported failure",
        )
    repository._emit(entry)
    return committed
