"""PHONE-BATCH PB-5: ``queue_op`` cancel with ``target.batch``, the waiting jobs of a batch.

Hermetic: the real ``JobService`` and repository of ``test_phone_control_queue`` and jobs that carry the descriptors the
phone batches write (a Make clips group, a batched fix's Review batch, a Tweak prompt's phone batch). Nothing runs.
"""

from __future__ import annotations

import pytest

from src.app.phone_control import queue_ops
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.sections import envelope
from src.app.phone_control.sections_queue import (
    BATCH_CANCEL_FEATURE,
    RUNTIME_HOLD_FEATURE,
    queue_section,
)
from src.app.review_gateway_protocol import (
    ProtocolError,
    parse_record,
    utc_now,
)
from src.controller.submission_policy_v26 import SubmissionPolicy
from src.queue.job_model import JobPriority, JobStatus
from tests.app.test_phone_control_queue import QueueEnv, refused
from tests.helpers.batch_ops_201 import plain_njr, review_njr, video_njr
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config
from tests.helpers.review_gateway_fakes import validate_def

CLIPS = "0b1c2d3e-aaaa-4bbb-8ccc-000000000001"
FIXES = "0b1c2d3e-aaaa-4bbb-8ccc-000000000002"
TWEAKS = "0b1c2d3e-aaaa-4bbb-8ccc-000000000003"


def tweak_njr(job_id: str, batch_id: str, *, own: str | None = None):
    """A regenerated Tweak prompt: only the phone batch block and the job's own reference name the batch."""

    return make_pipeline_njr(
        job_id=job_id,
        extra_metadata={
            "phone_batch": {
                "schema": "stablenew.phone-batch.v1",
                "batch_id": batch_id,
                "name": "Tweaked prompts · 3 pictures",
            },
            "phone_control": {"batch": {"id": own or batch_id, "index": 0, "count": 3}},
        },
        stage_chain=[make_stage_config(stage_type="txt2img")],
    )


@pytest.fixture
def env(tmp_path):
    environment = QueueEnv(tmp_path)
    environment.pair()
    yield environment
    environment.close()


def admit(env, *records, priority=JobPriority.NORMAL) -> None:
    env.jobs.submit_njrs(list(records), SubmissionPolicy(priority=priority))
    env.calls.clear()
    env.submitted.clear()


def clips(count: int = 5, batch: str = CLIPS):
    return [video_njr(f"clip{i}", batch, i, count) for i in range(count)]


def ask(env, batch: str = CLIPS, op: str = "cancel"):
    record = env.control("queue_op", {"batch": batch}, op=op)
    return record, env.answer(record)


def test_the_prepare_counts_waiting_running_and_finished_and_changes_nothing(env):
    admit(env, *clips(), plain_njr("other"))
    env.start()  # clip0 is running

    _prepared, ack = ask(env)

    assert ack["outcome"] == "applied", ack
    summary = ack["receipt"]["action_summary"]
    assert summary["title"] == "Cancel the waiting jobs of this batch"
    assert (summary["job_count"], summary["queue_position"]) == (0, "none")
    assert ack["receipt"]["result"] == {
        "queue_op": {"batch": {"waiting": 4, "running": 1, "done": 0}}
    }
    assert "4 waiting jobs are removed" in summary["lines"][0]
    assert env.calls == [], "a prepare changes nothing"


def test_the_confirm_removes_only_the_waiting_jobs_of_that_batch(env):
    admit(env, *clips(), *[video_njr(f"b{i}", FIXES, i, 3) for i in range(3)], plain_njr("other"))
    env.start()
    prepared, ack = ask(env)
    revision = ack["receipt"]["action_summary"]["revision"]
    env.calls.clear()

    confirmed = env.answer(env.confirm_control(prepared, revision, op="cancel"))

    assert confirmed["outcome"] == "applied", confirmed
    assert confirmed["receipt"]["result"] == {
        "queue_op": {"batch": {"waiting": 0, "running": 1, "removed": 4}}
    }
    assert env.calls == ["remove_many"]
    assert [env.status(f"clip{i}") for i in range(5)] == [JobStatus.RUNNING] + [
        JobStatus.CANCELLED
    ] * 4
    assert {env.status(f"b{i}") for i in range(3)} == {JobStatus.QUEUED}
    assert env.status("other") is JobStatus.QUEUED
    env.runner.cancel_current.assert_not_called()
    again = env.answer(env.confirm_control(prepared, revision, op="cancel"))
    assert again["outcome"] == "duplicate" and env.calls.count("remove_many") == 1


