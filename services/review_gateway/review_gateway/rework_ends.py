"""REWORK-FAILED-STUCK: the rework jobs the PC says failed or were cancelled.

``listing.REWORKED`` leaves a request out once all its jobs are here, so its picture is undecided again. A finished
rework is not told this way: its result arrives as an item of its own. Nothing here is a decision or changes one.

Called by ``store.Store`` inside its own connection or write lock.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

TABLE = (
    "CREATE TABLE IF NOT EXISTS rework_end (job_id TEXT PRIMARY KEY, outcome TEXT NOT NULL,"
    " reason TEXT NOT NULL, at TEXT NOT NULL)"
)
_JOBS = "json_each(outbox.acknowledgement, '$.receipt.job_ids')"
#: An outbox row whose jobs have all ended. One whose list of jobs was cut short is never said to have.
ENDED = (
    "(COALESCE(json_extract(outbox.acknowledgement, '$.receipt.job_ids_truncated'), 0) = 0"
    f" AND EXISTS (SELECT 1 FROM {_JOBS})"
    f" AND NOT EXISTS (SELECT 1 FROM {_JOBS} AS job"
    " WHERE NOT EXISTS (SELECT 1 FROM rework_end WHERE rework_end.job_id = job.value)))"
)


def add(
    db: sqlite3.Connection, jobs: list[dict[str, Any]], at: str
) -> tuple[int, list[tuple[str, str]]]:
    """Keep these ends; the first word on a job stays. Returns how many were new and the items they are about."""

    new = []
    for job in jobs:
        end = job["end"]
        added = db.execute(
            "INSERT OR IGNORE INTO rework_end VALUES (?, ?, ?, ?)",
            (job["job_id"], end["outcome"], end.get("reason", ""), at),
        )
        if added.rowcount:
            new.append(job["job_id"])
    if not new:
        return 0, []
    rows = db.execute(
        f"SELECT DISTINCT outbox.library_id, outbox.sha256 FROM outbox, {_JOBS} AS job"
        " WHERE outbox.kind = 'action_request' AND job.value IN (SELECT value FROM json_each(?))",
        (json.dumps(new),),
    )
    return len(new), [(row["library_id"], row["sha256"]) for row in rows]


def by_item(db: sqlite3.Connection) -> dict[tuple[str, str], dict[str, str]]:
    """The last end of each item's reworks, for the note beside "not decided"."""

    rows = db.execute(
        "SELECT outbox.library_id, outbox.sha256, ended.outcome, ended.reason"
        f" FROM outbox, {_JOBS} AS job JOIN rework_end AS ended ON ended.job_id = job.value"
        " WHERE outbox.kind = 'action_request' ORDER BY ended.at, outbox.created_at"
    )
    return {
        (row["library_id"], row["sha256"]): {
            "outcome": row["outcome"],
            **({"reason": row["reason"]} if row["reason"] else {}),
        }
        for row in rows
    }
