"""IDLE-GPU-100 IG-1: queue eligibility for idle (``LOW``) batch work.

Real ``JobQueue`` / SQLite ``JobRepository``; no runtime, backend or GUI. Section 3 of the design: ``LOW`` claims never
jump owner work, held batches persist, and the phone-confirm gate expires. Today's queue (no ``LOW`` job) is unchanged.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.pipeline.stage_models import StageType
from src.queue.batch_membership import BATCH_SCHEMA, BatchKey, BatchKind
from src.queue.idle_batch_eligibility import (
    DEFER_HELD_HIGHER,
    DEFER_PHONE_CONFIRM,
    HELD_BATCHES_SETTING,
    PRIORITY_ADMISSION_BOUND_S,
)
from src.queue.job_model import JobPriority, JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from tests.helpers.njr_factory import make_queue_job, make_stage_config
from tests.queue.test_webui_outage_containment_171 import comfy, image

LOW = JobPriority.LOW
HIGH = JobPriority.HIGH


def batch_token(batch_id: str) -> str:
    return BatchKey(BatchKind.VIDEO_WORKFLOW, batch_id).to_token()


def batch_video(job_id: str, batch_id: str, index: int = 0, priority: JobPriority = LOW):
    """An independent (Comfy) video job in a batch, as idle batches will be (IG-3 adds the inbox kind)."""

    return make_queue_job(
        job_id,
        priority=priority,
        stage_chain=[make_stage_config("video_workflow")],
        config={"video_workflow": {"video_execution": {"backend_id": "comfy"}}},
        extra_metadata={
            "batch": {
                "schema": BATCH_SCHEMA,
                "batch_kind": BatchKind.VIDEO_WORKFLOW.value,
                "batch_id": batch_id,
                "source_index": index,
                "source_count": 8,
            }
        },
    )


def low_image(job_id: str, batch_id: str = "b-img", index: int = 0):
    return make_queue_job(
        job_id,
        priority=LOW,
        stage_chain=[make_stage_config(StageType.TXT2IMG)],
        extra_metadata={
            "batch": {
                "schema": BATCH_SCHEMA,
                "batch_kind": BatchKind.VIDEO_WORKFLOW.value,
                "batch_id": batch_id,
                "source_index": index,
                "source_count": 8,
            }
        },
    )


@pytest.fixture
def repository(tmp_path: Path):
    repo = JobRepository(tmp_path / "queue.db")
    yield repo
    try:
        repo.close()
    except Exception:
        pass


def drain(queue: JobQueue) -> list[str]:
    """Claim and complete until nothing is claimable; the claim order."""

    order: list[str] = []
    while (job := queue.claim_next_job()) is not None:
        order.append(job.job_id)
        queue.mark_completed(job.job_id)
    return order


def submit(queue: JobQueue, *jobs: Any) -> None:
    for job in jobs:
        queue.submit(job)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


# -- today's queue is unchanged --------------------------------------------------------------------------------------


def test_todays_queue_without_low_jobs_claims_exactly_as_before(repository):
    """No LOW job and no held batch: order, holds and the summary's existing counts are as before IG-1."""

    queue = JobQueue(repository=repository)
    submit(queue, image("a"), comfy("v1"), image("h", priority=HIGH), image("b"), comfy("v2"))
    queue.hold_webui_dispatch(reason="startup_unverified", incident_id="startup-1")
    summary = queue.dispatch_summary()
    assert summary["held_webui"] == 3 and summary["eligible"] == 2
    assert summary["held_batch"] == 0 and summary["deferred_low"] == 0
    assert summary["deferred_low_reason"] is None and summary["held_batches"] == []
    # Today's rule stays: independent NORMAL video runs past a WebUI-held HIGH job (only LOW is deferred).
    assert drain(queue) == ["v1", "v2"]
    queue.release_webui_dispatch()
    assert drain(queue) == ["h", "a", "b"]
    assert (
        repository.get_setting(HELD_BATCHES_SETTING, None) is None
    )  # nothing written for today's work


def test_no_status_is_added():
    assert {status.name for status in JobStatus} == {
        "QUEUED",
        "RUNNING",
        "COMPLETED",
        "FAILED",
        "CANCELLED",
    }


# -- section 3 ordering -----------------------------------------------------------------------------------------------


def test_low_runs_after_every_normal_and_high_job_and_fifo_among_itself(repository):
    queue = JobQueue(repository=repository)
    submit(
        queue,
        batch_video("l1", "b1", 0),
        image("n1"),
        batch_video("l2", "b1", 1),
        image("h1", priority=HIGH),
        image("n2"),
    )
    assert drain(queue) == ["h1", "n1", "n2", "l1", "l2"]


