"""Old picture jobs nobody decided on, marked "not decided".

A job is listed when it completed before the given day, made pictures, and no Keep or Delete names it. The mark is one
appended line in a file of its own beside the Learning records: no job, picture, rating or record is touched, and an
"undo" line takes a whole mark back. ``job History`` is opened read-only.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from src.learning.decision_rates import read_current_decisions

FILE_NAME = "not_decided_jobs.jsonl"
_VIDEO = re.compile(
    r'"stage_type"\s*:\s*"(?:video_workflow|svd_native|animatediff|movie_assembly)"'
)


def marks_path(records_path: Path) -> Path:
    return Path(records_path).with_name(FILE_NAME)


def _lines(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    found = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("id"):
            found.append(row)
    return found


def marks(path: Path) -> dict[str, list[str]]:
    """The marks in force: mark id -> the job ids it names."""

    found: dict[str, list[str]] = {}
    for row in _lines(path):
        if row.get("op") == "mark":
            found[row["id"]] = [str(job) for job in row.get("job_ids") or ()]
        elif row.get("op") == "undo":
            found.pop(row["id"], None)
    return found


def undecided_jobs(db_path: Path, records_path: Path, before: date) -> list[str]:
    """The completed picture jobs from before ``before`` that no decision names and no mark holds. Reads only."""

    if not Path(db_path).is_file():
        raise FileNotFoundError(f"No job History at {db_path}")
    decided = {d.job_id for d in read_current_decisions(records_path) if d.job_id}
    marked = {job for jobs in marks(marks_path(records_path)).values() for job in jobs}
    connection = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT job_id, njr_snapshot FROM jobs "
            "WHERE lower(status) = 'completed' AND created_at < ? ORDER BY created_at",
            (before.isoformat(),),
        )
        return [
            str(job)
            for job, snapshot in rows
            if str(job) not in decided
            and str(job) not in marked
            and snapshot
            and not _VIDEO.search(str(snapshot))
        ]
    finally:
        connection.close()


def _append(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def mark(records_path: Path, job_ids: Sequence[str], before: date) -> str:
    """Append one mark for ``job_ids`` and return its id."""

    identity = uuid.uuid4().hex[:12]
    _append(
        marks_path(records_path),
        {
            "op": "mark",
            "id": identity,
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "before": before.isoformat(),
            "reason": "not decided",
            "job_ids": list(job_ids),
        },
    )
    return identity


def undo(records_path: Path, identity: str) -> int:
    """Take one mark back; the number of jobs it named, 0 when there is no such mark."""

    path = marks_path(records_path)
    jobs = marks(path).get(identity)
    if jobs is None:
        return 0
    _append(path, {"op": "undo", "id": identity})
    return len(jobs)


__all__ = ["FILE_NAME", "mark", "marks", "marks_path", "undecided_jobs", "undo"]