def test_a_job_that_started_since_the_prepare_gives_a_new_summary_and_nothing_is_cut(env):
    admit(env, *clips(3))
    prepared, ack = ask(env)
    revision = ack["receipt"]["action_summary"]["revision"]
    env.start()  # clip0 starts between the two steps

    confirmed = env.answer(env.confirm_control(prepared, revision, op="cancel"))

    assert (confirmed["outcome"], confirmed["reason_code"]) == ("refused", "summary_changed")
    assert confirmed["receipt"]["result"]["queue_op"]["batch"] == {
        "waiting": 2,
        "running": 1,
        "done": 0,
    }
    assert {env.status(f"clip{i}") for i in (1, 2)} == {JobStatus.QUEUED}


def test_a_batched_fix_and_a_tweak_batch_are_found_by_the_id_the_phone_made(env):
    admit(
        env,
        *[review_njr(f"fix{i}", FIXES, source_count=3) for i in range(3)],
        *[tweak_njr(f"tw{i}", TWEAKS) for i in range(3)],
    )

    _prepared, fixes = ask(env, FIXES)
    _prepared, tweaks = ask(env, TWEAKS)

    assert fixes["receipt"]["result"]["queue_op"]["batch"] == {
        "waiting": 3,
        "running": 0,
        "done": 0,
    }
    # A regenerated tweak has no History batch, so there is no finished count to give.
    assert tweaks["receipt"]["result"]["queue_op"]["batch"] == {"waiting": 3, "running": 0}


def test_a_job_made_from_a_batched_picture_is_no_member(env):
    admit(env, tweak_njr("child", TWEAKS, own="0b1c2d3e-aaaa-4bbb-8ccc-0000000000ff"))

    assert refused(ask(env, TWEAKS)[1]) == ("action_unavailable", "choice_unavailable")


def test_the_finished_jobs_are_counted_where_history_knows_the_batch(env):
    admit(env, *clips(4))
    for _ in range(2):
        job = env.start()
        env.jobs.job_queue.mark_completed(job.job_id, {"success": True})

    _prepared, ack = ask(env)

    assert ack["receipt"]["result"]["queue_op"]["batch"] == {"waiting": 2, "running": 0, "done": 2}


@pytest.mark.parametrize(
    ("setup", "detail"),
    [
        (
            "unknown",
            "choice_unavailable",
        ),  # no job carries this id (finished long ago, or never made here)
        ("running_only", "no_change"),  # something runs, nothing waits
    ],
)
def test_a_batch_with_nothing_waiting_is_refused_with_its_reason(env, setup, detail):
    if setup == "running_only":
        admit(env, *clips(1))
        env.start()

    assert refused(ask(env)[1]) == ("action_unavailable", detail)


@pytest.mark.parametrize("op", ["run_next", "retry", "pause", "resume"])
def test_only_cancel_takes_a_batch(env, op):
    admit(env, *clips(2))

    assert refused(ask(env, op=op)[1]) == ("action_unavailable", "operation_unsupported")


def test_a_job_that_starts_while_the_batch_is_removed_keeps_running(env, monkeypatch):
    admit(env, *clips(3))
    prepared, ack = ask(env)
    revision = ack["receipt"]["action_summary"]["revision"]
    real = queue_ops.remove_queued_jobs

    def started_first(service, job_ids, reason):
        service.job_queue.claim_next_job()  # the worker takes clip0 just before the removal commits
        return real(service, job_ids, reason)

    monkeypatch.setattr(queue_ops, "remove_queued_jobs", started_first)

    confirmed = env.answer(env.confirm_control(prepared, revision, op="cancel"))

    assert confirmed["outcome"] == "applied"
    assert confirmed["receipt"]["result"]["queue_op"]["batch"]["removed"] == 2
    assert env.status("clip0") is JobStatus.RUNNING


