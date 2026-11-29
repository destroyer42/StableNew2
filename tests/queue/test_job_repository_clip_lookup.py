"""Jobs by the id a file is named after (BUG-CONTINUE-CLIP): however old, by primary key, never a history scan."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from src.pipeline.cli_njr_builder import build_cli_njr
from src.queue.job_model import Job
from src.queue.job_repository import JobRepository

ROWS = (
    ("aaaa1111", "completed"),
    ("aaaa2222", "failed"),
    ("aaab0000", "completed"),
    ("bbbb3333", "queued"),
)


def _add(repository: JobRepository, job_id: str, status: str) -> None:
    record = build_cli_njr(
        prompt="p",
        batch_size=1,
        run_name=job_id,
        config={"txt2img": {"model": "m.safetensors", "steps": 4, "cfg_scale": 5.0}},
    )
    record = replace(record, job_id=job_id)
    job = Job(job_id=job_id, snapshot={"normalized_job": record.to_dict()})
    job._normalized_record = record  # type: ignore[attr-defined]
    repository.record_job_submission(job)
    with repository.transaction() as connection:
        connection.execute("UPDATE jobs SET status = ? WHERE job_id = ?", (status, job_id))


def test_the_jobs_with_a_prefix_are_returned_with_their_status(tmp_path: Path) -> None:
    repository = JobRepository(tmp_path / "jobs.sqlite3")
    for job_id, status in ROWS:
        _add(repository, job_id, status)

    found = repository.job_statuses_by_id_prefix(("aaaa", "bbbb3333", "", "cccc"))

    assert found == {"aaaa1111": "completed", "aaaa2222": "failed", "bbbb3333": "queued"}
    assert repository.job_statuses_by_id_prefix(()) == {}


def test_the_lookup_walks_the_primary_key_not_the_history(tmp_path: Path) -> None:
    repository = JobRepository(tmp_path / "jobs.sqlite3")
    statements: list[str] = []
    repository._connection.set_trace_callback(statements.append)

    repository.job_statuses_by_id_prefix(("aaaa",))

    repository._connection.set_trace_callback(None)
    (statement,) = statements
    plan = repository._connection.execute(f"EXPLAIN QUERY PLAN {statement}").fetchall()
    (step,) = [str(row[-1]) for row in plan]
    assert step.startswith("SEARCH") and "job_id>?" in step
