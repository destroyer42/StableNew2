"""BATCH-CONTINUE on the PC: Continue and Again with changes for many selected clips.

Each clip is its own request (prepare, then confirm) that names the batch it belongs to. Continue records the batch in
the phone provenance only (a continuation is a take of its own); Again joins one named Review batch. The composed
path of ``test_phone_control_clips``: the real handlers, builders and catalog, a real ``JobService``, no runner.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest

from src.app.phone_control import clips
from src.app.phone_control.clip_assembly import again_group_name
from src.app.review_gateway_protocol import ProtocolError, parse_record
from src.pipeline.phone_settings_provenance import PHONE_CONTROL_KEY
from tests.app.test_phone_control_clips import Env, metadata

BATCH_ID = str(uuid.uuid4())


@pytest.fixture(autouse=True)
def _no_rife(monkeypatch):
    monkeypatch.setattr(clips, "find_rife_executable", lambda *_args: None)


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path)
    yield environment
    environment.close()


def finished(env: Env, name: str) -> Path:
    """A clip a phone job made and that is in the run's folder."""

    env.queue("make_video", settings={"seed": 5, "motion": "she waves"})
    parent = env.submitted[-1][0]
    clip = env.finish(parent, name=name)
    env.complete(parent, clip)
    return clip


def ref(index: int, count: int = 2) -> dict[str, Any]:
    return {"id": BATCH_ID, "index": index, "count": count}


@pytest.mark.parametrize("action", ["continue_clip", "rerun_clip"])
def test_a_clip_action_names_its_batch(env, action) -> None:
    record = env.record(action, {"step": "prepare", "batch": ref(1)}, env.image)

    assert record.action_request.batch == (BATCH_ID, 1, 2)


def test_continue_has_no_queue_step_so_a_batch_cannot_wait_for_the_pc(env) -> None:
    with pytest.raises(
        ProtocolError
    ):  # shown before it is made: the phone offers Continue only with the PC there
        env.record("continue_clip", {"step": "queue", "batch": ref(1)}, env.image)


def test_a_confirm_names_no_batch_and_other_clip_actions_have_none(env) -> None:
    confirm = {
        "step": "confirm",
        "prepared_record": str(uuid.uuid4()),
        "summary_revision": "d" * 64,
        "batch": ref(0),
    }
    with pytest.raises(ProtocolError):
        env.record("continue_clip", confirm, env.image)
    with pytest.raises(ProtocolError):
        env.record("make_video", {"step": "prepare", "batch": ref(0)}, env.image)
    with pytest.raises(ProtocolError):
        parse_record(
            {
                "record_id": str(uuid.uuid4()),
                "idempotency_key": uuid.uuid4().hex,
                "device_id": "phone-device-01",
                "created_at": "2026-11-28T12:00:00Z",
                "target": {"library_id": "a" * 32, "sha256": "b" * 64},
                "kind": "action_request",
                "action_request": {
                    "action": "continue_clip",
                    "params": {
                        "step": "prepare",
                        "batch": {"id": "not-a-uuid", "index": 0, "count": 2},
                    },
                },
            }
        )


def test_again_for_many_clips_is_one_named_review_batch_and_records_the_reference(env) -> None:
    first, second = finished(env, "one.mp4"), finished(env, "two.mp4")
    env.submitted.clear()

    for position, clip in enumerate((first, second)):
        summary, answer = env.queue(
            "rerun_clip", path=clip, settings={"seed": "keep"}, batch=ref(position)
        )
        assert answer.outcome == "applied", answer.receipt
        assert summary["job_count"] == 1

    jobs = [job for submitted in env.submitted for job in submitted]
    assert len(jobs) == 2
    batches = [metadata(job)["batch"] for job in jobs]
    assert {batch["batch_id"] for batch in batches} == {BATCH_ID}
    assert [batch["source_index"] for batch in batches] == [0, 1]
    assert (
        {batch["name"] for batch in batches} == {again_group_name(2)} == {"Clips again · 2 clips"}
    )
    assert [metadata(job)[PHONE_CONTROL_KEY]["batch"] for job in jobs] == [
        {"id": BATCH_ID, "index": 0, "count": 2},
        {"id": BATCH_ID, "index": 1, "count": 2},
    ]


