"""Transactional SQLite authority for StableNew job lifecycle state."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections import deque
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from src.pipeline.history_variation_marker import is_history_variation
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.queue import serial_attempt_repository as serial
from src.queue.execution_metadata import (
    execution_metadata_from_dict as _execution_metadata_from_dict,
)
from src.queue.execution_metadata import execution_metadata_to_dict as _execution_metadata_to_dict
from src.queue.history_query import HistoryPage, HistoryQuery, run_history_query
from src.queue.job_history_store import (
    INTERRUPTED_RESTART_ACTION_REQUIRED,
    BatchCandidatePage,
    BatchCandidateRow,
    JobHistoryEntry,
    JobHistoryStore,
    ReplayChildRow,
    RunEvidencePage,
    RunEvidenceRow,
)
from src.queue.job_model import Job, JobPriority, JobStatus
from src.queue.result_blocks import REFERENCE_MARKER, externalize, restore
from src.queue.serial_attempt import AttemptConflict, SerialAttempt
from src.utils.contention_lock import ContentionLock
from src.utils.error_envelope_v2 import (
    UnifiedErrorEnvelope,
    deserialize_envelope,
    serialize_envelope,
)
from src.utils.experiment_snapshot_ref import (
    snapshot_references,
    verify_snapshot_body,
)
from src.utils.njr_identity import (
    fingerprint_of_serialized,
    snapshot_envelope,
    snapshot_json,
)

logger = logging.getLogger(__name__)

#: Index that lets history/recent-job lists read the newest rows without scanning and sorting the whole table.
CREATED_AT_INDEX = "idx_jobs_created_at"

REPOSITORY_SCHEMA_VERSION = 1
# Every batch identity (Review, versioned descriptor, top-level) is stored under a JSON key of this name.
# Matching the key alone keeps the prefilter independent of the serializer's whitespace.
_BATCH_ID_MARKER = '"batch_id"'
#: Rowids examined on each side of a job when looking for its experiment siblings (an experiment has at most 4 arms
#: and is inserted in one transaction, so its rows are adjacent).
EXPERIMENT_SIBLING_WINDOW = 16
_IN_CHUNK = 400
#: Upper bound on the child rows one Review lineage read returns.
REVIEW_CHILD_LIMIT = 2000
_TERMINAL_STATUSES = {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED}
_ALLOWED_TRANSITIONS: dict[JobStatus, set[JobStatus]] = {
    JobStatus.QUEUED: {JobStatus.RUNNING, JobStatus.CANCELLED},
    JobStatus.RUNNING: {
        JobStatus.QUEUED,
        JobStatus.COMPLETED,
        JobStatus.FAILED,
        JobStatus.CANCELLED,
    },
    JobStatus.COMPLETED: set(),
    JobStatus.FAILED: set(),
    JobStatus.CANCELLED: set(),
}


def _newest_status_clause(statuses: Sequence[JobStatus]) -> tuple[str, tuple[str, ...]]:
    """``WHERE`` text and parameters for a newest-first ``rowid`` list filtered to ``statuses``.

    ``status`` is stored after ``njr_snapshot``, so testing it on a table row walks that row's overflow chain (about
    90 KB). Terminal rows are almost the whole table: filtering them through an index led by ``status`` then sorts
    every match by ``created_at``, and walking ``idx_jobs_created_at`` while testing each row read every newer queued
    job's snapshot first. So a terminal filter walks ``idx_jobs_created_at`` and excludes the *other* statuses by
    rowid, both from indexes alone. Non-terminal filters (QUEUED, RUNNING) match few rows and keep the status index.
    """

    if all(status in _TERMINAL_STATUSES for status in statuses):
        excluded = tuple(status.value for status in JobStatus if status not in statuses)
        marks = ",".join("?" for _ in excluded)
        return f" WHERE rowid NOT IN (SELECT rowid FROM jobs WHERE status IN ({marks}))", excluded
    wanted = tuple(status.value for status in statuses)
    return f" WHERE status IN ({','.join('?' for _ in wanted)})", wanted


class JobRepositoryError(RuntimeError):
    """Base error for durable repository operations."""


class JobConflictError(JobRepositoryError):
    """Raised when a job identity already represents different work."""


class InvalidLifecycleTransition(JobRepositoryError):
    """Raised when a lifecycle transition violates the canonical state machine."""


class JobStatusChanged(InvalidLifecycleTransition):
    """Raised when a guarded transition finds the job no longer in the status the caller expected."""

    def __init__(self, job_id: str, expected: JobStatus, actual: JobStatus) -> None:
        super().__init__(
            f"Job {job_id} is {actual.value}, not {expected.value}; the guarded transition was skipped"
        )
        self.job_id = job_id
        self.expected = expected
        self.actual = actual


def _json_dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


_INTEGRITY_ERRORS: deque[dict[str, str]] = deque(maxlen=200)
_INTEGRITY_LOCK = threading.Lock()


def recent_integrity_errors() -> list[dict[str, str]]:
    """Stored columns that could not be parsed since this process started (bounded; newest last)."""

    with _INTEGRITY_LOCK:
        return [dict(item) for item in _INTEGRITY_ERRORS]


def _json_loads(value: str | None, default: Any, *, column: str = "", row: Any = None) -> Any:
    """Parse a stored JSON column.

    An empty column is the default.  A column that is present but unparseable is *corrupt*: the default is still
    returned so one bad row cannot take the whole history down, but the corruption is logged and recorded
    (``recent_integrity_errors``) instead of passing as an empty value."""

    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError) as exc:
        job_id = ""
        try:
            if row is not None and "job_id" in row.keys():
                job_id = str(row["job_id"])
        except Exception:  # noqa: BLE001 - diagnostics must not raise
            job_id = ""
        _record_integrity_error(job_id, column, str(exc))
        return default


def _record_integrity_error(job_id: str, column: str, error: str) -> None:
    logger.error("Stored JSON is corrupt (job_id=%s column=%s): %s", job_id, column, error)
    with _INTEGRITY_LOCK:
        _INTEGRITY_ERRORS.append({"job_id": job_id, "column": column, "error": error[:200]})


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    return parsed.replace(tzinfo=None) if parsed.tzinfo is not None else parsed


def _canonical_snapshot(job: Job) -> tuple[dict[str, Any], NormalizedJobRecord]:
    from src.utils.snapshot_builder_v2 import normalized_job_from_snapshot

    snapshot = getattr(job, "snapshot", None)
    record = getattr(job, "_normalized_record", None)
    if not isinstance(record, NormalizedJobRecord):
        record = normalized_job_from_snapshot(snapshot or {})
    if not isinstance(record, NormalizedJobRecord):
        raise ValueError(f"Job {job.job_id!r} has no canonical NormalizedJobRecord snapshot")
    serialized_record = record.to_dict()
    if str(serialized_record.get("job_id") or "") != job.job_id:
        raise ValueError("Job identity does not match its immutable NJR snapshot")
    # Store the NJR in the established snapshot envelope so replay can use the
    # same strict reader after a process restart. Runtime state lives in columns.
    canonical = snapshot_envelope(job.job_id, serialized_record)
    return canonical, record


def _artifact_references(result: Mapping[str, Any] | None) -> list[str]:
    references: set[str] = set()

    def visit(value: Any, key: str = "") -> None:
        if isinstance(value, Mapping):
            for child_key, child in value.items():
                visit(child, str(child_key).lower())
            return
        if isinstance(value, (list, tuple)):
            for child in value:
                visit(child, key)
            return
        if isinstance(value, str) and value and ("path" in key or key.endswith("artifact")):
            references.add(value)

    visit(dict(result or {}))
    return sorted(references)


def _lineage(snapshot: Mapping[str, Any]) -> tuple[str | None, str | None]:
    normalized = snapshot.get("normalized_job")
    source = normalized.get("source") if isinstance(normalized, Mapping) else snapshot.get("source")
    if not isinstance(source, Mapping):
        return None, None
    parent_job = source.get("parent_job_id")
    parent_artifact = source.get("parent_artifact_id")
    return (
        str(parent_job) if parent_job else None,
        str(parent_artifact) if parent_artifact else None,
    )


@dataclass(frozen=True)
class _PreparedSubmission:
    """A job's canonical snapshot data, computed before any transaction opens."""

    job: Job
    serialized_snapshot: str
    fingerprint: str
    parent_job_id: str | None
    parent_artifact_id: str | None
    payload_summary: str
    #: Experiment snapshot hashes this job's NJR refers to by reference (LEARN-SNAPSHOT-914).
    snapshot_refs: frozenset[str] = frozenset()


