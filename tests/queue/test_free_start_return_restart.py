"""VIDEO-FREE-RETURN-RESTART: a job's one free return after a failed ComfyUI start is saved with it.

Offline, on the real queue, runner and coordinators; a restart is a new ``Stack`` on the same temp database.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from src.queue.execution_metadata import execution_metadata_from_dict, execution_metadata_to_dict
from src.queue.job_model import JobExecutionMetadata, JobStatus
from src.video.comfy_process_manager import ComfyLaunchFailed
from tests.queue.test_webui_outage_containment_171 import Stack, comfy, wait_for

JOB = "clip"
KEY = "free_start_return_used"
DONE = {"success": True, "variants": [{"path": "clip.mp4"}]}


def not_ready() -> BaseException:
    return ComfyLaunchFailed("Managed ComfyUI did not become ready")


@pytest.fixture
def start_app(tmp_path: Path):
    """Each call is one application start on the same database."""

    stacks: list[Stack] = []

    def build(behavior: Any = None) -> Stack:
        stacks.append(Stack(tmp_path, behavior, up=True))
        return stacks[-1]

    yield build
    for stack in stacks:
        stack.close()


def saved(stack: Stack, job_id: str = JOB) -> dict[str, Any]:
    with stack.repository.transaction() as connection:
        row = connection.execute(
            "SELECT execution_metadata FROM jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
    return json.loads(row["execution_metadata"])


def use_free_return(stack: Stack) -> None:
    """Claim the job, fail its ComfyUI start, and put it back, as the runner does."""

    job = stack.queue.claim_next_job()
    assert job is not None and job.job_id == JOB
    decision = stack.coordinator.assess(job, exc=not_ready())
    assert decision.requeue
    assert stack.queue.return_undispatched_to_queue(
        JOB, reason="webui_outage", assessment=decision.assessment
    )


def first_run(start_app: Any) -> None:
    """The app's first run: the job uses its free return, then the app closes."""

    stack = start_app()
    stack.submit(comfy(JOB))
    use_free_return(stack)
    assert stack.status(JOB) is JobStatus.QUEUED
    assert saved(stack)[KEY] is True
    stack.close()


def test_a_restart_gives_no_second_free_return(start_app) -> None:
    first_run(start_app)

    restarted = start_app(lambda job: not_ready())
    assert restarted.queued_order() == [JOB]
    restarted.start()
    wait_for(lambda: restarted.repository.get_job_model(JOB).status is JobStatus.FAILED)

    assert restarted.calls == [JOB]  # its own failure: not returned, and not a second in a row
    assert restarted.queue.admission_hold_info() is None


def test_a_later_success_clears_it(start_app) -> None:
    first_run(start_app)

    restarted = start_app(lambda job: DONE)
    restarted.start()
    wait_for(lambda: restarted.repository.get_job_model(JOB).status is JobStatus.COMPLETED)

    assert KEY not in saved(restarted)


def test_the_job_sent_again_has_its_own_free_return(start_app) -> None:
    first_run(start_app)

    restarted = start_app()
    restarted.submit(comfy("again"))  # sending a job again queues a fresh one
    old, new = restarted.queue.get_job(JOB), restarted.queue.get_job("again")
    assert old.execution_metadata.free_start_return_used
    assert not new.execution_metadata.free_start_return_used
    assert restarted.coordinator.assess(new, exc=not_ready()).requeue


def test_a_job_saved_without_the_mark_still_has_its_free_return(start_app) -> None:
    stack = start_app()
    stack.submit(comfy(JOB))
    assert KEY not in saved(stack)  # the row looks exactly as it did before the mark existed
    stack.close()

    restarted = start_app()
    assert not restarted.queue.get_job(JOB).execution_metadata.free_start_return_used
    use_free_return(restarted)
    assert saved(restarted)[KEY] is True


@pytest.mark.parametrize("raw", [None, {}, {KEY: None}, {KEY: "yes"}, {KEY: False}])
def test_only_a_saved_true_counts_as_used(raw) -> None:
    metadata = execution_metadata_from_dict(raw)

    assert metadata.free_start_return_used is False
    assert KEY not in execution_metadata_to_dict(metadata)


def test_the_mark_survives_a_round_trip() -> None:
    used = JobExecutionMetadata(free_start_return_used=True)
    stored = json.dumps(execution_metadata_to_dict(used))

    assert execution_metadata_from_dict(json.loads(stored)).free_start_return_used is True
