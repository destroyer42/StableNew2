"""What a start does with the jobs the app was running when it crashed, was killed or was forced to exit.

A job runs again by itself only when its row proves that it had made nothing yet and that no backend can still be working
on it. Everything else is failed and waits for the operator, with its outputs kept. This runs before the queue exists, so
nothing is ever replayed inside a running application.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime
from typing import Any

from src.queue import serial_attempt_repository as serial
from src.queue.execution_metadata import execution_metadata_from_dict, execution_metadata_to_dict
from src.queue.interrupt_marks import MAX_INTERRUPTIONS
from src.queue.job_history_store import (
    CRASH_REQUEUE_CONTROL_ACTION,
    INTERRUPTED_RESTART_ACTION_REQUIRED,
)
from src.queue.job_model import JobExecutionMetadata
from src.utils.error_envelope_v2 import (
    UnifiedErrorEnvelope,
    deserialize_envelope,
    serialize_envelope,
)

logger = logging.getLogger(__name__)

AMBIGUOUS_MESSAGE = (
    "StableNew exited while this job was running. Its generation outcome may be ambiguous, so it was not "
    "automatically replayed. Inspect available artifacts/backend state, then use Replay Job if you intentionally "
    "want to run it again."
)
AMBIGUOUS_REMEDIATION = "Inspect available artifacts and backend state, then use Replay Job only if you intentionally want a new execution."
TWICE_MESSAGE = (
    f"StableNew stopped {MAX_INTERRUPTIONS} times while this job was running, so the job was not started again. It may "
    "be what stops the app. Use Replay Job if you want to try it once more."
)
TWICE_REMEDIATION = "Use Replay Job only if you want to risk another run."


def recover_interrupted_jobs(connection: sqlite3.Connection) -> int:
    """Settle every ``running`` row inside the caller's transaction; returns how many there were."""
    _count_forced_exits(connection)
    rows = connection.execute(
        "SELECT job_id, execution_metadata, error_envelope FROM jobs WHERE status = 'running'"
    ).fetchall()
    # Preserve pilot ownership BEFORE ordinary interrupted-job recovery.
    # Unknown versions remain protected too; explicit reconciliation fails closed.
    rows = [row for row in rows if not serial.has_serial_attempt(row["execution_metadata"])]
    for row in rows:
        metadata = _metadata(row)
        marks = metadata.interrupt
        if marks is None:
            _fail(connection, row, metadata, AMBIGUOUS_MESSAGE, AMBIGUOUS_REMEDIATION)
            continue
        marks.interruptions += 1
        marks.closing = False
        if not marks.made_nothing_for_certain or metadata.stage_checkpoints:
            _fail(connection, row, metadata, AMBIGUOUS_MESSAGE, AMBIGUOUS_REMEDIATION)
        elif marks.interruptions >= MAX_INTERRUPTIONS:
            _fail(connection, row, metadata, TWICE_MESSAGE, TWICE_REMEDIATION)
        else:
            _put_back(connection, row, metadata)
    if rows:
        serial.release_writer(connection)
    return len(rows)


def _count_forced_exits(connection: sqlite3.Connection) -> None:
    """A job the close put back, whose worker then never returned, was interrupted as much as by a crash.

    The forced exit could not write that down (``repository_forced_close``), so the row is still ``queued``.
    """
    rows = connection.execute(
        "SELECT job_id, execution_metadata, error_envelope FROM jobs WHERE status = 'queued' "
        "AND execution_metadata LIKE '%\"closing\"%true%'"
    ).fetchall()
    for row in rows:
        metadata = _metadata(row)
        marks = metadata.interrupt
        if marks is None or not marks.closing:
            continue
        marks.closing = False
        marks.interruptions += 1
        if marks.interruptions >= MAX_INTERRUPTIONS:
            _fail(connection, row, metadata, TWICE_MESSAGE, TWICE_REMEDIATION)
        else:
            connection.execute(
                "UPDATE jobs SET execution_metadata = ? WHERE job_id = ?",
                (_dump(execution_metadata_to_dict(metadata)), row["job_id"]),
            )


def _put_back(
    connection: sqlite3.Connection, row: sqlite3.Row, metadata: JobExecutionMetadata
) -> None:
    """``queued`` again in its old place: ``queue_order`` was never changed by the claim and is not changed here."""
    metadata.last_control_action = CRASH_REQUEUE_CONTROL_ACTION
    metadata.return_to_queue_count += 1
    connection.execute(
        """
        UPDATE jobs SET status = 'queued', started_at = NULL, completed_at = NULL, updated_at = ?,
            progress = 0, eta_seconds = NULL, execution_metadata = ?, error_message = NULL,
            error_envelope = NULL
        WHERE job_id = ?
        """,
        (
            datetime.utcnow().isoformat(),
            _dump(execution_metadata_to_dict(metadata)),
            row["job_id"],
        ),
    )
    logger.warning(
        "QUEUE_JOB_REQUEUED_AFTER_CRASH | %s had made nothing yet and will run again", row["job_id"]
    )


def _fail(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    metadata: JobExecutionMetadata,
    message: str,
    remediation: str,
) -> None:
    metadata.last_control_action = "restart_interrupted_action_required"
    prior = deserialize_envelope(_load(row, "error_envelope", None))
    context: dict[str, Any] = {
        "recovery_identifier": INTERRUPTED_RESTART_ACTION_REQUIRED,
        "action_required": True,
        "generation_outcome": "ambiguous",
        "automatic_replay": False,
    }
    if prior is not None:
        context["prior_error_envelope"] = serialize_envelope(prior)
    envelope = UnifiedErrorEnvelope(
        error_type=INTERRUPTED_RESTART_ACTION_REQUIRED,
        subsystem="queue_recovery",
        severity="ERROR",
        message=message,
        cause=None,
        stack=prior.stack if prior is not None else "",
        job_id=str(row["job_id"]),
        stage=prior.stage if prior is not None else None,
        remediation=remediation,
        context=context,
        retry_info=prior.retry_info if prior is not None else None,
    )
    now = datetime.utcnow().isoformat()
    connection.execute(
        """
        UPDATE jobs SET status = 'failed', completed_at = ?, updated_at = ?,
            execution_metadata = ?, error_message = ?, error_envelope = ?
        WHERE job_id = ?
        """,
        (
            now,
            now,
            _dump(execution_metadata_to_dict(metadata)),
            message,
            _dump(serialize_envelope(envelope)),
            row["job_id"],
        ),
    )


def _metadata(row: sqlite3.Row) -> JobExecutionMetadata:
    return execution_metadata_from_dict(_load(row, "execution_metadata", {}))


def _load(row: sqlite3.Row, column: str, default: Any) -> Any:
    from src.queue.job_repository import _json_loads

    return _json_loads(row[column], default, column=column, row=row)


def _dump(value: Any) -> str:
    from src.queue.job_repository import _json_dumps

    return _json_dumps(value)
