"""Attempt operations on JobRepository's existing transaction and job row.

This is a repository implementation facet, never an independent connection,
store, queue, lock, worker or lifecycle authority.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any

from src.queue.serial_attempt import (
    CHOICE_KEY,
    CONSENT_KEY,
    IMAGE_TARGET,
    MAC_TARGETS,
    UNREADABLE,
    AttemptAcknowledgement,
    AttemptConflict,
    AttemptIdentity,
    AttemptReceipt,
    AttemptState,
    SerialAttempt,
    fixture_policy,
    read_choice,
)
from src.utils.njr_identity import fingerprint_of_serialized

if TYPE_CHECKING:
    from src.queue.job_model import Job, JobStatus
    from src.queue.job_repository import JobRepository


KEY = "serial_attempt"
# Existing v1 readers check this value for equality on writable open. This
# reserved value denotes v1 with pending work that older writers cannot own.
SERIAL_WRITER_VERSION = -150
#: Either mark makes a job another worker's. One with a damaged consent still has its choice, and the reverse.
_WORKER_KEYS = (f'"{CONSENT_KEY}":', f'"{CHOICE_KEY}":')
#: In the result of a job whose unreadable record the owner released: that record, as it was.
UNREADABLE_RECORD = "unreadable_attempt"


def _names_worker(snapshot: str) -> bool:
    return any(key in snapshot for key in _WORKER_KEYS)


def fence_writer(connection: sqlite3.Connection, snapshot: str | None = None) -> None:
    if snapshot is None or _names_worker(snapshot):
        connection.execute(
            "UPDATE repository_metadata SET value=? WHERE key='schema_version' AND value='1'",
            (str(SERIAL_WRITER_VERSION),),
        )


def release_writer(connection: sqlite3.Connection, snapshot: str | None = None) -> None:
    """Same transaction as the last terminal write, including pre-claim cancellation."""
    if snapshot is not None and not _names_worker(snapshot):
        return
    rows = connection.execute(
        "SELECT execution_metadata, njr_snapshot FROM jobs WHERE status IN ('running','queued')"
    )
    if any(has_serial_attempt(row[0]) or _names_worker(row[1]) for row in rows):
        return
    connection.execute(
        "UPDATE repository_metadata SET value='1' WHERE key='schema_version' AND value=?",
        (str(SERIAL_WRITER_VERSION),),
    )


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
    if fence is None or stored != fence or candidate is None:
        raise AttemptConflict("Attempt-owned row requires fenced reconciliation")
    released = candidate.state == AttemptState.RELEASED
    if candidate != (fence.release() if released else fence.finish()):
        raise AttemptConflict("Attempt-owned row requires fenced reconciliation")


def _snapshot_worker(row: sqlite3.Row) -> str:
    """The worker the stored job names. A job that names none is this PC's, but only when its text can be read."""
    try:
        job = json.loads(row["njr_snapshot"])["normalized_job"]
        provenance = job.get("provenance")
        metadata = provenance.get("metadata") if provenance is not None else None
        chosen = read_choice(metadata, row["job_id"])
    except (AttributeError, KeyError, TypeError, ValueError):
        return UNREADABLE
    if chosen == UNREADABLE or (metadata is not None and not isinstance(metadata, dict)):
        return UNREADABLE
    if chosen:
        return "mac"
    # A mark in a place where nobody looks for it is damage, not a job of this PC.
    return UNREADABLE if _names_worker(row["njr_snapshot"]) else "local"


def _row_worker(row: sqlite3.Row) -> str:
    """``local``, ``mac`` or ``UNREADABLE`` for a stored row. Both Mac routes are the one Mac."""
    named = _snapshot_worker(row)
    if named == UNREADABLE or not has_serial_attempt(row["execution_metadata"]):
        return named
    try:
        target = _read(row).identity.target_id
    except (AttributeError, KeyError, TypeError, ValueError, AttemptConflict):
        return UNREADABLE
    # An attempt is only ever another computer's, also for an offline fixture whose job names no worker.
    return "mac" if target in MAC_TARGETS else UNREADABLE


def _guard_worker_free(connection: sqlite3.Connection, job_id: str, worker: str) -> None:
    """At most one running row per worker. A row whose worker cannot be read counts for both."""
    for row in connection.execute(
        "SELECT * FROM jobs WHERE status = 'running' AND job_id != ?", (job_id,)
    ):
        if UNREADABLE in (worker, other := _row_worker(row)) or worker == other:
            raise AttemptConflict(f"Another job owns the render slot: {row['job_id']}")


