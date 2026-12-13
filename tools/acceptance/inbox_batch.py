"""Shared inbox side of a converted harness (IDLE-GPU-100 slice IG-8): write one batch, read results back by job id.

A converted harness keeps its plan, digest and report but hands the GPU work to the running app as a
``stablenew.batch-inbox.v1`` file instead of driving a stack of its own. This module adds no format: the file is checked
by the app's own validator (``parse_batch_bytes``) before it is written, and the job ids are the app's own
(``inbox_job_id``), so results are read back by id, never as the newest N.

No GPU, backend, gateway or GUI contact. The inbox setting stays the owner's: a file written while it is off simply
waits in ``incoming\\``. The repository is opened read-only.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.app.batch_inbox.planning import inbox_job_id
from src.app.batch_inbox.schema import BATCH_SUFFIX, SCHEMA, BatchFile
from src.app.batch_inbox.store import default_inbox_root
from src.app.batch_inbox.validator import parse_batch_bytes
from src.queue.result_blocks import restore_from

STANDING_AUTHORIZATION = {"kind": "standing_idle_gpu", "reference": "owner rule 2026-12-07"}
#: Where a batch file can be after the app took it (``incoming`` before, ``state`` while running, ``done`` after).
_FOLDERS = ("incoming", "state", "done")


def build_batch(
    *,
    batch_id: str,
    label: str,
    reason: str,
    created_by: str,
    intents: Sequence[Mapping[str, Any]],
    review: Mapping[str, Any] | None = None,
    authorization: Mapping[str, Any] | None = None,
    plan_digest: str = "",
    accepted_warnings: Iterable[str] = (),
    supports: str = "",
    capability: str | None = None,
) -> dict[str, Any]:
    """The batch as a plain dict. Optional header keys are left out when empty, as the schema allows."""

    batch: dict[str, Any] = {
        "schema": SCHEMA,
        "batch_id": batch_id,
        "label": label,
        "reason": reason,
        "created_by": created_by,
        "authorization": dict(authorization or STANDING_AUTHORIZATION),
        "review": dict(review or {"kind": "outputs"}),
        "intents": [dict(intent) for intent in intents],
    }
    if plan_digest:
        batch["plan_digest"] = plan_digest
    warnings = list(accepted_warnings)
    if warnings:
        batch["accepted_warnings"] = warnings
    if supports:
        batch["supports"] = supports
    if capability is not None:
        batch["capability"] = capability
    return batch


def encode_batch(batch: Mapping[str, Any]) -> bytes:
    return json.dumps(batch, indent=2, ensure_ascii=False).encode("utf-8")


def check_batch(
    batch: Mapping[str, Any], source_roots: Iterable[str | os.PathLike[str]]
) -> BatchFile:
    """Judge the batch exactly as the app will. Raises ``BatchRejected`` (a ``ValueError``) with the reason code."""

    return parse_batch_bytes(encode_batch(batch), source_roots=tuple(source_roots))


def write_batch(
    batch: Mapping[str, Any],
    *,
    source_roots: Iterable[str | os.PathLike[str]],
    inbox_root: str | os.PathLike[str] | None = None,
) -> tuple[Path, BatchFile]:
    """Validate, then hand over: ``<id>.batch.json.tmp`` in ``incoming\\``, renamed with ``os.replace``.

    Refuses to overwrite a waiting file of the same id (a re-send of the same content is the app's no-op, a changed one
    its ``batch_conflict``; neither is made by replacing the file under it).
    """

    checked = check_batch(batch, source_roots)
    incoming = Path(inbox_root or default_inbox_root()) / "incoming"
    incoming.mkdir(parents=True, exist_ok=True)
    target = incoming / f"{checked.batch_id}{BATCH_SUFFIX}"
    if target.exists():
        raise FileExistsError(f"{target} is still waiting; the app has not taken it")
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_bytes(encode_batch(batch))
    os.replace(temporary, target)
    return target, checked


def find_batch(batch_id: str, *, inbox_root: str | os.PathLike[str] | None = None) -> Path | None:
    root = Path(inbox_root or default_inbox_root())
    for folder in _FOLDERS:
        candidate = root / folder / f"{batch_id}{BATCH_SUFFIX}"
        if candidate.is_file():
            return candidate
    return None


def job_ids_for(batch: BatchFile, jobs_per_intent: Sequence[int]) -> tuple[str, ...]:
    """The app's deterministic job ids: one id per planned record of each intent, in plan order."""

    return tuple(
        inbox_job_id(batch.batch_id, batch.digest, index, sub)
        for index, count in enumerate(jobs_per_intent)
        for sub in range(count)
    )


_RESULT_COLUMNS = "job_id, status, started_at, completed_at, error_message, result_json"


def read_results(jobs_db: str | os.PathLike[str], job_ids: Sequence[str]) -> list[dict[str, Any]]:
    """One row per id, in the order asked, from the repository opened read-only. A job not yet admitted says so."""

    uri = Path(jobs_db).absolute().as_uri() + "?mode=ro"
    rows: dict[str, dict[str, Any]] = {}
    connection = sqlite3.connect(uri, uri=True, timeout=10.0)
    connection.row_factory = sqlite3.Row
    try:
        for start in range(0, len(job_ids), 400):
            chunk = list(job_ids[start : start + 400])
            marks = ",".join("?" for _ in chunk)
            for row in connection.execute(
                f"SELECT {_RESULT_COLUMNS} FROM jobs WHERE job_id IN ({marks})", chunk
            ):
                result = restore_from(_loads(row["result_json"]), connection)
                rows[row["job_id"]] = {
                    "job_id": row["job_id"],
                    "status": row["status"],
                    "started_at": row["started_at"],
                    "completed_at": row["completed_at"],
                    "error_message": row["error_message"],
                    "result": result,
                    "peaks": _peaks(result),
                }
    finally:
        connection.close()
    return [rows.get(job_id, {"job_id": job_id, "status": "not_admitted"}) for job_id in job_ids]


def _loads(text: str | None) -> Any:
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def _peaks(result: Any) -> Any:
    """The resource peaks the runner records in the result metadata, if sampled (observation only)."""

    metadata = result.get("metadata") if isinstance(result, dict) else None
    return metadata.get("resource_peaks") if isinstance(metadata, dict) else None


def summarize(results: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in results:
        counts[str(row["status"])] = counts.get(str(row["status"]), 0) + 1
    return counts


def snapshot_repository(
    jobs_db: str | os.PathLike[str], destination: str | os.PathLike[str]
) -> Path:
    """A private copy of the app's repository (SQLite backup through a read-only connection).

    For callers that need the app's own repository reader, which opens a file for writing; the app's file is never
    opened for writing.
    """

    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(Path(jobs_db).absolute().as_uri() + "?mode=ro", uri=True, timeout=10.0)
    copy = sqlite3.connect(target)
    try:
        source.backup(copy)
    finally:
        copy.close()
        source.close()
    return target
