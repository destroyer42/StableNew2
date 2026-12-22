"""Which History jobs are newest and when each was last written, without reading the rows (PC-LEARNED-SLOW)."""

from __future__ import annotations

from src.queue.job_model import JobStatus
from src.queue.job_repository import JobRepository, _newest_status_clause


def read_job_stamps(
    repository: JobRepository, statuses: set[JobStatus], limit: int
) -> list[tuple[str, str]]:
    """``(job_id, updated_at)`` of the newest ``limit`` jobs of ``statuses``, in ``list_recent_jobs`` order and
    without reading their large columns' values, so a caller reads in full only what is new or was written since."""

    clause, values = _newest_status_clause(tuple(sorted(statuses, key=lambda s: s.value)))
    newest = f"SELECT rowid FROM jobs{clause} ORDER BY created_at DESC LIMIT ?"
    sql = f"SELECT job_id, updated_at FROM jobs WHERE rowid IN ({newest}) ORDER BY created_at DESC"
    with repository._reader() as connection:
        rows = connection.execute(sql, (*values, max(0, int(limit)))).fetchall()
    return [(str(row["job_id"]), str(row["updated_at"])) for row in rows]


__all__ = ["read_job_stamps"]