def test_low_does_not_overtake_a_higher_job_held_only_by_the_webui_hold(repository):
    queue = JobQueue(repository=repository)
    submit(queue, image("fix", priority=HIGH), batch_video("l1", "b1"), comfy("v1"))
    queue.hold_webui_dispatch(reason="runtime_comfy_to_forge", incident_id="handoff-1")
    summary = queue.dispatch_summary()
    assert summary["deferred_low"] == 1 and summary["deferred_low_reason"] == DEFER_HELD_HIGHER
    assert summary["eligible"] == 1  # only the NORMAL independent video
    assert not queue.is_job_held("l1")  # deferred, not held: no hold is invented for it
    assert drain(queue) == ["v1"]
    assert repository.get_job("l1").status is JobStatus.QUEUED
    queue.release_webui_dispatch()
    assert drain(queue) == ["fix", "l1"]


def test_startup_hold_defers_low_until_the_higher_job_runs(repository):
    queue = JobQueue(repository=repository)
    submit(queue, batch_video("l1", "b1"), image("n1"))
    queue.hold_webui_dispatch(reason="startup_unverified", incident_id="startup-1")
    assert queue.claim_next_job() is None
    queue.release_webui_dispatch()
    assert drain(queue) == ["n1", "l1"]


def test_low_still_runs_when_the_webui_hold_has_no_higher_job_to_protect(repository):
    queue = JobQueue(repository=repository)
    submit(queue, batch_video("l1", "b1"), low_image("l2"))
    queue.hold_webui_dispatch(reason="webui_unreachable", incident_id="out-1")
    # The LOW image is held by the WebUI hold itself; the LOW video is independent and may run.
    assert queue.dispatch_summary()["deferred_low"] == 0
    assert drain(queue) == ["l1"]


def test_a_higher_job_held_by_more_than_the_webui_hold_does_not_defer_low(repository):
    """Only the transient WebUI/startup hold defers LOW; a refused runtime admission keeps its own scope."""

    queue = JobQueue(repository=repository)
    submit(queue, image("n1"), batch_video("l1", "b1"))
    queue.hold_webui_dispatch(reason="startup_unverified", incident_id="startup-1")
    queue.hold_admission_dispatch(reason="forge_refused", webui_only=True)
    assert queue.dispatch_summary()["deferred_low"] == 0
    assert drain(queue) == ["l1"]


def test_update_hold_and_gpu_quarantine_hold_low_like_everything_else(repository):
    queue = JobQueue(repository=repository)
    submit(queue, batch_video("l1", "b1"), image("n1"))
    queue.hold_dispatch_for_update(reason="update")
    assert queue.claim_next_job() is None
    queue.release_update_hold()
    queue.quarantine_gpu_dispatch({"incident_id": "gpu-1"})
    assert queue.claim_next_job() is None
    queue.release_gpu_quarantine("gpu-1")
    assert drain(queue) == ["n1", "l1"]


def test_reorders_never_lift_low_past_owner_work(repository):
    queue = JobQueue(repository=repository)
    submit(queue, image("n1"), batch_video("l1", "b1", 0), batch_video("l2", "b1", 1), image("n2"))
    assert queue.move_to_front("l2") is True
    assert queue.move_up("l2") is False  # already first of its priority; never above NORMAL
    queue.move_to_back("n1")
    assert drain(queue) == ["n2", "n1", "l2", "l1"]


def test_order_survives_a_restart(tmp_path):
    path = tmp_path / "restart.db"
    first = JobRepository(path)
    queue = JobQueue(repository=first)
    submit(
        queue,
        batch_video("l1", "b1", 0),
        image("n1"),
        batch_video("l2", "b2", 0),
        image("h1", priority=HIGH),
    )
    queue.hold_batch(batch_token("b1"))
    first.close()
    second = JobRepository(path)
    try:
        restarted = JobQueue(repository=second)
        assert restarted.held_batches() == (batch_token("b1"),)
        assert drain(restarted) == ["h1", "n1", "l2"]
        assert second.get_job("l1").status is JobStatus.QUEUED
        restarted.release_batch(batch_token("b1"))
        assert drain(restarted) == ["l1"]
    finally:
        second.close()


