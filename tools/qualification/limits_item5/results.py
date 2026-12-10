"""Read a finished run back: one ``Observation`` per planned job, from the job repository (inbox arms) or the direct runner.

Inbox jobs are read by exact job id from a *read-only* SQLite handle, never as the newest N, and only ``status``, the two
timestamps and ``result_json`` are used. The peaks are the ones the queue runner stamps on each job's result
(``resource_peaks``: whole-machine used VRAM and RAM, observation only). Nothing is written, and the live app's database is
opened read-only, so reading while the app runs is safe.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from tools.qualification.limits_item5.inbox import IntentRef

PEAKS_KEY = "resource_peaks"
STATUS_COMPLETED = "completed"


@dataclass(frozen=True)
class Observation:
    """One run's measurements. Peaks are whole-machine *used* figures, so free memory is the host total minus the peak."""

    arm: str
    run: str
    role: str
    route: str
    job_id: str
    status: str
    wall_seconds: float | None = None
    peak_vram_mib: float | None = None
    peak_ram_mib: float | None = None
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.status == STATUS_COMPLETED

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class JobSource(Protocol):
    def fetch(self, job_ids: Iterable[str]) -> Mapping[str, Mapping[str, Any]]:
        """Job id -> ``{"status", "started_at", "completed_at", "result"}`` for the ids that exist."""


class SqliteJobSource:
    """The job repository file, opened read-only (``mode=ro``): the live app can keep running."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def fetch(self, job_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        ids = list(job_ids)
        if not ids:
            return {}
        connection = sqlite3.connect(
            f"{self.path.absolute().as_uri()}?mode=ro", uri=True, timeout=10.0
        )
        connection.row_factory = sqlite3.Row
        try:
            marks = ",".join("?" for _ in ids)
            rows = connection.execute(
                "SELECT job_id, status, started_at, completed_at, result_json FROM jobs "
                f"WHERE job_id IN ({marks})",
                ids,
            ).fetchall()
        finally:
            connection.close()
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            try:
                result = json.loads(row["result_json"]) if row["result_json"] else {}
            except ValueError:
                result = {}
            out[row["job_id"]] = {
                "status": row["status"],
                "started_at": row["started_at"],
                "completed_at": row["completed_at"],
                "result": result if isinstance(result, dict) else {},
            }
        return out


def _seconds(started: Any, completed: Any) -> float | None:
    try:
        begin, end = datetime.fromisoformat(str(started)), datetime.fromisoformat(str(completed))
    except ValueError:
        return None
    return round((end - begin).total_seconds(), 1)


def _peaks(result: Mapping[str, Any]) -> Mapping[str, Any]:
    for holder in (result.get("metadata"), result):
        if isinstance(holder, Mapping) and isinstance(holder.get(PEAKS_KEY), Mapping):
            return holder[PEAKS_KEY]
    return {}


def _number(value: Any) -> float | None:
    return None if isinstance(value, bool) or not isinstance(value, int | float) else float(value)


def observe(job_id: str, ref: IntentRef, row: Mapping[str, Any] | None) -> Observation:
    """A missing job is ``missing``; a job that is not finished keeps its own status (``queued``, ``running``)."""

    if row is None:
        return Observation(ref.arm, ref.run, ref.role, "inbox", job_id, "missing")
    peaks = _peaks(row.get("result") or {})
    return Observation(
        arm=ref.arm,
        run=ref.run,
        role=ref.role,
        route="inbox",
        job_id=job_id,
        status=str(row.get("status") or "unknown"),
        wall_seconds=_seconds(row.get("started_at"), row.get("completed_at")),
        peak_vram_mib=_number(peaks.get("peak_vram_mib")),
        peak_ram_mib=_number(peaks.get("peak_ram_mib")),
    )


def collect(emitted: Mapping[str, Any], source: JobSource) -> list[Observation]:
    """The inbox arms' observations, in the order they were written. ``emitted`` is the ``emitted.json`` the writer left."""

    refs = {job_id: IntentRef(**ref) for job_id, ref in emitted["jobs"].items()}
    rows = source.fetch(list(refs))
    ordered = sorted(refs.items(), key=lambda item: item[1].index)
    return [observe(job_id, ref, rows.get(job_id)) for job_id, ref in ordered]


def direct_observations(rows: Iterable[Mapping[str, Any]]) -> list[Observation]:
    """The direct runner's rows (``direct_results.json``) as observations."""

    return [
        Observation(
            arm=str(row["arm"]),
            run=str(row["run"]),
            role=str(row["role"]),
            route="direct",
            job_id=str(row.get("job_id") or row["run"]),
            status=str(row.get("status") or "unknown"),
            wall_seconds=_number(row.get("wall_seconds")),
            peak_vram_mib=_number(row.get("peak_vram_mib")),
            peak_ram_mib=_number(row.get("peak_ram_mib")),
            error=str(row.get("error") or ""),
        )
        for row in rows
    ]