def guard_serial_claim(connection: sqlite3.Connection, row: sqlite3.Row) -> None:
    """Inside the transaction that writes RUNNING, so no other connection can claim between check and write."""
    _guard_worker_free(connection, row["job_id"], _row_worker(row))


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
    terminal = {
        AttemptState.COMPLETED: "completed",
        AttemptState.FAILED: "failed",
        AttemptState.RELEASED: "failed",
    }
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


def _frozen_snapshot(row: sqlite3.Row) -> dict[str, Any]:
    if fingerprint_of_serialized(row["njr_snapshot"]) != row["njr_fingerprint"]:
        raise AttemptConflict("Stored job snapshot changed")
    try:
        snapshot = json.loads(row["njr_snapshot"])
        if not isinstance(snapshot, dict):
            raise AttemptConflict("Invalid stored snapshot")
        return snapshot
    except (TypeError, ValueError) as exc:
        raise AttemptConflict("Invalid stored snapshot") from exc


def read_binding_snapshot(repository: JobRepository, job_id: str) -> dict[str, Any]:
    with repository._reader() as connection:
        return _frozen_snapshot(_row(connection, job_id))


def _guard_target(row: sqlite3.Row, identity: AttemptIdentity) -> None:
    # Persistence backstop even for a direct reservation. Compilation and file
    # reads remain in the service, outside the transaction.
    snapshot = _frozen_snapshot(row)
    try:
        job = snapshot["normalized_job"]
        # A job that names a worker goes to that worker only. An offline fixture names none.
        if read_choice(job["provenance"]["metadata"], identity.job_id) not in (
            "",
            identity.target_id,
        ):
            raise AttemptConflict("Job names another worker")
        if identity.target_id == IMAGE_TARGET:
            consent = job["provenance"]["metadata"][CONSENT_KEY]
            stages = [item["stage_type"] for item in job["stages"] if item["enabled"]]
            if (consent["target"], consent["job_id"], stages) != (
                IMAGE_TARGET,
                identity.job_id,
                ["txt2img"],
            ):
                raise AttemptConflict("Job does not authorize a Mac picture")
            return
        (stage,) = job["stages"]
        for mirror in (job["workload"]["config"]["video_workflow"], stage["extra"]):
            policy = mirror["video_execution"]["admission_contract"]["target_policy"]
            if policy != fixture_policy(identity.target_id) or type(policy["version"]) is not int:
                raise AttemptConflict("Job does not authorize this pilot target")
    except (KeyError, TypeError, ValueError) as exc:
        raise AttemptConflict("Missing explicit pilot target") from exc


def begin_attempt(repository: JobRepository, identity: AttemptIdentity) -> SerialAttempt:
    with repository.transaction() as connection:
        row = _row(connection, identity.job_id)
        if row["status"] != "running" or row["njr_fingerprint"] != identity.njr_fingerprint:
            raise AttemptConflict("Attempt requires the claimed immutable job")
        _guard_target(row, identity)
        if has_serial_attempt(row["execution_metadata"]):
            raise AttemptConflict("Job already owns an attempt; reconcile it")
        target = identity.target_id
        _guard_worker_free(
            connection, identity.job_id, "mac" if target in MAC_TARGETS else UNREADABLE
        )
        attempt = SerialAttempt(identity)
        fence_writer(connection)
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
            _guard_target(row, current.identity)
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


def release_attempt(
    repository: JobRepository,
    expected: SerialAttempt,
    *,
    error_message: str = "Released by the owner after checking the Mac; not sent again",
) -> Job:
    """The owner looked at the Mac: end the attempt as a failed job. Never resends or requeues."""
    from src.queue.job_model import JobStatus

    with repository.transaction() as connection:
        row = _row(connection, expected.identity.job_id)
        if _read(row) != expected:
            raise AttemptConflict("Stale attempt revision")
        job = repository._row_to_job(row, connection)
        job.execution_metadata.serial_attempt = expected.release()
        committed, entry = repository._apply_transition(
            connection,
            job,
            JobStatus.FAILED,
            expected_status=JobStatus.RUNNING,
            serial_attempt_fence=expected,
            result={"success": False, "run_id": expected.identity.job_id},
            error_message=error_message,
        )
    repository._emit(entry)
    return committed


