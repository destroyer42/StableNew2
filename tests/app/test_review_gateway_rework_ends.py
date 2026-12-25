"""REWORK-FAILED-STUCK on the PC: the reworks that ended without a result are told once, and only those."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from src.app.review_gateway_rework_ends import ReworkEnds
from src.utils.review_gateway_flags import REWORK_ENDED
from tests.app.test_review_gateway_sync import Env

SHA = "ab" * 32


class Jobs:
    """The two reads of the job repository this uses, over ``{job id: status}``."""

    def __init__(self, **states: str) -> None:
        self.states = {name.replace("_", "-"): state for name, state in states.items()}

    def job_statuses_by_id_prefix(self, prefixes):
        return {
            job: state
            for job, state in self.states.items()
            if any(job.startswith(prefix) for prefix in prefixes)
        }

    def get_job_entries(self, job_ids):
        return {
            job: SimpleNamespace(
                error_message=r"CUDA out of memory while writing C:\Users\owner\out\a.png",
                error_envelope=None,
                result=None,
            )
            for job in job_ids
        }


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    environment.gateway.features = [REWORK_ENDED]
    yield environment
    environment.close()


def label(entry) -> str:
    return "Out of memory" if "CUDA" in entry.error_message else entry.error_message


def attach(env, jobs) -> None:
    ends = ReworkEnds(env.ledger, env.applier.lanes, lambda: jobs, label)
    env.sync.attach_rework_ends(ends)


def told(env) -> dict[str, str]:
    return {job["job_id"]: job["end"]["outcome"] for job in env.gateway.rework_ends}


def test_only_failed_and_cancelled_reworks_are_told_and_only_once(env):
    jobs = Jobs(
        job_1="failed", job_2="cancelled", job_3="queued", job_4="running", job_5="completed"
    )
    env.ledger.remember_rework([*jobs.states, "job-gone"], "lib-a", SHA)
    attach(env, jobs)

    env.sync.run_cycle()
    env.sync.run_cycle()

    assert told(env) == {"job-1": "failed", "job-2": "cancelled"}
    assert len(env.gateway.rework_ends) == 2
    [reason] = [job["end"]["reason"] for job in env.gateway.rework_ends if "reason" in job["end"]]
    assert reason == "Out of memory"
    assert env.ledger.open_reworks() == ["job-3", "job-4", "job-gone"]

    jobs.states["job-4"] = "queued"  # requeued: not an end
    env.sync.run_cycle()
    assert len(env.gateway.rework_ends) == 2
    jobs.states["job-4"] = "failed"
    env.sync.run_cycle()
    assert told(env)["job-4"] == "failed"


def test_a_job_whose_id_only_begins_like_a_rework_is_not_one(env):
    env.ledger.remember_rework(["job-1"], "lib-a", SHA)
    attach(env, Jobs(job_1="running", job_12="failed"))
    env.sync.run_cycle()
    assert env.gateway.rework_ends == []


def test_an_older_gateway_is_told_nothing_until_it_can_take_it(env):
    env.gateway.features = []
    env.ledger.remember_rework(["job-1"], "lib-a", SHA)
    attach(env, Jobs(job_1="failed"))
    env.applier.lanes.note_jobs(SHA, ["job-1"], datetime.now(UTC))

    env.sync.run_cycle()
    assert env.gateway.rework_ends == [] and env.ledger.open_reworks() == ["job-1"]
    assert env.applier.lanes.job_end(SHA, "")["outcome"] == "failed"  # the PC's lanes know already

    env.gateway.features = [REWORK_ENDED]
    env.sync.run_cycle()
    assert told(env) == {"job-1": "failed"} and env.ledger.open_reworks() == []


def test_a_job_list_that_cannot_be_read_does_not_stop_the_sync(env):
    def unreadable():
        raise RuntimeError("no repository")

    env.ledger.remember_rework(["job-1"], "lib-a", SHA)
    env.sync.attach_rework_ends(ReworkEnds(env.ledger, env.applier.lanes, unreadable, label))
    env.publish_all()
    assert env.ledger.open_reworks() == ["job-1"]