def test_requeue_on_close_returns_low_to_the_front_of_low_only(repository):
    queue = JobQueue(repository=repository)
    submit(queue, batch_video("l1", "b1", 0), batch_video("l2", "b1", 1))
    running = queue.claim_next_job()
    assert running is not None and running.job_id == "l1"
    submit(queue, image("n1"))
    assert queue.requeue_for_app_close("l1") is not None
    assert drain(queue) == ["n1", "l1", "l2"]


# -- held batches -----------------------------------------------------------------------------------------------------


def test_held_batch_stays_queued_in_place_and_other_batches_run(repository):
    queue = JobQueue(repository=repository)
    submit(queue, batch_video("a1", "A", 0), batch_video("b1", "B", 0), batch_video("a2", "A", 1))
    assert queue.hold_batch(batch_token("A")) is True
    assert queue.hold_batch(batch_token("A")) is False
    assert repository.get_setting(HELD_BATCHES_SETTING, None) == [batch_token("A")]
    summary = queue.dispatch_summary()
    assert summary["held_batch"] == 2 and summary["held_batches"] == [batch_token("A")]
    assert queue.is_job_held("a1") and not queue.is_job_held("b1")
    assert drain(queue) == ["b1"]
    assert [repository.get_job(j).status for j in ("a1", "a2")] == [JobStatus.QUEUED] * 2
    assert queue.release_batch(batch_token("A")) is True
    assert queue.release_batch(batch_token("A")) is False
    assert repository.get_setting(HELD_BATCHES_SETTING, None) == []
    assert drain(queue) == ["a1", "a2"]


def test_a_held_batch_never_defers_other_low_work(repository):
    """A batch hold holds only its own batch, even for a higher job in it."""

    queue = JobQueue(repository=repository)
    submit(queue, batch_video("n1", "A", 0, priority=JobPriority.NORMAL), batch_video("l1", "B", 0))
    queue.hold_batch(batch_token("A"))
    queue.hold_webui_dispatch(reason="startup_unverified", incident_id="startup-1")
    assert queue.dispatch_summary()["deferred_low"] == 0
    assert drain(queue) == ["l1"]


def test_a_batch_hold_that_cannot_be_persisted_changes_nothing(repository, monkeypatch):
    queue = JobQueue(repository=repository)
    submit(queue, batch_video("a1", "A"))

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(repository, "set_setting", refuse)
    with pytest.raises(OSError):
        queue.hold_batch(batch_token("A"))
    assert queue.held_batches() == ()
    assert drain(queue) == ["a1"]


def test_empty_batch_token_is_refused(repository):
    queue = JobQueue(repository=repository)
    with pytest.raises(ValueError):
        queue.hold_batch("  ")


# -- phone-confirm gate ------------------------------------------------------------------------------------------------


def test_phone_confirm_gate_defers_low_and_lets_owner_work_run(repository):
    queue = JobQueue(repository=repository)
    clock = FakeClock()
    queue._priority_admission.clock = clock
    submit(queue, batch_video("l1", "b1"), image("n1"))
    queue.begin_priority_admission("rec-1")
    summary = queue.dispatch_summary()
    assert summary["deferred_low"] == 1 and summary["deferred_low_reason"] == DEFER_PHONE_CONFIRM
    assert queue.peek_next_dispatch_candidate().job_id == "n1"
    assert drain(queue) == ["n1"]
    assert queue.peek_next_dispatch_candidate() is None
    assert queue.end_priority_admission("rec-1") is True
    assert queue.end_priority_admission("rec-1") is False
    assert drain(queue) == ["l1"]


def test_phone_confirm_gate_expires_at_its_bound(repository):
    queue = JobQueue(repository=repository)
    clock = FakeClock()
    queue._priority_admission.clock = clock
    submit(queue, batch_video("l1", "b1"))
    queue.begin_priority_admission("stuck", bound_s=600.0)  # clamped to the 30 s bound
    clock.now += PRIORITY_ADMISSION_BOUND_S - 0.5
    assert queue.claim_next_job() is None
    assert queue.priority_admission_info() == {"stuck": 0.5}
    clock.now += 0.5
    assert queue.dispatch_summary()["deferred_low"] == 0
    assert queue.priority_admission_info() == {}
    assert drain(queue) == ["l1"]


def test_phone_confirm_gate_ends_when_the_block_raises(repository):
    queue = JobQueue(repository=repository)
    submit(queue, batch_video("l1", "b1"))
    with pytest.raises(RuntimeError), queue.priority_admission("rec-2"):
        assert queue.claim_next_job() is None
        raise RuntimeError("compile failed")
    assert queue.priority_admission_info() == {}
    assert drain(queue) == ["l1"]