def withdraw_unsent(repository: JobRepository, job_id: str) -> bool:
    """Drop an attempt that never sent. The send mark is stored before the send, so ``PREPARED`` proves it."""
    with repository.transaction() as connection:
        row = _row(connection, job_id)
        if not has_serial_attempt(row["execution_metadata"]):
            return True
        if _read(row).state != AttemptState.PREPARED:
            return False
        _strip(connection, row)
        return True


def cancel_unsent(repository: JobRepository, job_id: str, reason: str) -> Job | None:
    """Cancel a running Mac job that was never sent, in one transaction; ``None`` when it was sent or has ended."""
    from src.queue.job_model import JobStatus

    return _end_run_unsent(repository, job_id, JobStatus.CANCELLED, error_message=reason)


def requeue_unsent(
    repository: JobRepository, job_id: str, action: str, *, closing: bool = False
) -> Job | None:
    """The same for a job that goes back to the queue; its ``queue_order`` stays. ``closing`` is an interrupt mark."""
    from src.queue.job_model import JobStatus

    def as_new(job: Job) -> None:
        job.progress, job.eta_seconds = 0.0, None
        job.error_message = job.error_envelope = job.result = None
        metadata = job.execution_metadata
        metadata.last_control_action = action
        metadata.return_to_queue_count += 1
        metadata.stage_checkpoints = []
        if metadata.interrupt is not None:
            metadata.interrupt.closing = closing

    return _end_run_unsent(repository, job_id, JobStatus.QUEUED, prepare=as_new)


def _end_run_unsent(
    repository: JobRepository,
    job_id: str,
    status: JobStatus,
    *,
    error_message: str | None = None,
    prepare: Callable[[Job], None] | None = None,
) -> Job | None:
    """End the run of a job that was never sent.

    A cancel and a send meet here: the send mark needs the ``PREPARED`` attempt this drops, and a new attempt needs a
    RUNNING row. Whichever commits first decides, so a job that left RUNNING here can no longer be sent.
    """
    from src.queue.job_model import JobStatus

    with repository.transaction() as connection:
        row = _row(connection, job_id)
        if row["status"] != "running":
            return None
        if has_serial_attempt(row["execution_metadata"]):
            if _read(row).state != AttemptState.PREPARED:
                return None
            _strip(connection, row)
        job = repository._row_to_job(_row(connection, job_id), connection)
        if prepare is not None:
            prepare(job)
        committed, entry = repository._apply_transition(
            connection,
            job,
            status,
            expected_status=JobStatus.RUNNING,
            error_message=error_message,
        )
    repository._emit(entry)
    return committed


def _strip(connection: sqlite3.Connection, row: sqlite3.Row) -> None:
    try:
        metadata = _metadata(row["execution_metadata"])
    except AttemptConflict:
        metadata = {}  # not JSON any more; the caller keeps the text
    metadata.pop(KEY, None)
    connection.execute(
        "UPDATE jobs SET execution_metadata = ?, updated_at = ? WHERE job_id = ?",
        (
            json.dumps(metadata, sort_keys=True, separators=(",", ":")),
            datetime.utcnow().isoformat(),
            row["job_id"],
        ),
    )


def release_unreadable(repository: JobRepository, job_id: str) -> Job:
    """The owner's second confirmation: end a job whose attempt record nobody can read. Never sent again.

    The old text stays in the job's result. Refused for a record that can be read: that has its own release.
    """
    from src.queue.job_model import JobStatus

    with repository.transaction() as connection:
        row = _row(connection, job_id)
        raw = str(row["execution_metadata"])
        if row["status"] != "running" or not has_serial_attempt(raw):
            raise AttemptConflict("There is no open Mac job to release")
        try:
            _read(row)
        except AttemptConflict:
            pass
        else:
            raise AttemptConflict("This record can be read; use the ordinary release")
        _strip(connection, row)
        job = repository._row_to_job(_row(connection, job_id), connection)
        committed, entry = repository._apply_transition(
            connection,
            job,
            JobStatus.FAILED,
            expected_status=JobStatus.RUNNING,
            result={"success": False, "run_id": job_id, UNREADABLE_RECORD: raw[:8000]},
            error_message="Released by the owner; StableNew could not read its record of the Mac job, so "
            "what the Mac did is unknown. Not sent again",
        )
    repository._emit(entry)
    return committed
