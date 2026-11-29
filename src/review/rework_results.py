"""DATA-HOLES: what a re-work gave, recorded against the decision on the picture it was made from.

A re-work (desktop Review or a phone fix) is an ordinary Review reprocess job: its NJR names the source picture's bytes
(``parent_artifact_id = sha256:...``). When such a job finishes, completed, failed or cancelled, one
``review_rework_result`` row is appended to the evidence file: the source digest, the decision those bytes had when the
job was queued (none is recorded as none, never a later one), the job, and each result image with its digest. A later
Keep or Delete of a result joins to it by that digest, so re-work -> outcome can be counted. The row is not a decision
or a rating, and nothing is rewritten.

Blocking and Tk-free. A job already recorded is not recorded again.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from src.learning.learning_paths import get_learning_records_path
from src.learning.learning_record import (
    REWORK_RESULT_KIND,
    LearningRecord,
    LearningRecordWriter,
)
from src.queue.job_model import JobStatus
from src.review.review_evidence import file_sha256, normalize_digest
from src.review.review_lineage import LineageSource, find_review_children, resolve_result_images

log = logging.getLogger(__name__)

RESULT_SOURCE = "review_rework_result"
_FINISHED = (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED)
_CHUNK = 200
_ERRORS = (OSError, ValueError, TypeError, RuntimeError, sqlite3.Error)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def rework_source(snapshot: Any) -> tuple[str, str, str]:
    """``(source digest, source job id, stages)`` of a Review re-work job's snapshot; ``("", "", "")`` otherwise."""

    snapshot = _mapping(snapshot)
    job = _mapping(snapshot.get("normalized_job")) or snapshot
    source = _mapping(job.get("source"))
    if source.get("kind") != "reprocess":
        return "", "", ""
    digest = normalize_digest(source.get("parent_artifact_id"))
    if not digest:
        return "", "", ""
    listed = job.get("stages")
    stages = ",".join(
        str(stage.get("stage_type"))
        for stage in (listed if isinstance(listed, list) else [])
        if isinstance(stage, Mapping) and stage.get("enabled", True)
    )
    return digest, str(source.get("parent_job_id") or ""), stages


def _rows(records_path: Path) -> Iterator[Mapping[str, Any]]:
    if not records_path.is_file():
        return
    with open(records_path, encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if "review_" not in line:
                continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(row, dict) and isinstance(row.get("metadata"), dict):
                yield row


def _naive(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text or "")).replace(tzinfo=None)
    except ValueError:
        return None


def _decision_at(rows: Sequence[Mapping[str, Any]], created_at: datetime) -> dict[str, Any] | None:
    """The latest decision for these bytes made no later than the job was queued (UTC), else ``None``."""

    found: dict[str, Any] | None = None
    limit = created_at.replace(tzinfo=None)
    for row in rows:
        metadata = row["metadata"]
        decided = _naive(metadata.get("decided_at"))
        if decided is None or decided > limit:
            continue
        lane = _mapping(metadata.get("review_lane"))
        found = {
            "run_id": str(row.get("run_id") or ""),
            "disposition": str(metadata.get("review_disposition") or ""),
            "lane": str(lane.get("id") or ""),
            "decided_at": str(metadata.get("decided_at")),
        }
    return found


class _Evidence:
    """The decisions by digest and the jobs already recorded, read once."""

    def __init__(self, records_path: Path) -> None:
        self.decisions: dict[str, list[Mapping[str, Any]]] = {}
        self.recorded: set[str] = set()
        for row in _rows(records_path):
            metadata = row["metadata"]
            kind = metadata.get("record_kind")
            if kind == REWORK_RESULT_KIND:
                self.recorded.add(str(metadata.get("rework_job_id") or ""))
            elif kind == "review_disposition":
                if digest := normalize_digest(metadata.get("artifact_sha256")):
                    self.decisions.setdefault(digest, []).append(row)


