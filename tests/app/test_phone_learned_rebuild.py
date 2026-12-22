"""PC-LEARNED-SLOW: the phone sections are derived again only for what changed, and History rows are read once."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from src.app.phone_control import engine_info, learned
from src.app.phone_control.recent_jobs import RecentJobs
from src.app.phone_control.sections_engines import engine_catalog
from src.gui.controllers.learning_loop_loader import LearningLoop
from src.pipeline.pipeline_runner import normalize_run_result
from src.queue.job_model import Job, JobStatus
from src.queue.job_repository import JobRepository
from tests.app.test_phone_control_learned import MODEL, LoopEnv
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config


@pytest.fixture
def env(tmp_path, monkeypatch):
    environment = LoopEnv(tmp_path, monkeypatch)
    environment.pair()
    yield environment
    environment.close()


def _finish(repository: JobRepository, job_id: str, *, minutes: int = 0) -> Job:
    record = make_pipeline_njr(job_id=job_id, stage_chain=[make_stage_config(model=MODEL)])
    job = Job(
        job_id=job_id,
        snapshot={"normalized_job": record.to_dict()},
        created_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(minutes=minutes),
    )
    job._normalized_record = record  # type: ignore[attr-defined]
    repository.record_job_submission(job)
    repository.record_status_change(
        job_id, JobStatus.RUNNING, datetime.now(UTC).replace(tzinfo=None)
    )
    result = normalize_run_result({"success": True}, default_run_id=job_id)
    repository.record_status_change(
        job_id, JobStatus.COMPLETED, datetime.now(UTC).replace(tzinfo=None), result=result
    )
    return job


def _counted(monkeypatch, owner: Any, name: str) -> list[Any]:
    calls: list[Any] = []
    real = getattr(owner, name)

    def counting(*args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, counting)
    return calls


def test_the_evidence_is_derived_again_for_a_new_rating_but_not_for_a_finished_job(
    env, monkeypatch
):
    env.observed()
    derived = _counted(monkeypatch, LearningLoop, "_digest")
    source = learned.LearnedSectionSource(env.context, learned.HANDLER)

    [first] = source()
    [again] = source()
    assert len(derived) == 1
    assert again is first

    _finish(env.repository, "job-finished-later", minutes=5)
    sections = _counted(monkeypatch, source, "_section")
    [later] = source()
    assert len(sections) == 1  # the start pictures are looked for again
    assert len(derived) == 1
    assert later.body == first.body

    env.controlled()  # new ratings
    [rated] = source()
    assert len(derived) == 2
    assert rated.body != first.body


def test_a_history_row_is_read_in_full_only_when_it_is_new_or_was_written_since(env, monkeypatch):
    repository = env.repository
    _finish(repository, "job-a")
    _finish(repository, "job-b", minutes=1)
    read = _counted(monkeypatch, repository, "get_job_entries")
    jobs: RecentJobs[str] = RecentJobs(lambda entry: f"{entry.job_id}:{entry.status.value}")
    done = {JobStatus.COMPLETED}

    assert jobs.read(repository, done, 10) == ["job-b:completed", "job-a:completed"]
    assert jobs.read(repository, done, 10) == ["job-b:completed", "job-a:completed"]
    assert [sorted(call[0]) for call in read] == [["job-a", "job-b"]]

    _finish(repository, "job-c", minutes=2)
    assert jobs.read(repository, done, 2) == ["job-c:completed", "job-b:completed"]
    assert read[-1][0] == ["job-c"]


def test_the_engine_sheet_is_the_same_from_kept_rows_and_shows_a_new_job(env, monkeypatch):
    repository = env.repository
    _finish(repository, "job-a")
    read = _counted(monkeypatch, repository, "get_job_entries")

    def build() -> Any:
        return engine_info.engine_info_section(
            engine_catalog(), None, repository=repository, records_path=env.records
        ).body

    first = build()
    assert build() == first
    assert len(read) == 1

    plain = engine_info.engine_info_body(
        engine_catalog(), None, repository.list_recent_jobs(limit=10), {}
    )
    assert plain == first

    _finish(repository, "job-b", minutes=1)
    build()
    assert read[-1][0] == ["job-b"]