# -- the wire ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("batch", ["short", "has space in it!", "x" * 65, 12345678, ""])
def test_the_codec_refuses_a_batch_id_that_is_not_one(batch):
    record = {
        "record_id": "6b3c1f0e-2d4a-4b8e-9c7d-1a2b3c4d5e6f",
        "idempotency_key": "a" * 32,
        "device_id": "phone-device-01",
        "created_at": "2026-11-28T21:31:00.000Z",
        "kind": "control_request",
        "control_request": {
            "control": "queue_op",
            "target": {"batch": batch},
            "params": {"step": "prepare", "op": "cancel"},
        },
    }

    with pytest.raises(ProtocolError):
        parse_record(record)


def test_the_queue_section_says_this_pc_cancels_a_batch_only_for_a_gateway_that_lists_the_feature(
    env,
):
    plain = envelope(queue_section(env.app), utc_now())
    batched = envelope(queue_section(env.app, batch=True), utc_now())

    for payload in (plain, batched):
        validate_def(payload, "catalog_section")
        validate_def(payload["body"], "section_body_queue")
    assert "batch_cancel" not in plain["body"] and batched["body"]["batch_cancel"] is True
    sources = queue_ops.HANDLER.section_sources(ControlContext(app=env.app, ledger=env.ledger))
    assert [(s.feature, s.without) for s in sources] == [
        ("", BATCH_CANCEL_FEATURE),
        (BATCH_CANCEL_FEATURE, RUNTIME_HOLD_FEATURE),
        (RUNTIME_HOLD_FEATURE, "queue_inbox"),
        ("queue_inbox", "queue_video_hold"),
        ("queue_video_hold", "queue_order"),
        ("queue_order", "queue_inbox_decide"),
        ("queue_inbox_decide", "queue_stray_stop"),
        ("queue_stray_stop", "queue_mac_hold"),
        ("queue_mac_hold", "queue_running_jobs"),
        ("queue_running_jobs", "queue_two_slots"),
        ("queue_two_slots", "queue_pause_note"),
        ("queue_pause_note", ""),
    ]
    for source in sources[1:]:
        assert [section.body.get("batch_cancel") for section in source.build()] == [True]


def test_the_batch_result_and_the_clip_batch_id_match_the_schema():
    validate_def({"batch": {"waiting": 4, "running": 1, "done": 0}}, "control_result_queue_op")
    validate_def({"batch": {"waiting": 0, "running": 1, "removed": 4}}, "control_result_queue_op")
    validate_def(
        {"item_count": 3, "queued_count": 3, "skipped": [], "batch_id": CLIPS},
        "control_result_clip_batch",
    )
    with pytest.raises(AssertionError):
        validate_def({"batch": {"waiting": 4}}, "control_result_queue_op")


def test_a_gateway_without_queue_batch_is_not_sent_the_clip_batch_id():
    from src.app.review_gateway_sync import QUEUE_BATCH_FEATURE, ReviewGatewaySync

    sync = object.__new__(ReviewGatewaySync)
    receipt = {
        "job_ids": ["a" * 32],
        "result": {
            "clip_batch": {"item_count": 2, "queued_count": 2, "skipped": [], "batch_id": CLIPS}
        },
    }
    sync._gateway_features = frozenset({"control_requests", "rework_settings"})

    old = sync._for_gateway(receipt)
    assert old["result"]["clip_batch"] == {"item_count": 2, "queued_count": 2, "skipped": []}
    assert receipt["result"]["clip_batch"]["batch_id"] == CLIPS, "the receipt itself is not changed"
    sync._gateway_features = frozenset({"control_requests", "rework_settings", QUEUE_BATCH_FEATURE})
    assert sync._for_gateway(receipt)["result"]["clip_batch"]["batch_id"] == CLIPS


def test_a_finished_job_with_a_failed_step_shows_its_warning(env):
    """VIDEO-POSTPROCESS-FAIL: the phone's finished row says what the PC history says."""

    admit(env, video_njr("clip0", CLIPS, 0, 1))
    env.start()
    env.jobs.job_queue.mark_completed(
        "clip0", {"variants": [{"step_warnings": ["The clip was not smoothed."]}]}
    )

    section = queue_section(env.app)
    (finished,) = section.body["finished"]

    assert finished["status"] == "completed"
    assert finished["detail"].startswith("Warning: The clip was not smoothed.")
    validate_def(section.body, "section_body_queue")