def _outputs(
    job_id: str, status: JobStatus, created_at: datetime, result: Any
) -> list[dict[str, str]]:
    if status is not JobStatus.COMPLETED:
        return []
    found = []
    for path in resolve_result_images(job_id, status, created_at, result).images:
        if digest := file_sha256(path):
            found.append({"image_path": str(path), "artifact_sha256": digest})
    return found


def _append(
    writer: LearningRecordWriter,
    evidence: _Evidence,
    *,
    job_id: str,
    status: JobStatus,
    created_at: datetime,
    snapshot: Any,
    result: Any,
) -> bool:
    digest, parent_job, stages = rework_source(snapshot)
    if not digest or status not in _FINISHED or job_id in evidence.recorded:
        return False
    record = LearningRecord.from_pipeline_context(
        base_config={},
        variant_configs=[],
        randomizer_mode=REWORK_RESULT_KIND,
        metadata={
            "source": RESULT_SOURCE,
            "record_kind": REWORK_RESULT_KIND,
            "artifact_sha256": digest,
            "source_job_id": parent_job,
            "source_decision": _decision_at(evidence.decisions.get(digest, ()), created_at),
            "rework_job_id": job_id,
            "rework_status": status.value,
            "rework_stages": stages,
            "outputs": _outputs(job_id, status, created_at, result),
        },
    )
    if writer.append_record(record) is False:
        raise OSError("A re-work result was not confirmed saved.")
    evidence.recorded.add(job_id)
    return True


def record_rework_result(records_path: Path, job: Any) -> bool:
    """Append the result row of a finished re-work ``Job``; ``False`` when it is not one or is already recorded."""

    snapshot = getattr(job, "snapshot", None)
    if not rework_source(snapshot)[0]:
        return False
    return _append(
        LearningRecordWriter(records_path),
        _Evidence(records_path),
        job_id=str(job.job_id),
        status=job.status,
        created_at=job.created_at,
        snapshot=snapshot,
        result=getattr(job, "result", None),
    )


def record_missing_rework_results(
    records_path: Path, repository: Any, *, apply: bool = True
) -> int:
    """The backfill: finished re-works of decided pictures that have no result row yet (``apply=False`` counts)."""

    evidence = _Evidence(records_path)
    digests = sorted(evidence.decisions)
    writer = LearningRecordWriter(records_path) if apply else None
    seen: set[str] = set()
    count = 0
    for start in range(0, len(digests), _CHUNK):
        sources = [LineageSource(digest, digest) for digest in digests[start : start + _CHUNK]]
        found = find_review_children(repository, sources)
        for children in found.by_source.values():
            for child in children:
                if child.job_id in seen or child.job_id in evidence.recorded:
                    continue
                seen.add(child.job_id)
                if not child.verified or child.status not in _FINISHED:
                    continue
                job = repository.get_job_model(child.job_id)
                if job is None or not rework_source(job.snapshot)[0]:
                    continue
                if writer is None or _append(
                    writer,
                    evidence,
                    job_id=job.job_id,
                    status=job.status,
                    created_at=job.created_at,
                    snapshot=job.snapshot,
                    result=job.result,
                ):
                    count += 1
    return count


def attach_rework_recorder(
    job_service: Any, records_path: Callable[[], Path] = get_learning_records_path
) -> None:
    """Record each re-work's result when its job finishes (composition root; a no-op for other jobs)."""

    register = getattr(job_service, "register_completion_handler", None)
    if not callable(register):
        return

    def finished(job: Any, _result: Any) -> None:
        try:
            if rework_source(getattr(job, "snapshot", None))[0]:
                record_rework_result(records_path(), job)
        except _ERRORS as error:
            log.warning("A re-work result was not recorded (%s)", type(error).__name__)

    register(finished)


__all__ = [
    "RESULT_SOURCE",
    "attach_rework_recorder",
    "record_missing_rework_results",
    "record_rework_result",
    "rework_source",
]