def test_again_for_a_clip_alone_keeps_its_own_batch_id(env) -> None:
    clip = finished(env, "one.mp4")
    env.submitted.clear()

    _summary, answer = env.queue("rerun_clip", path=clip)

    assert answer.outcome == "applied", answer.receipt
    ((job,),) = env.submitted
    assert metadata(job).get("batch") is None  # one take, no variants: no group


def test_variants_across_many_clips_are_refused_for_the_whole_request(env) -> None:
    clip = finished(env, "one.mp4")
    env.submitted.clear()

    _record, outcome = env.ask(
        "rerun_clip",
        path=clip,
        variants={"key": "preset", "values": ["subtle", "dance"]},
        batch=ref(0),
    )

    assert outcome.outcome == "refused"
    assert outcome.receipt["detail"] == "operation_unsupported"
    assert env.submitted == []


def test_continue_for_many_clips_prepares_each_with_the_sheets_words_and_its_own_scene(env) -> None:
    """The confirm builds the continuation from the clip's last frame (FFmpeg): not run here. The prepare is."""

    first, second = finished(env, "one.mp4"), finished(env, "two.mp4")
    env.submitted.clear()

    summaries = []
    for position, clip in enumerate((first, second)):
        _record, outcome = env.ask(
            "continue_clip", path=clip, settings={"motion": "walks on"}, batch=ref(position)
        )
        assert outcome.outcome == "applied", outcome.receipt
        summaries.append(outcome.receipt["action_summary"])

    assert [summary["job_count"] for summary in summaries] == [1, 1]
    assert env.submitted == []  # nothing queued before the confirm


def test_a_clip_that_needs_the_licence_tick_is_refused_alone(env) -> None:
    from tests.app.test_phone_control_clips import LTX_ID, TICK

    env.queue("make_video", settings={"seed": 5, "workflow_id": LTX_ID, **TICK})
    parent = env.submitted[-1][0]
    clip = env.finish(parent, name="ltx.mp4")
    env.complete(parent, clip)
    env.submitted.clear()

    _record, outcome = env.ask("rerun_clip", path=clip, settings={"seed": "keep"}, batch=ref(0))

    assert outcome.outcome == "refused"
    assert outcome.receipt["detail"] == "attest_required"


@pytest.mark.parametrize("action", ["continue_clip", "rerun_clip"])
def test_a_helper_chosen_for_a_clip_whose_engine_takes_none_is_refused_for_that_clip_alone(
    env, action
) -> None:
    """BATCH-HELPERS: the phone offers the picker for clips whose engine it does not know; the PC says no to the one
    that cannot take helpers, in its own words, and the clip beside it goes on."""

    from tests.app.test_phone_control_clips import LTX_ID, TICK
    from tests.app.test_phone_helpers import DR, refusal

    env.queue("make_video", settings={"seed": 5, "workflow_id": LTX_ID, **TICK})
    parent = env.submitted[-1][0]
    ltx = env.finish(parent, name="ltx.mp4")
    env.complete(parent, ltx)
    plain = finished(env, "plain.mp4")
    env.submitted.clear()

    words = {"motion": "walks on"} if action == "continue_clip" else {}
    extra = words if action == "continue_clip" else TICK
    _record, refused = env.ask(action, path=ltx, settings={"helper_1": DR, **extra}, batch=ref(0))
    _record, taken = env.ask(action, path=plain, settings={"helper_1": DR, **words}, batch=ref(1))

    assert "does not take helper LoRAs" in refusal(refused)
    assert taken.outcome == "applied", taken.receipt