class JobRepository(JobHistoryStore):
    """SQLite-backed job authority and queue/history projection source."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = Path(path) if str(path) != ":memory:" else None
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        # Fixed once: no per-read filesystem calls, and ``resolve`` could turn a mapped drive into a UNC path.
        self._read_uri = "" if self.path is None else f"{self.path.absolute().as_uri()}?mode=ro"
        self._lock = ContentionLock("job_repository")
        self._callbacks: list[Any] = []
        self._deferral = threading.local()
        self._connection = sqlite3.connect(
            str(self.path) if self.path is not None else ":memory:",
            timeout=10.0,
            isolation_level=None,
            check_same_thread=False,
        )
        self._connection.row_factory = sqlite3.Row
        self._configure()
        self._initialize_schema()

    def _configure(self) -> None:
        with self._lock:
            self._connection.execute("PRAGMA foreign_keys = ON")
            self._connection.execute("PRAGMA busy_timeout = 10000")
            if self.path is not None:
                self._connection.execute("PRAGMA journal_mode = WAL")
                self._connection.execute("PRAGMA synchronous = FULL")

    def _initialize_schema(self) -> None:
        with self.transaction() as connection:
            statements = (
                """
                CREATE TABLE IF NOT EXISTS repository_metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    njr_snapshot TEXT NOT NULL,
                    njr_fingerprint TEXT NOT NULL,
                    priority INTEGER NOT NULL,
                    queue_order INTEGER NOT NULL,
                    status TEXT NOT NULL CHECK (
                        status IN ('queued', 'running', 'completed', 'failed', 'cancelled')
                    ),
                    created_at TEXT NOT NULL,
                    queued_at TEXT NOT NULL,
                    started_at TEXT,
                    completed_at TEXT,
                    updated_at TEXT NOT NULL,
                    progress REAL NOT NULL DEFAULT 0.0,
                    eta_seconds REAL,
                    worker_id TEXT,
                    run_mode TEXT NOT NULL,
                    source TEXT NOT NULL,
                    prompt_source TEXT NOT NULL,
                    prompt_pack_id TEXT,
                    randomizer_metadata TEXT NOT NULL,
                    variant_index INTEGER,
                    variant_total INTEGER,
                    execution_metadata TEXT NOT NULL,
                    error_message TEXT,
                    error_envelope TEXT,
                    result_json TEXT,
                    artifact_references TEXT NOT NULL,
                    parent_job_id TEXT,
                    parent_artifact_id TEXT,
                    payload_summary TEXT NOT NULL
                )
                """,
                """
                CREATE INDEX IF NOT EXISTS idx_jobs_runnable
                    ON jobs(status, priority DESC, queue_order ASC)
                """,
                """
                CREATE INDEX IF NOT EXISTS idx_jobs_terminal
                    ON jobs(status, completed_at DESC)
                """,
                """
                CREATE TABLE IF NOT EXISTS legacy_imports (
                    source_fingerprint TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    record_fingerprint TEXT NOT NULL,
                    imported_at TEXT NOT NULL,
                    PRIMARY KEY(source_fingerprint, job_id),
                    FOREIGN KEY(job_id) REFERENCES jobs(job_id)
                )
                """,
                # LEARN-SNAPSHOT-914: one row per frozen Learning experiment, referenced by hash from job NJRs.
                # Additive and idempotent (no schema_version change, existing rows untouched); rows are only ever
                # inserted, in the admitting transaction. ``DROP TABLE experiment_snapshots`` undoes it only while no
                # job refers to a snapshot by hash.
                """
                CREATE TABLE IF NOT EXISTS experiment_snapshots (
                    sha256 TEXT PRIMARY KEY,
                    snapshot_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """,
                # KEEP-SPACE: records a job result repeats, stored once by hash (see ``result_blocks``). Additive and
                # idempotent like the table above; rows are only inserted, in the transaction that writes the result.
                """
                CREATE TABLE IF NOT EXISTS result_blocks (
                    sha256 TEXT PRIMARY KEY,
                    block_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """,
            )
            for statement in statements:
                connection.execute(statement)
            connection.execute(
                "INSERT OR IGNORE INTO repository_metadata(key, value) VALUES (?, ?)",
                ("schema_version", str(REPOSITORY_SCHEMA_VERSION)),
            )
            version = connection.execute(
                "SELECT value FROM repository_metadata WHERE key = 'schema_version'"
            ).fetchone()
            if version is None or int(version["value"]) not in (REPOSITORY_SCHEMA_VERSION, serial.SERIAL_WRITER_VERSION):
                raise JobRepositoryError(
                    f"Unsupported job repository schema: {version['value'] if version else 'missing'}"
                )
            self._ensure_created_at_index(connection)

    @staticmethod
    def _ensure_created_at_index(connection: sqlite3.Connection) -> None:
        """Create ``idx_jobs_created_at`` once.

        Additive and idempotent: it changes no rows and no schema version, and ``DROP INDEX idx_jobs_created_at``
        undoes it. Without it every ``ORDER BY created_at DESC`` list reads and sorts the whole table, which on a
        multi-gigabyte repository cost seconds per call at startup. The first open of an existing repository pays
        for one table pass, so say so in the log.
        """

        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = ?", (CREATED_AT_INDEX,)
        ).fetchone()
        if exists is not None:
            return
        started = time.perf_counter()
        logger.info("Building %s (one-time; speeds up history and startup)", CREATED_AT_INDEX)
        connection.execute(f"CREATE INDEX IF NOT EXISTS {CREATED_AT_INDEX} ON jobs(created_at DESC)")
        logger.info("Built %s in %.1fs", CREATED_AT_INDEX, time.perf_counter() - started)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                yield self._connection
            except Exception:
                self._connection.rollback()
                raise
            else:
                self._connection.commit()

    @contextmanager
    def _reader(self) -> Iterator[sqlite3.Connection]:
        """The connection for a UI or projection read, which must never make a queue write wait (PERF-LOCKS).

        A file repository reads on its own short-lived read-only connection without the shared lock: a WAL reader
        sees the committed state and never blocks the writer. ``:memory:`` has only the shared connection. Not for
        use inside ``transaction()``, whose uncommitted rows another connection cannot see. Callers on the Tk thread
        must still run the read on a worker.
        """

        if self.path is None:
            with self._lock:
                yield self._connection
            return
        connection = sqlite3.connect(self._read_uri, uri=True, timeout=10.0)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def close_leaving_interrupted(self, running: Job) -> None:
        """Close for a forced exit, leaving a job whose worker never stopped the way a crash leaves it.

        ``running`` is the job as it was before the application close re-queued it. Its row goes back to ``running``,
        so the next start records it with ``recover_interrupted_jobs`` like any crash. Both writes happen under the
        repository lock, so a worker that returns late finds the database closed.
        """

        with self._lock:
            try:
                with self.transaction() as connection:
                    self._apply_transition(
                        connection, running, JobStatus.RUNNING, expected_status=JobStatus.QUEUED
                    )
            except JobStatusChanged:
                pass  # it finished or was cancelled after all: that record stands
            except Exception:  # noqa: BLE001 - the database is still closed, and the process still ends
                logger.exception("Cannot record %s as interrupted; it stays queued", running.job_id)
            self._connection.close()

    @classmethod
    def open_read_only(cls, path: str | Path) -> JobRepository:
        """An existing repository for lookups only: ``mode=ro``, so no schema change and no write (DATA-HOLES)."""

        reader = cls.__new__(cls)
        reader.path = Path(path)
        reader._read_uri = f"{reader.path.absolute().as_uri()}?mode=ro"
        reader._lock = ContentionLock("job_repository_reader")
        reader._callbacks = []
        reader._deferral = threading.local()
        reader._connection = sqlite3.connect(
            f"file:{reader.path.resolve().as_posix()}?mode=ro",
            uri=True,
            timeout=10.0,
            check_same_thread=False,
        )
        reader._connection.row_factory = sqlite3.Row
        return reader

    def __enter__(self) -> JobRepository:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    @property
    def schema_version(self) -> int:
        return REPOSITORY_SCHEMA_VERSION

    @staticmethod
    def read_diagnostics_projection(path: str | Path) -> list[dict[str, Any]]:
        """Read a bounded, non-mutating diagnostics projection from an existing repository."""
        repository_path = Path(path)
        uri = f"file:{repository_path.resolve().as_posix()}?mode=ro"
        connection = sqlite3.connect(uri, uri=True)
        connection.row_factory = sqlite3.Row
        try:
            rows = connection.execute(
                """
                SELECT job_id, status, priority, created_at, started_at, updated_at,
                       progress, run_mode, source, prompt_source, prompt_pack_id,
                       error_message
                FROM jobs ORDER BY queue_order ASC
                """
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            connection.close()

    @staticmethod
    def read_snapshots_for_jobs(path: str | Path, job_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        """The stored NJR snapshots of ``job_ids`` from an existing repository, read-only (LEARN-JOIN).

        Primary-key lookups in bounded chunks on a short-lived ``mode=ro`` connection: no schema change, no write,
        no shared lock (a WAL reader never blocks the writer). Unknown ids and unparseable snapshots are absent.
        """

        ids = list(dict.fromkeys(job_ids))
        if not ids:
            return {}
        uri = f"file:{Path(path).resolve().as_posix()}?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=10.0)
        found: dict[str, dict[str, Any]] = {}
        try:
            for start in range(0, len(ids), _IN_CHUNK):
                chunk = ids[start : start + _IN_CHUNK]
                marks = ",".join("?" for _ in chunk)
                for job_id, text in connection.execute(
                    f"SELECT job_id, njr_snapshot FROM jobs WHERE job_id IN ({marks})", tuple(chunk)
                ):
                    snapshot = _json_loads(text, None, column="njr_snapshot")
                    if isinstance(snapshot, dict):
                        found[str(job_id)] = snapshot
        finally:
            connection.close()
        return found

    @staticmethod
    def read_created_at_for_jobs(path: str | Path, job_ids: Sequence[str]) -> dict[str, str]:
        """The ``created_at`` of ``job_ids`` from an existing repository, read-only (LEARN-LOOP journal).

        The same bounded primary-key read as :meth:`read_snapshots_for_jobs`; unknown ids are absent.
        """

        ids = list(dict.fromkeys(job_ids))
        if not ids:
            return {}
        uri = f"file:{Path(path).resolve().as_posix()}?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=10.0)
        found: dict[str, str] = {}
        try:
            for start in range(0, len(ids), _IN_CHUNK):
                chunk = ids[start : start + _IN_CHUNK]
                marks = ",".join("?" for _ in chunk)
                for job_id, created in connection.execute(
                    f"SELECT job_id, created_at FROM jobs WHERE job_id IN ({marks})", tuple(chunk)
                ):
                    found[str(job_id)] = str(created or "")
        finally:
            connection.close()
        return found

    @staticmethod
    def iter_phone_control_snapshots(
        path: str | Path, since: str
    ) -> Iterator[tuple[str, dict[str, Any]]]:
        """NJR snapshots of the jobs that carry a ``phone_control`` block, read-only (PHONE-AI-RESULTS).

        Only jobs created on or after ``since`` (ISO date) are read, through the created-at index, on a short-lived
        ``mode=ro`` connection; call it from a worker.
        """

        uri = f"file:{Path(path).resolve().as_posix()}?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=10.0)
        try:
            for job_id, text in connection.execute(
                "SELECT job_id, njr_snapshot FROM jobs WHERE created_at >= ?"
                " AND instr(njr_snapshot, ?) > 0",
                (since, '"phone_control"'),
            ):
                snapshot = _json_loads(text, None, column="njr_snapshot")
                if isinstance(snapshot, dict):
                    yield str(job_id), snapshot
        finally:
            connection.close()

    @staticmethod
    def iter_results_for_jobs(
        path: str | Path, job_ids: Sequence[str]
    ) -> Iterator[tuple[str, Any]]:
        """The stored results of ``job_ids``, read-only, with repeated records put back (PHONE-AI-RESULTS).

        The same bounded primary-key read as :meth:`read_snapshots_for_jobs`; a job without a result is absent.
        """

        ids = list(dict.fromkeys(job_ids))
        if not ids:
            return
        uri = f"file:{Path(path).resolve().as_posix()}?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=10.0)

        def lookup(digest: str) -> str | None:
            row = connection.execute(
                "SELECT block_json FROM result_blocks WHERE sha256 = ?", (digest,)
            ).fetchone()
            return None if row is None else str(row[0])

        try:
            for start in range(0, len(ids), _IN_CHUNK):
                chunk = ids[start : start + _IN_CHUNK]
                marks = ",".join("?" for _ in chunk)
                rows = connection.execute(
                    f"SELECT job_id, result_json FROM jobs WHERE job_id IN ({marks})", tuple(chunk)
                ).fetchall()
                for job_id, text in rows:
                    result = _json_loads(text, None, column="result_json")
                    if result is None:
                        continue
                    if REFERENCE_MARKER in str(text):
                        result = restore(result, lookup, lambda _digest, _reason: None)
                    yield str(job_id), result
        finally:
            connection.close()

    def _prepare_submission(self, job: Job) -> _PreparedSubmission:
        """Canonical snapshot, fingerprint and lineage for one job (no database access)."""

        if job.execution_metadata.serial_attempt is not None:
            raise AttemptConflict("Attempts must be created after the canonical claim")
        snapshot, record = _canonical_snapshot(job)
        serialized_snapshot = snapshot_json(snapshot)
        parent_job_id, parent_artifact_id = _lineage(snapshot)
        workload = getattr(record, "workload", None)
        return _PreparedSubmission(
            job=job,
            serialized_snapshot=serialized_snapshot,
            fingerprint=fingerprint_of_serialized(serialized_snapshot),
            parent_job_id=parent_job_id,
            parent_artifact_id=parent_artifact_id,
            payload_summary=f"{record.positive_prompt[:64]} | {record.base_model}",
            snapshot_refs=frozenset(
                snapshot_references(
                    (getattr(workload, "metadata", None), getattr(record.provenance, "metadata", None))
                )
            ),
        )

    def _insert_job_submission(
        self,
        connection: sqlite3.Connection,
        prepared: _PreparedSubmission,
        queue_order: int,
    ) -> None:
        """Conflict-check and insert one new job on the caller's open transaction."""

        job = prepared.job
        serial.fence_writer(connection, prepared.serialized_snapshot)
        existing = connection.execute(
            "SELECT njr_fingerprint FROM jobs WHERE job_id = ?", (job.job_id,)
        ).fetchone()
        if existing is not None:
            if existing["njr_fingerprint"] == prepared.fingerprint:
                raise JobConflictError(f"Job {job.job_id!r} has already been submitted")
            raise JobConflictError(f"Job identity conflict for {job.job_id!r}")
        created = _iso(job.created_at) or datetime.utcnow().isoformat()
        connection.execute(
            """
            INSERT INTO jobs (
                job_id, njr_snapshot, njr_fingerprint, priority, queue_order, status,
                created_at, queued_at, started_at, completed_at, updated_at,
                progress, eta_seconds, worker_id, run_mode, source, prompt_source,
                prompt_pack_id, randomizer_metadata, variant_index, variant_total,
                execution_metadata, error_message, error_envelope, result_json,
                artifact_references, parent_job_id, parent_artifact_id, payload_summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                      ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job.job_id,
                prepared.serialized_snapshot,
                prepared.fingerprint,
                int(job.priority),
                int(queue_order),
                job.status.value,
                created,
                created,
                _iso(job.started_at),
                _iso(job.completed_at),
                _iso(job.updated_at) or created,
                float(job.progress),
                job.eta_seconds,
                str(job.worker_id) if job.worker_id is not None else None,
                job.run_mode,
                job.source,
                job.prompt_source,
                job.prompt_pack_id,
                _json_dumps(job.randomizer_metadata or {}),
                job.variant_index,
                job.variant_total,
                _json_dumps(_execution_metadata_to_dict(job.execution_metadata)),
                job.error_message,
                _json_dumps(serialize_envelope(job.error_envelope))
                if job.error_envelope is not None
                else None,
                self._stored_result(connection, job.result),
                _json_dumps(_artifact_references(job.result)),
                prepared.parent_job_id,
                prepared.parent_artifact_id,
                prepared.payload_summary,
            ),
        )

    def record_job_submissions(
        self,
        jobs: Sequence[Job],
        *,
        experiment_snapshots: Mapping[str, str] | None = None,
    ) -> None:
        """Durably admit a whole batch in ONE SQLite transaction (all or none).

        Any failure (a conflict with an existing or earlier-in-batch identity, a write error)
        rolls back every row of this call and leaves pre-existing rows untouched.  Callbacks run
        only after the commit, so nothing is announced for a failed batch.

        ``experiment_snapshots`` maps a frozen experiment's SHA-256 to its canonical JSON. Each body is verified and
        inserted once (insert-or-ignore) in the same transaction; a job whose NJR refers to a snapshot hash that is
        neither supplied nor already stored is refused, so no admitted job points at a missing body.
        """

        batch = [self._prepare_submission(job) for job in jobs]
        if not batch:
            return
        bodies = dict(experiment_snapshots or {})
        for digest, body in bodies.items():
            verify_snapshot_body(digest, body)
        with self.transaction() as connection:
            created = datetime.utcnow().isoformat()
            for digest, body in bodies.items():
                connection.execute(
                    "INSERT OR IGNORE INTO experiment_snapshots(sha256, snapshot_json, created_at) VALUES (?, ?, ?)",
                    (digest, body, created),
                )
            for digest in sorted(set().union(*(prepared.snapshot_refs for prepared in batch))):
                stored = connection.execute(
                    "SELECT 1 FROM experiment_snapshots WHERE sha256 = ?", (digest,)
                ).fetchone()
                if stored is None:
                    raise JobRepositoryError(
                        f"Job refers to experiment snapshot {digest[:12]} that is not stored; nothing was admitted"
                    )
            next_order = connection.execute(
                "SELECT COALESCE(MAX(queue_order), 0) + 1 AS value FROM jobs"
            ).fetchone()["value"]
            for offset, prepared in enumerate(batch):
                self._insert_job_submission(connection, prepared, int(next_order) + offset)
        for prepared in batch:
            self._emit(self.get_job(prepared.job.job_id))

    def record_job_submission(self, job: Job) -> None:
        self.record_job_submissions([job])

    def get_experiment_snapshot(self, sha256: str) -> str | None:
        """The stored canonical JSON of one frozen experiment, or ``None``.

        Returned as stored; ``experiment_snapshot_ref.resolve_experiment_snapshot`` verifies the hash on every read.
        Rows are only ever inserted, so it is read without the shared lock (``_reader``).
        """

        with self._reader() as connection:
            row = connection.execute(
                "SELECT snapshot_json FROM experiment_snapshots WHERE sha256 = ?", (str(sha256),)
            ).fetchone()
        return None if row is None else str(row["snapshot_json"])

    def count_experiment_snapshots(self) -> int:
        with self._lock:
            row = self._connection.execute("SELECT COUNT(*) AS value FROM experiment_snapshots").fetchone()
        return int(row["value"])

    def transition_job(
        self,
        job: Job,
        status: JobStatus,
        *,
        error_message: str | None = None,
        result: dict[str, Any] | None = None,
        expected_status: JobStatus | None = None,
        to_queue_front: bool = False,
    ) -> Job:
        """Apply one lifecycle transition atomically; ``job`` is the caller's candidate and is only read.

        The guarded UPDATE is the durable commit point. When this returns, the transition is committed and the
        returned ``Job`` is the committed row, read in the same transaction; when it raises, nothing was written. In
        both cases the candidate itself is left exactly as the caller built it (terminal states reset progress and ETA
        in the *row*, never in the candidate).

        ``expected_status`` makes the transition conditional: the durable status is read inside the same
        transaction that writes it, and a different status raises ``JobStatusChanged`` before any write.
        ``to_queue_front`` orders a row going back to QUEUED ahead of every QUEUED row, in the same transaction.
        """

        with self.transaction() as connection:
            persisted, entry = self._apply_transition(
                connection,
                job,
                status,
                error_message=error_message,
                result=result,
                expected_status=expected_status,
                to_queue_front=to_queue_front,
            )
        try:
            self._emit(entry)
        except Exception:  # noqa: BLE001 - the transition is already durable; announcing it is best-effort
            logger.exception("Announcing the committed transition of %s failed", job.job_id)
        return persisted

    def _apply_transition(
        self,
        connection: sqlite3.Connection,
        job: Job,
        status: JobStatus,
        *,
        error_message: str | None = None,
        result: dict[str, Any] | None = None,
        expected_status: JobStatus | None = None,
        to_queue_front: bool = False,
        serial_attempt_fence: SerialAttempt | None = None,
    ) -> tuple[Job, JobHistoryEntry]:
        """One guarded lifecycle UPDATE inside the caller's open transaction; nothing is written when it raises."""

        row = connection.execute("SELECT * FROM jobs WHERE job_id = ?", (job.job_id,)).fetchone()
        if row is None:
            raise JobRepositoryError(f"Unknown job identity {job.job_id!r}")
        serial.guard_attempt_write(row["execution_metadata"], job.execution_metadata.serial_attempt, serial_attempt_fence)
        if status == JobStatus.RUNNING:
            serial.guard_serial_claim(connection, job.job_id)
        current = JobStatus(row["status"])
        if expected_status is not None and current != expected_status:
            raise JobStatusChanged(job.job_id, expected_status, current)
        if status != current and status not in _ALLOWED_TRANSITIONS[current]:
            raise InvalidLifecycleTransition(
                f"Cannot transition {job.job_id} from {current.value} to {status.value}"
            )
        now = datetime.utcnow()
        started_at = row["started_at"]
        completed_at = row["completed_at"]
        progress, eta_seconds = float(job.progress), job.eta_seconds
        if status == JobStatus.RUNNING and not started_at:
            started_at = _iso(job.started_at) or now.isoformat()
        if status == JobStatus.QUEUED:
            started_at = None
            completed_at = None
        elif status in _TERMINAL_STATUSES:
            completed_at = _iso(job.completed_at) or now.isoformat()
            progress, eta_seconds = 0.0, None
        effective_result = result if result is not None else job.result
        effective_error = error_message or job.error_message
        connection.execute(
            """
            UPDATE jobs SET status = ?, started_at = ?, completed_at = ?, updated_at = ?,
                progress = ?, eta_seconds = ?, worker_id = ?, execution_metadata = ?,
                error_message = ?, error_envelope = ?, result_json = ?,
                artifact_references = ?
            WHERE job_id = ? AND status = ?
            """,
            (
                status.value,
                started_at,
                completed_at,
                now.isoformat(),
                progress,
                eta_seconds,
                str(job.worker_id) if job.worker_id is not None else None,
                _json_dumps(_execution_metadata_to_dict(job.execution_metadata)),
                effective_error,
                _json_dumps(serialize_envelope(job.error_envelope))
                if job.error_envelope is not None
                else None,
                self._stored_result(connection, effective_result),
                _json_dumps(_artifact_references(effective_result)),
                job.job_id,
                current.value,
            ),
        )
        if to_queue_front and status == JobStatus.QUEUED:
            connection.execute(
                """
                UPDATE jobs SET queue_order = COALESCE(
                    (SELECT MIN(queue_order) - 1 FROM jobs WHERE status = 'queued' AND job_id != ?),
                    queue_order
                ) WHERE job_id = ?
                """,
                (job.job_id, job.job_id),
            )
        committed_row = connection.execute(
            "SELECT * FROM jobs WHERE job_id = ?", (job.job_id,)
        ).fetchone()
        if status in _TERMINAL_STATUSES:
            serial.release_writer(connection, None if serial_attempt_fence else row["njr_snapshot"])
        persisted = self._row_to_job(committed_row)
        entry = self._row_to_history(committed_row)
        return persisted, entry

    def transition_jobs(
        self,
        jobs: Sequence[Job],
        status: JobStatus,
        *,
        error_message: str | None = None,
        expected_status: JobStatus | None = None,
    ) -> list[tuple[Job, Job | Exception]]:
        """Apply the same transition to many rows in ONE transaction (one COMMIT), in order.

        Each row goes through exactly the guarded UPDATE ``transition_job`` uses, so the committed rows and the
        history entries are the ones single transitions would have produced. A job the guard refuses
        (``JobStatusChanged``, ``InvalidLifecycleTransition``, unknown identity) is returned as its exception and
        nothing is written for it; the others still commit. Any other failure rolls the whole batch back and
        raises. Observers are told per committed row, after the commit.
        """

        outcomes: list[tuple[Job, Job | Exception]] = []
        entries: list[JobHistoryEntry] = []
        with self.transaction() as connection:
            for job in jobs:
                try:
                    persisted, entry = self._apply_transition(
                        connection,
                        job,
                        status,
                        error_message=error_message,
                        expected_status=expected_status,
                    )
                except (
                    JobRepositoryError
                ) as refusal:  # incl. JobStatusChanged and InvalidLifecycleTransition
                    outcomes.append((job, refusal))
                    continue
                outcomes.append((job, persisted))
                entries.append(entry)
        for entry in entries:
            try:
                self._emit(entry)
            except Exception:  # noqa: BLE001 - already durable; announcing is best-effort
                logger.exception("Announcing the committed transition of %s failed", entry.job_id)
        return outcomes

    def update_progress(self, job_id: str, progress: float, eta_seconds: float | None) -> bool:
        """Record progress/ETA only while the row is still RUNNING; ``False`` when it is in any other state.

        The status guard is part of the UPDATE, so a report that arrives after the job left RUNNING (returned to the
        queue, finished, cancelled) can never write onto its new row.
        """

        with self.transaction() as connection:
            cursor = connection.execute(
                """
                UPDATE jobs SET progress = ?, eta_seconds = ?, updated_at = ?
                WHERE job_id = ? AND status = 'running'
                """,
                (float(progress), eta_seconds, datetime.utcnow().isoformat(), job_id),
            )
            return cursor.rowcount == 1

    def persist_runtime_state(self, job: Job) -> None:
        with self.transaction() as connection:
            row = connection.execute("SELECT execution_metadata FROM jobs WHERE job_id = ?", (job.job_id,)).fetchone()
            if row is not None:
                serial.guard_attempt_write(row["execution_metadata"], job.execution_metadata.serial_attempt)
            cursor = connection.execute(
                """
                UPDATE jobs SET progress = ?, eta_seconds = ?, worker_id = ?,
                    execution_metadata = ?, error_envelope = ?, updated_at = ?
                WHERE job_id = ?
                """,
                (
                    float(job.progress),
                    job.eta_seconds,
                    str(job.worker_id) if job.worker_id is not None else None,
                    _json_dumps(_execution_metadata_to_dict(job.execution_metadata)),
                    _json_dumps(serialize_envelope(job.error_envelope))
                    if job.error_envelope is not None
                    else None,
                    datetime.utcnow().isoformat(),
                    job.job_id,
                ),
            )
            if cursor.rowcount != 1:
                raise JobRepositoryError(f"Unknown job identity {job.job_id!r}")

    def update_queue_order(self, ordered_job_ids: Sequence[str]) -> None:
        with self.transaction() as connection:
            stored = {
                row["job_id"]
                for row in connection.execute("SELECT job_id FROM jobs WHERE status = 'queued'")
            }
            requested = set(ordered_job_ids)
            if requested != stored or len(requested) != len(ordered_job_ids):
                raise JobRepositoryError(
                    "Queue order update must contain every queued identity exactly once"
                )
            for position, job_id in enumerate(ordered_job_ids, start=1):
                connection.execute(
                    "UPDATE jobs SET queue_order = ?, updated_at = ? WHERE job_id = ?",
                    (position, datetime.utcnow().isoformat(), job_id),
                )

    def recover_interrupted_jobs(self) -> int:
        with self.transaction() as connection:
            rows = connection.execute(
                """
                SELECT job_id, execution_metadata, error_envelope
                FROM jobs WHERE status = 'running'
                """
            ).fetchall()
            # Preserve pilot ownership BEFORE ordinary interrupted-job recovery.
            # Unknown versions remain protected too; explicit reconciliation fails closed.
            rows = [row for row in rows if not serial.has_serial_attempt(row["execution_metadata"])]
            now = datetime.utcnow().isoformat()
            for row in rows:
                metadata = _execution_metadata_from_dict(_json_loads(row["execution_metadata"], {}, column="execution_metadata", row=row))
                metadata.last_control_action = "restart_interrupted_action_required"
                prior_envelope = deserialize_envelope(_json_loads(row["error_envelope"], None, column="error_envelope", row=row))
                message = (
                    "StableNew exited while this job was running. Its generation outcome may "
                    "be ambiguous, so it was not automatically replayed. Inspect available "
                    "artifacts/backend state, then use Replay Job if you intentionally want "
                    "to run it again."
                )
                recovery_context: dict[str, Any] = {
                    "recovery_identifier": INTERRUPTED_RESTART_ACTION_REQUIRED,
                    "action_required": True,
                    "generation_outcome": "ambiguous",
                    "automatic_replay": False,
                }
                if prior_envelope is not None:
                    recovery_context["prior_error_envelope"] = serialize_envelope(prior_envelope)
                recovery_envelope = UnifiedErrorEnvelope(
                    error_type=INTERRUPTED_RESTART_ACTION_REQUIRED,
                    subsystem="queue_recovery",
                    severity="ERROR",
                    message=message,
                    cause=None,
                    stack=prior_envelope.stack if prior_envelope is not None else "",
                    job_id=str(row["job_id"]),
                    stage=prior_envelope.stage if prior_envelope is not None else None,
                    remediation=(
                        "Inspect available artifacts and backend state, then use Replay Job "
                        "only if you intentionally want a new execution."
                    ),
                    context=recovery_context,
                    retry_info=prior_envelope.retry_info if prior_envelope is not None else None,
                )
                connection.execute(
                    """
                    UPDATE jobs SET status = 'failed', completed_at = ?, updated_at = ?,
                        execution_metadata = ?, error_message = ?, error_envelope = ?
                    WHERE job_id = ?
                    """,
                    (
                        now,
                        now,
                        _json_dumps(_execution_metadata_to_dict(metadata)),
                        message,
                        _json_dumps(serialize_envelope(recovery_envelope)),
                        row["job_id"],
                    ),
                )
            if rows:
                serial.release_writer(connection)
            return len(rows)

    def load_runnable_jobs(self, *, recover_interrupted: bool = True) -> list[Job]:
        if recover_interrupted:
            self.recover_interrupted_jobs()
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT * FROM jobs WHERE status = 'queued'
                ORDER BY priority DESC, queue_order ASC
                """
            ).fetchall()
        return [self._row_to_job(row) for row in rows]

    def get_job_model(self, job_id: str) -> Job | None:
        # Point lookups are read by Tk-thread callers too, so they never wait for the shared lock (``_reader``).
        with self._reader() as connection:
            row = connection.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            return self._row_to_job(row, connection) if row is not None else None

    def list_job_models(self, statuses: Iterable[JobStatus] | None = None) -> list[Job]:
        values = tuple(status.value for status in statuses or ())
        sql = "SELECT * FROM jobs"
        parameters: tuple[Any, ...] = ()
        if values:
            sql += f" WHERE status IN ({','.join('?' for _ in values)})"
            parameters = values
        sql += " ORDER BY queue_order ASC"
        with self._lock:
            rows = self._connection.execute(sql, parameters).fetchall()
        return [self._row_to_job(row) for row in rows]

    def list_jobs(
        self, status: JobStatus | None = None, limit: int = 50, offset: int = 0
    ) -> list[JobHistoryEntry]:
        parameters: list[Any] = []
        # Choose the newest rows first and fetch full rows only for those. ``SELECT * ... ORDER BY`` would carry every
        # row's large ``njr_snapshot`` through the sort of the whole table.
        newest = "SELECT rowid FROM jobs"
        if status is not None:
            clause, values = _newest_status_clause((status,))
            newest += clause
            parameters.extend(values)
        newest += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        parameters.extend([max(0, int(limit)), max(0, int(offset))])
        sql = f"SELECT * FROM jobs WHERE rowid IN ({newest}) ORDER BY created_at DESC"
        with self._reader() as connection:
            rows = connection.execute(sql, tuple(parameters)).fetchall()
            return [self._row_to_history(row, connection) for row in rows]

    def list_recent_jobs(
        self, *, statuses: set[JobStatus] | None = None, limit: int = 50,
        stop: threading.Event | None = None,
    ) -> list[JobHistoryEntry]:
        selected = tuple(sorted(statuses or (), key=lambda status: status.value))
        parameters: list[Any] = []
        newest = "SELECT rowid FROM jobs"
        if selected:
            clause, values = _newest_status_clause(selected)
            newest += clause
            parameters.extend(values)
        newest += " ORDER BY created_at DESC LIMIT ?"
        parameters.append(max(0, int(limit)))
        sql = f"SELECT * FROM jobs WHERE rowid IN ({newest}) ORDER BY created_at DESC"
        if stop is not None and stop.is_set():
            return []
        with self._reader() as connection:
            if stop is not None:
                connection.set_progress_handler(stop.is_set, 1000)
            try:
                rows = connection.execute(sql, tuple(parameters)).fetchall()
            except sqlite3.OperationalError as exc:
                if stop is not None and stop.is_set() and exc.sqlite_errorcode == sqlite3.SQLITE_INTERRUPT:
                    return []
                raise
            finally:
                if stop is not None:
                    connection.set_progress_handler(None, 0)
            entries = []
            for row in rows:
                if stop is not None and stop.is_set():
                    return []
                entries.append(self._row_to_history(row, connection))
        return entries

    def read_job_stamps(
        self, statuses: set[JobStatus], limit: int
    ) -> list[tuple[str, str]]:
        """``(job_id, updated_at)`` of the newest ``limit`` jobs of ``statuses``, in ``list_recent_jobs`` order and
        without reading their large columns' values, so a caller reads in full only what is new or was written since."""

        clause, values = _newest_status_clause(tuple(sorted(statuses, key=lambda s: s.value)))
        newest = f"SELECT rowid FROM jobs{clause} ORDER BY created_at DESC LIMIT ?"
        sql = f"SELECT job_id, updated_at FROM jobs WHERE rowid IN ({newest}) ORDER BY created_at DESC"
        with self._reader() as connection:
            rows = connection.execute(sql, (*values, max(0, int(limit)))).fetchall()
        return [(str(row["job_id"]), str(row["updated_at"])) for row in rows]

    def get_job(self, job_id: str) -> JobHistoryEntry | None:
        with self._reader() as connection:
            row = connection.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            return self._row_to_history(row, connection) if row is not None else None

    def get_job_entries(self, job_ids: Sequence[str]) -> dict[str, JobHistoryEntry]:
        """Read exact History identities in bounded SQLite batches."""
        result: dict[str, JobHistoryEntry] = {}
        with self._reader() as connection:
            for start in range(0, len(job_ids), _IN_CHUNK):
                chunk = job_ids[start : start + _IN_CHUNK]
                placeholders = ",".join("?" for _ in chunk)
                rows = connection.execute(
                    f"SELECT * FROM jobs WHERE job_id IN ({placeholders})", tuple(chunk)
                ).fetchall()
                result.update((row["job_id"], self._row_to_history(row, connection)) for row in rows)
        return result

    def read_phone_job_page(
        self, owner: str, *, before: int | None = None
    ) -> tuple[list[JobHistoryEntry], int | None]:
        """Read up to 50 matching rows from one window of at most 512 stored jobs."""
        with self._reader() as connection:
            top = connection.execute("SELECT COALESCE(MAX(rowid), 0) FROM jobs").fetchone()[0]
            if before is not None:
                top = min(top, before)
            low = max(0, top - 512)
            rows = connection.execute(
                "SELECT rowid AS cursor, * FROM jobs WHERE rowid > ? AND rowid <= ? "
                "AND CASE WHEN json_valid(njr_snapshot) THEN "
                "json_extract(njr_snapshot, '$.normalized_job.provenance.metadata.phone_submission.owner') END = ? "
                "ORDER BY rowid DESC LIMIT 50",
                (low, top, owner),
            ).fetchall()
            entries = [self._row_to_history(row, connection) for row in rows]
        next_cursor = rows[-1]["cursor"] - 1 if len(rows) == 50 else low
        return entries, next_cursor or None

    def query_history(self, query: HistoryQuery) -> HistoryPage:
        """Read-only paged search (see ``src.queue.history_query``); no schema, index or lifecycle effect."""

        with self._reader() as connection:
            return run_history_query(connection, query, lambda row: self._row_to_history(row, connection))

    def read_batch_candidate_page(
        self, *, before_cursor: int | None = None, window: int = 2000
    ) -> BatchCandidatePage:
        """One bounded, read-only window (newest rowids first) of jobs whose snapshot mentions a ``batch_id``.

        This is a plain read of the existing ``jobs`` table: no schema change, no batch table, no lifecycle
        effect. Whether a returned job really belongs to a batch is decided by
        ``src.queue.batch_membership``. The window bounds the rowids *examined* (not the rows matched), so the
        time the repository lock is held per call does not depend on how sparse batch jobs are. Continue with
        ``before_cursor=page.next_cursor`` until ``exhausted``. The cursor is the SQLite ``rowid``
        (``queue_order`` is renumbered by reordering and cannot page).
        """

        size = max(1, int(window))
        with self._reader() as connection:
            if before_cursor is None:
                top = connection.execute("SELECT COALESCE(MAX(rowid), 0) AS top FROM jobs").fetchone()["top"]
            else:
                top = int(before_cursor)
            low = max(0, int(top) - size)
            rows = connection.execute(
                "SELECT rowid AS cursor, * FROM jobs WHERE rowid > ? AND rowid <= ? "
                "AND instr(njr_snapshot, ?) > 0 ORDER BY rowid DESC",
                (low, int(top), _BATCH_ID_MARKER),
            ).fetchall()
            candidates = tuple(self._row_to_batch_candidate(row, connection) for row in rows)
        return BatchCandidatePage(rows=candidates, next_cursor=low, exhausted=low <= 0)

    def read_run_evidence_page(
        self, *, before_cursor: int | None = None, window: int = 2000
    ) -> RunEvidencePage:
        """One bounded, read-only window (newest rowids first) of every job's status, times, NJR and error text.

        Used to summarize what each checkpoint has already run (Model Evidence Catalog). Plain read of the existing
        ``jobs`` table: no schema change, no index, no lifecycle effect. The window bounds the rowids examined, so
        the repository lock is held briefly per call. Continue with ``before_cursor=page.next_cursor`` until
        ``exhausted``.
        """

        size = max(1, int(window))
        with self._reader() as connection:
            if before_cursor is None:
                top = connection.execute("SELECT COALESCE(MAX(rowid), 0) AS top FROM jobs").fetchone()["top"]
            else:
                top = int(before_cursor)
            low = max(0, int(top) - size)
            rows = connection.execute(
                "SELECT status, created_at, completed_at, njr_snapshot, error_message FROM jobs "
                "WHERE rowid > ? AND rowid <= ? ORDER BY rowid DESC",
                (low, int(top)),
            ).fetchall()
        return RunEvidencePage(
            rows=tuple(
                RunEvidenceRow(
                    status=str(row["status"]),
                    created_at=row["created_at"],
                    completed_at=row["completed_at"],
                    njr_snapshot=str(row["njr_snapshot"] or ""),
                    error_message=row["error_message"],
                )
                for row in rows
            ),
            next_cursor=low,
            exhausted=low <= 0,
        )

    def read_completed_snapshots_mentioning(
        self, needle: str, *, before_cursor: int | None = None, window: int = 2000
    ) -> tuple[tuple[str, ...], int, bool]:
        """NJR snapshots of *completed* jobs whose snapshot text contains ``needle``, in one bounded rowid window.

        The match is ASCII case-insensitive and literal (``%`` and ``_`` in a checkpoint name are not wildcards), as
        the N12 canonical checkpoint key is case-insensitive.

        N1b observed-execution evidence (``src/history/observed_execution.py``). Newest rowids first; returns
        ``(snapshots, next_cursor, exhausted)``. Read without the shared lock (``_reader``). Callers on the Tk
        thread must run it on a worker.
        """

        size = max(1, int(window))
        sql = (
            "SELECT njr_snapshot FROM jobs WHERE rowid > ? AND rowid <= ? AND status = 'completed' "
            "AND njr_snapshot LIKE ? ESCAPE '!' ORDER BY rowid DESC"
        )
        escaped = str(needle).replace("!", "!!").replace("%", "!%").replace("_", "!_")
        pattern = f"%{escaped}%"

        with self._reader() as connection:
            if before_cursor is None:
                top = int(connection.execute("SELECT COALESCE(MAX(rowid), 0) FROM jobs").fetchone()[0])
            else:
                top = int(before_cursor)
            low = max(0, top - size)
            rows = connection.execute(sql, (low, top, pattern)).fetchall()
        return tuple(str(row[0] or "") for row in rows), low, low <= 0

    def list_replay_child_rows(self, parent_job_ids: Sequence[str]) -> list[ReplayChildRow]:
        """Jobs compiled as an *unchanged* history replay of any of ``parent_job_ids`` (read-only; a retry is a child).

        An edited "Regenerate with Changes" variation shares the ``history_replay`` kind and the parent lineage column but
        is not a retry of its parent's batch member, so it is excluded here (it stays reachable through ``parent_job_id``).
        """

        ordered = list(dict.fromkeys(str(job_id) for job_id in parent_job_ids if job_id))
        children: list[ReplayChildRow] = []
        for start in range(0, len(ordered), _IN_CHUNK):
            chunk = ordered[start : start + _IN_CHUNK]
            marks = ",".join("?" for _ in chunk)
            with self._reader() as connection:
                rows = connection.execute(
                    "SELECT job_id, parent_job_id, status, created_at, njr_snapshot FROM jobs "
                    f"WHERE parent_job_id IN ({marks}) ORDER BY rowid ASC",
                    tuple(chunk),
                ).fetchall()
            for row in rows:
                snapshot = _json_loads(row["njr_snapshot"], {}, column="njr_snapshot", row=row)
                normalized = snapshot.get("normalized_job") if isinstance(snapshot, dict) else None
                source = normalized.get("source") if isinstance(normalized, dict) else None
                if not isinstance(source, dict) or source.get("kind") != "history_replay":
                    continue
                if is_history_variation(source.get("metadata")):
                    continue
                children.append(
                    ReplayChildRow(
                        job_id=str(row["job_id"]),
                        parent_job_id=str(row["parent_job_id"]),
                        status=JobStatus(row["status"]),
                        created_at=_parse_datetime(row["created_at"]) or datetime.utcnow(),
                        snapshot=snapshot,
                    )
                )
        return children

    def read_review_child_rows(
        self,
        *,
        parent_artifact_ids: Sequence[str] = (),
        parent_job_ids: Sequence[str] = (),
        limit: int = REVIEW_CHILD_LIMIT,
    ) -> tuple[BatchCandidateRow, ...]:
        """Jobs whose recorded lineage names one of these parent artifacts or parent jobs (read-only, bounded).

        Plain read of the existing ``parent_artifact_id`` / ``parent_job_id`` columns: no schema change, no index and
        no lifecycle effect. At most ``limit`` rows are returned, the NEWEST ones (a cut drops the oldest, because the
        latest child decides a source's state), listed oldest first; a very large lineage is cut rather than scanned
        without bound; the caller decides whether a claim is verified (artifact digest) or not (job only).
        """

        artifacts = list(dict.fromkeys(str(value) for value in parent_artifact_ids if value))
        jobs = list(dict.fromkeys(str(value) for value in parent_job_ids if value))
        bound = max(1, int(limit))
        found: dict[str, BatchCandidateRow] = {}
        for column, values in (("parent_artifact_id", artifacts), ("parent_job_id", jobs)):
            for start in range(0, len(values), _IN_CHUNK):
                chunk = values[start : start + _IN_CHUNK]
                marks = ",".join("?" for _ in chunk)
                with self._reader() as connection:
                    rows = connection.execute(
                        f"SELECT rowid AS cursor, * FROM jobs WHERE {column} IN ({marks}) "
                        "ORDER BY rowid DESC LIMIT ?",
                        (*chunk, bound),
                    ).fetchall()
                    for row in rows:
                        candidate = self._row_to_batch_candidate(row, connection)
                        found.setdefault(candidate.job_id, candidate)
        newest = sorted(found.values(), key=lambda row: row.cursor, reverse=True)[:bound]
        return tuple(sorted(newest, key=lambda row: row.cursor))

    def list_experiment_sibling_entries(
        self, job_id: str, experiment_id: str, *, window: int = EXPERIMENT_SIBLING_WINDOW
    ) -> list[JobHistoryEntry]:
        """Jobs stored next to ``job_id`` whose immutable snapshot mentions ``experiment_id`` (read-only).

        An experiment is admitted by ONE ``record_job_submissions`` transaction, so its arms occupy consecutive
        rowids. The query therefore examines at most ``2 * window + 1`` rows around the selected job (never the
        table), and a bounded miss means "not found", not "scan further". This is only a candidate prefilter:
        whether a returned job really is an arm is decided from its NJR by ``src.video.video_review_group``. No
        schema, index or lifecycle effect.
        """

        marker = str(experiment_id or "")
        if not marker:
            return []
        span = max(0, min(int(window), 64))
        with self._reader() as connection:
            anchor = connection.execute(
                "SELECT rowid AS cursor FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            if anchor is None:
                return []
            rows = connection.execute(
                "SELECT * FROM jobs WHERE rowid BETWEEN ? AND ? AND instr(njr_snapshot, ?) > 0 "
                "ORDER BY rowid ASC",
                (int(anchor["cursor"]) - span, int(anchor["cursor"]) + span, marker),
            ).fetchall()
            return [self._row_to_history(row, connection) for row in rows]

    def _row_to_batch_candidate(
        self, row: sqlite3.Row, connection: sqlite3.Connection | None = None
    ) -> BatchCandidateRow:
        return BatchCandidateRow(
            job_id=str(row["job_id"]),
            status=JobStatus(row["status"]),
            priority=int(row["priority"]),
            queue_order=int(row["queue_order"]),
            created_at=_parse_datetime(row["created_at"]) or datetime.utcnow(),
            started_at=_parse_datetime(row["started_at"]),
            completed_at=_parse_datetime(row["completed_at"]),
            error_message=row["error_message"],
            error_envelope=deserialize_envelope(_json_loads(row["error_envelope"], None, column="error_envelope", row=row)),
            result=self._read_result(row, connection),
            execution_metadata=_execution_metadata_from_dict(
                _json_loads(row["execution_metadata"], {}, column="execution_metadata", row=row)
            ),
            snapshot=_json_loads(row["njr_snapshot"], {}, column="njr_snapshot", row=row),
            cursor=int(row["cursor"]),
        )

    @staticmethod
    def _stored_result(connection: sqlite3.Connection, result: Any) -> str | None:
        """The ``result_json`` text of ``result``, storing its repeated records on the caller's transaction."""

        if result is None:
            return None
        compact, bodies = externalize(result)
        created = datetime.utcnow().isoformat()
        connection.executemany(
            "INSERT OR IGNORE INTO result_blocks(sha256, block_json, created_at) VALUES (?, ?, ?)",
            [(digest, body, created) for digest, body in bodies.items()],
        )
        return _json_dumps(compact)

    def _read_result(self, row: sqlite3.Row, connection: sqlite3.Connection | None = None) -> Any:
        """The result as it was written: stored records are put back, and verified, on every read.

        ``connection`` is the ``_reader`` that produced ``row``; without it the shared connection and lock are used.
        """

        text = row["result_json"]
        result = _json_loads(text, None, column="result_json", row=row)
        if not text or REFERENCE_MARKER not in text:
            return result

        def lookup(digest: str) -> str | None:
            statement = "SELECT block_json FROM result_blocks WHERE sha256 = ?"
            if connection is not None:
                found = connection.execute(statement, (digest,)).fetchone()
            else:
                with self._lock:
                    found = self._connection.execute(statement, (digest,)).fetchone()
            return None if found is None else str(found["block_json"])

        def report(digest: str, reason: str) -> None:
            _record_integrity_error(
                str(row["job_id"]), "result_json", f"stored result block {digest[:12]} {reason}"
            )

        return restore(result, lookup, report)

    def record_status_change(
        self,
        job_id: str,
        status: JobStatus,
        ts: datetime,
        error: str | None = None,
        result: dict[str, Any] | None = None,
    ) -> None:
        job = self.get_job_model(job_id)
        if job is None:
            raise JobRepositoryError(f"Unknown job identity {job_id!r}")
        if status == JobStatus.RUNNING:
            job.started_at = ts
        if status in _TERMINAL_STATUSES:
            job.completed_at = ts
        self.transition_job(job, status, error_message=error, result=result)

    def save_entry(self, entry: JobHistoryEntry) -> None:
        job = self.get_job_model(entry.job_id)
        if job is None:
            raise JobRepositoryError(
                "History is a projection; submit the NJR before recording history"
            )
        job.started_at = entry.started_at
        job.completed_at = entry.completed_at
        job.error_envelope = entry.error_envelope
        self.transition_job(
            job, entry.status, error_message=entry.error_message, result=entry.result
        )

    def register_callback(self, callback: Any) -> None:
        if callback not in self._callbacks:
            self._callbacks.append(callback)

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._connection.execute(
                "SELECT value FROM repository_metadata WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return default
        # The corruption log names the setting, so a lost hold or pause can be traced.
        return _json_loads(row["value"], default, column=f"setting:{key}", row=row)

    def set_setting(self, key: str, value: Any) -> None:
        if key == "schema_version":
            raise JobRepositoryError("Reserved repository version")
        with self.transaction() as connection:
            connection.execute(
                """
                INSERT INTO repository_metadata(key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, _json_dumps(value)),
            )

    def count(self, statuses: Iterable[JobStatus] | None = None) -> int:
        values = tuple(status.value for status in statuses or ())
        sql = "SELECT COUNT(*) AS count FROM jobs"
        parameters: tuple[Any, ...] = ()
        if values:
            sql += f" WHERE status IN ({','.join('?' for _ in values)})"
            parameters = values
        with self._lock:
            return int(self._connection.execute(sql, parameters).fetchone()["count"])

    def count_jobs_with_last_control_action(self, action: str) -> int:
        """Count exact execution-metadata actions without hydrating jobs or NJRs.

        ``execution_metadata`` sits after the ~90 KB ``njr_snapshot`` in every row, so this reads the whole file; it
        reads without the shared lock (``_reader``). Callers on the Tk thread must still run it on a worker.
        """

        with self._reader() as connection:
            return self._count_action_rows(connection.execute("SELECT execution_metadata FROM jobs"), action)

    @staticmethod
    def _count_action_rows(rows: Iterable[sqlite3.Row], action: str) -> int:
        count = 0
        for row in rows:
            metadata = _json_loads(row["execution_metadata"], {}, column="execution_metadata", row=row)
            if isinstance(metadata, dict) and metadata.get("last_control_action") == action:
                count += 1
        return count

    def identities(self) -> set[str]:
        with self._lock:
            rows = self._connection.execute("SELECT job_id FROM jobs").fetchall()
        return {str(row["job_id"]) for row in rows}

    def job_statuses_by_id_prefix(self, prefixes: Sequence[str]) -> dict[str, str]:
        """``{job id: status}`` of the jobs whose id starts with one of ``prefixes`` (primary-key ranges, so instant)."""

        sql = "SELECT job_id, status FROM jobs WHERE job_id >= ? AND job_id < ?"
        found: dict[str, str] = {}
        with self._lock:
            for prefix in prefixes:
                if prefix:
                    rows = self._connection.execute(sql, (prefix, prefix + "\x7f"))
                    found.update((str(row[0]), str(row[1])) for row in rows)
        return found

    def get_artifact_references(self, job_id: str) -> list[str]:
        with self._lock:
            row = self._connection.execute(
                "SELECT artifact_references FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        return list(_json_loads(row["artifact_references"], [], column="artifact_references", row=row)) if row is not None else []

    def get_lineage(self, job_id: str) -> tuple[str | None, str | None]:
        with self._lock:
            row = self._connection.execute(
                "SELECT parent_job_id, parent_artifact_id FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        if row is None:
            return None, None
        return row["parent_job_id"], row["parent_artifact_id"]

    def import_jobs(
        self,
        jobs: Sequence[tuple[Job, str, str]],
        *,
        expected_total_count: int | None = None,
    ) -> tuple[list[str], list[str]]:
        """Atomically import ``(job, source fingerprint, record fingerprint)`` tuples."""
        imported: list[str] = []
        duplicates: list[str] = []
        with self.transaction() as connection:
            for job, source_fingerprint, record_fingerprint in jobs:
                prior_import = connection.execute(
                    "SELECT record_fingerprint FROM legacy_imports WHERE source_fingerprint = ? AND job_id = ?",
                    (source_fingerprint, job.job_id),
                ).fetchone()
                if prior_import is not None:
                    if prior_import["record_fingerprint"] != record_fingerprint:
                        raise JobConflictError(f"Changed legacy source record for {job.job_id!r}")
                    duplicates.append(job.job_id)
                    continue
                if connection.execute(
                    "SELECT 1 FROM jobs WHERE job_id = ?", (job.job_id,)
                ).fetchone():
                    raise JobConflictError(f"Canonical job identity already exists: {job.job_id!r}")
                self._insert_imported_job(connection, job)
                connection.execute(
                    "INSERT INTO legacy_imports VALUES (?, ?, ?, ?)",
                    (
                        source_fingerprint,
                        job.job_id,
                        record_fingerprint,
                        datetime.utcnow().isoformat(),
                    ),
                )
                imported.append(job.job_id)
            if expected_total_count is not None:
                actual_count = int(
                    connection.execute("SELECT COUNT(*) AS count FROM jobs").fetchone()["count"]
                )
                if actual_count != expected_total_count:
                    raise JobRepositoryError(
                        "Atomic import validation failed: "
                        f"expected {expected_total_count} jobs, found {actual_count}"
                    )
            for job, _source_fingerprint, _record_fingerprint in jobs:
                stored = connection.execute(
                    "SELECT status FROM jobs WHERE job_id = ?", (job.job_id,)
                ).fetchone()
                if stored is None or stored["status"] != job.status.value:
                    raise JobRepositoryError(f"Atomic import validation failed for {job.job_id!r}")
        return imported, duplicates

    def _insert_imported_job(self, connection: sqlite3.Connection, job: Job) -> None:
        snapshot, _record = _canonical_snapshot(job)
        serialized_snapshot = snapshot_json(snapshot)
        fingerprint = fingerprint_of_serialized(serialized_snapshot)
        parent_job_id, parent_artifact_id = _lineage(snapshot)
        next_order = connection.execute(
            "SELECT COALESCE(MAX(queue_order), 0) + 1 AS value FROM jobs"
        ).fetchone()["value"]
        created = _iso(job.created_at) or datetime.utcnow().isoformat()
        connection.execute(
            """
            INSERT INTO jobs (
                job_id, njr_snapshot, njr_fingerprint, priority, queue_order, status,
                created_at, queued_at, started_at, completed_at, updated_at,
                progress, eta_seconds, worker_id, run_mode, source, prompt_source,
                prompt_pack_id, randomizer_metadata, variant_index, variant_total,
                execution_metadata, error_message, error_envelope, result_json,
                artifact_references, parent_job_id, parent_artifact_id, payload_summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                      ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job.job_id,
                serialized_snapshot,
                fingerprint,
                int(job.priority),
                int(next_order),
                job.status.value,
                created,
                created,
                _iso(job.started_at),
                _iso(job.completed_at),
                _iso(job.updated_at) or created,
                float(job.progress),
                job.eta_seconds,
                str(job.worker_id) if job.worker_id is not None else None,
                job.run_mode,
                job.source,
                job.prompt_source,
                job.prompt_pack_id,
                _json_dumps(job.randomizer_metadata or {}),
                job.variant_index,
                job.variant_total,
                _json_dumps(_execution_metadata_to_dict(job.execution_metadata)),
                job.error_message,
                _json_dumps(serialize_envelope(job.error_envelope)) if job.error_envelope else None,
                self._stored_result(connection, job.result),
                _json_dumps(_artifact_references(job.result)),
                parent_job_id,
                parent_artifact_id,
                job.summary(),
            ),
        )

    def _row_to_job(self, row: sqlite3.Row, connection: sqlite3.Connection | None = None) -> Job:
        from src.utils.snapshot_builder_v2 import normalized_job_from_snapshot

        snapshot = _json_loads(row["njr_snapshot"], {}, column="njr_snapshot", row=row)
        record = normalized_job_from_snapshot(snapshot)
        if record is None:
            raise JobRepositoryError(f"Stored NJR for {row['job_id']!r} cannot be reconstructed")
        job = Job(
            job_id=str(row["job_id"]),
            priority=JobPriority(int(row["priority"])),
            status=JobStatus(row["status"]),
            created_at=_parse_datetime(row["created_at"]) or datetime.utcnow(),
            updated_at=_parse_datetime(row["updated_at"]) or datetime.utcnow(),
            started_at=_parse_datetime(row["started_at"]),
            completed_at=_parse_datetime(row["completed_at"]),
            randomizer_metadata=_json_loads(row["randomizer_metadata"], {}, column="randomizer_metadata", row=row),
            error_message=row["error_message"],
            result=self._read_result(row, connection),
            worker_id=row["worker_id"],
            run_mode=str(row["run_mode"]),
            source=str(row["source"]),
            prompt_source=str(row["prompt_source"]),
            prompt_pack_id=row["prompt_pack_id"],
            variant_index=row["variant_index"],
            variant_total=row["variant_total"],
            snapshot=snapshot,
            execution_metadata=_execution_metadata_from_dict(
                _json_loads(row["execution_metadata"], {}, column="execution_metadata", row=row)
            ),
            progress=float(row["progress"] or 0.0),
            eta_seconds=row["eta_seconds"],
        )
        job.error_envelope = deserialize_envelope(_json_loads(row["error_envelope"], None, column="error_envelope", row=row))
        job._normalized_record = record
        return job

    def _row_to_history(
        self, row: sqlite3.Row, connection: sqlite3.Connection | None = None
    ) -> JobHistoryEntry:
        started = _parse_datetime(row["started_at"])
        completed = _parse_datetime(row["completed_at"])
        duration_ms = None
        if started is not None and completed is not None:
            duration_ms = int((completed - started).total_seconds() * 1000)
        return JobHistoryEntry(
            job_id=str(row["job_id"]),
            created_at=_parse_datetime(row["created_at"]) or datetime.utcnow(),
            status=JobStatus(row["status"]),
            payload_summary=str(row["payload_summary"]),
            started_at=started,
            completed_at=completed,
            error_message=row["error_message"],
            worker_id=row["worker_id"],
            run_mode=str(row["run_mode"]),
            result=self._read_result(row, connection),
            prompt_source=str(row["prompt_source"]),
            prompt_pack_id=row["prompt_pack_id"],
            snapshot=_json_loads(row["njr_snapshot"], {}, column="njr_snapshot", row=row),
            duration_ms=duration_ms,
            error_envelope=deserialize_envelope(_json_loads(row["error_envelope"], None, column="error_envelope", row=row)),
        )

    @contextmanager
    def defer_emissions(self) -> Iterator[None]:
        """Hold observer notifications made on this thread until the outermost ``with`` exits.

        ``JobQueue`` runs durable transitions under its own non-reentrant lock; an observer that read the queue
        while that lock was held would deadlock.  The queue wraps the locked section in this context so the
        observers run only after the lock is released.  Re-entrant: only the outermost exit flushes, in order, and
        a transition that committed before an exception is still announced."""

        outermost = getattr(self._deferral, "pending", None) is None
        if outermost:
            self._deferral.pending = []
        try:
            yield
        finally:
            if outermost:
                pending, self._deferral.pending = self._deferral.pending, None
                for entry in pending:
                    self._notify_callbacks(entry)

    def _emit(self, entry: JobHistoryEntry | None) -> None:
        if entry is None:
            return
        pending = getattr(self._deferral, "pending", None)
        if pending is not None:
            pending.append(entry)
            return
        self._notify_callbacks(entry)

    def _notify_callbacks(self, entry: JobHistoryEntry) -> None:
        for callback in list(self._callbacks):
            try:
                callback(entry)
            except Exception:  # noqa: BLE001 - one bad listener must not stop the others
                logger.warning(
                    "Job-history listener %r raised for job %s",
                    callback,
                    getattr(entry, "job_id", "?"),
                    exc_info=True,
                )


__all__ = [
    "InvalidLifecycleTransition",
    "JobConflictError",
    "JobRepository",
    "JobRepositoryError",
    "JobStatusChanged",
    "REPOSITORY_SCHEMA_VERSION",
]
