"""PC-LEARNED-SLOW-LEFT: a new rating reads only the newly rated job's snapshot, and the list is a full rebuild's."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from src.app.phone_control import learned
from src.learning import job_memo
from src.queue.job_model import Job
from src.queue.job_repository import JobRepository
from tests.app.test_phone_control_learned import MODEL, LoopEnv
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config


@pytest.fixture
def env(tmp_path, monkeypatch):
    environment = LoopEnv(tmp_path, monkeypatch)
    environment.pair()
    yield environment
    environment.close()


def _rate(env: LoopEnv, job_id: str, *, kept: bool) -> None:
    record = make_pipeline_njr(
        job_id=job_id, stage_chain=[make_stage_config(model=MODEL, steps=30, cfg_scale=7.0)]
    )
    job = Job(
        job_id=job_id,
        snapshot={"normalized_job": record.to_dict()},
        created_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(days=1),
    )
    job._normalized_record = record  # type: ignore[attr-defined]
    env.repository.record_job_submission(job)
    env.append(
        [
            {
                "primary_model": MODEL,
                "primary_steps": 30,
                "metadata": {
                    "record_kind": "review_disposition",
                    "artifact_sha256": hashlib.sha256(job_id.encode()).hexdigest(),
                    "review_disposition": "retain" if kept else "discard",
                    "image_path": f"C:/out/{job_id}.png",
                    "source_job_id": job_id,
                },
            }
        ]
    )


def _accept_a_favorite(env: LoopEnv) -> None:
    """So the journal is built too: it counts every rated job."""

    env.controlled()
    card = env.card("make_default")
    env.confirmed(*env.act(card, "accept"))


def _counted(monkeypatch: Any, owner: Any, name: str) -> list[Any]:
    calls: list[Any] = []
    real = getattr(owner, name)

    def counting(*args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, counting)
    return calls


@pytest.mark.parametrize("old_jobs", [2, 40])
def test_a_new_rating_reads_only_the_new_job_however_many_were_rated(env, monkeypatch, old_jobs):
    env.observed()
    for number in range(old_jobs):
        _rate(env, f"old-{number}", kept=number % 3 == 0)
    _accept_a_favorite(env)
    repository = env.context.repository
    if hasattr(repository, "_learned_job_memo"):
        del repository._learned_job_memo
    real = JobRepository.read_snapshots_for_jobs
    read: list[str] = []

    def reading(path: Any, job_ids: Any) -> Any:
        found = real(path, job_ids)
        read.extend(found)
        return found

    monkeypatch.setattr(JobRepository, "read_snapshots_for_jobs", staticmethod(reading))
    derived = _counted(monkeypatch, job_memo, "job_facts")
    source = learned.LearnedSectionSource(env.context, learned.HANDLER)

    source()  # the first build reads every rated job, once
    assert len(set(read)) == len(read) == len(derived) >= old_jobs + 2

    read.clear()
    derived.clear()
    _rate(env, "new", kept=True)
    [rated] = source()
    assert read == ["new"]
    assert len(derived) == 1

    full = learned.loop_for(env.context)
    full._memo = None  # everything read and derived again
    assert learned.loop_for(env.context).load() == full.load()
    assert rated.body == source._section(full, full.load()).body
