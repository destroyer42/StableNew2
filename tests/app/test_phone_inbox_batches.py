"""IG-5: idle-GPU inbox batches on the phone: ``queue.batches`` and ``queue_op`` hold and resume of one batch.

Hermetic: the real ``BatchInboxControls`` over the IG-4 fakes, behind the phone-control harness of the queue tests.
Nothing runs and no inbox folder is touched.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.app.batch_inbox import InboxStore
from src.app.batch_inbox.controls import BatchInboxControls
from src.app.batch_inbox.service import HOLD_ALL_SETTING
from src.app.batch_inbox.store import STATUS_CANCELLED, STATUS_NEEDS_OK
from src.app.phone_control import queue_ops
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.sections import envelope
from src.app.phone_control.sections_queue import (
    BATCH_CANCEL_FEATURE,
    INBOX_FEATURE,
    RUNTIME_HOLD_FEATURE,
    queue_section,
)
from src.app.review_gateway_protocol import ProtocolError, parse_record, utc_now
from tests.app.batch_inbox.conftest import Inbox
from tests.app.batch_inbox.test_controls import Jobs, admit
from tests.app.batch_inbox.test_service import BATCH_ID, NOW
from tests.app.test_phone_control_queue import QueueEnv, refused
from tests.helpers.review_gateway_fakes import validate_def


@pytest.fixture
def env(tmp_path):
    environment = QueueEnv(tmp_path)
    environment.pair()
    yield environment
    environment.close()


@pytest.fixture
def inbox(tmp_path) -> Inbox:
    return Inbox(tmp_path)


@pytest.fixture
def store(tmp_path) -> InboxStore:
    found = InboxStore(tmp_path / "batch-inbox", clock=lambda: NOW)
    found.ensure()
    return found


@pytest.fixture
def inbox_jobs() -> Jobs:
    return Jobs()


@pytest.fixture
def controls(env, store, inbox_jobs, inbox) -> BatchInboxControls:
    """One admitted batch (3 jobs), attached to the application as the runtime does."""

    _service, found = admit(store, inbox_jobs, inbox, count=3)
    env.app.batch_inbox_panel = SimpleNamespace(controls=found)
    return found


def ask(env, op: str, batch: str = BATCH_ID):
    record = env.control("queue_op", {"batch": batch}, op=op)
    return record, env.answer(record)


def section(env, **kwargs):
    payload = envelope(queue_section(env.app, **kwargs), utc_now())
    validate_def(payload, "catalog_section")
    validate_def(payload["body"], "section_body_queue")
    return payload["body"]


# -- the section -------------------------------------------------------------------------------------------------------


def test_the_section_lists_the_panels_batches_from_the_same_snapshot(env, controls):
    body = section(env, batch=True, runtime=True, inbox=True)

    assert body["hold_all_batches"] is False
    (batch,) = body["batches"]
    row = controls.snapshot().rows[0]
    assert batch["id"] == BATCH_ID
    assert batch["label"] == row.label == "LIM-VIDEO re-run"
    assert batch["reason"] == "limit test, Animate 1.3.0 at 121 frames"
    assert batch["state"] == row.state
    assert (batch["held"], batch["can_hold"], batch["can_resume"]) == (False, True, False)
    assert batch["counts"] == {
        "waiting": 3,
        "running": 0,
        "done": 0,
        "failed": 0,
        "cancelled": 0,
        "not_admitted": 0,
    }


def test_a_held_batch_says_so_and_offers_resume(env, controls):
    controls.run("hold", BATCH_ID)

    (batch,) = section(env, batch=True, runtime=True, inbox=True)["batches"]

    assert (batch["state"], batch["held"], batch["can_hold"], batch["can_resume"]) == (
        "held",
        True,
        False,
        True,
    )


def test_the_section_has_no_batches_without_the_feature_or_without_an_inbox(env, controls):
    assert "batches" not in section(env, batch=True, runtime=True)
    assert "hold_all_batches" not in section(env, batch=True, runtime=True)
    del env.app.batch_inbox_panel
    assert "batches" not in section(env, batch=True, runtime=True, inbox=True)


def test_an_unreadable_inbox_does_not_hide_the_queue(env, controls, monkeypatch):
    def broken():
        raise OSError("inbox gone")

    monkeypatch.setattr(controls, "snapshot", broken)

    body = section(env, batch=True, runtime=True, inbox=True)

    assert "batches" not in body and body["queued_total"] == 0


def test_section_sources_gate_each_shape_by_the_gateways_features(env, controls):
    sources = queue_ops.HANDLER.section_sources(ControlContext(app=env.app, ledger=env.ledger))

    assert [(s.feature, s.without) for s in sources] == [
        ("", BATCH_CANCEL_FEATURE),
        (BATCH_CANCEL_FEATURE, RUNTIME_HOLD_FEATURE),
        (RUNTIME_HOLD_FEATURE, INBOX_FEATURE),
        (INBOX_FEATURE, "queue_video_hold"),
        ("queue_video_hold", "queue_order"),
        ("queue_order", "queue_inbox_decide"),
        ("queue_inbox_decide", "queue_stray_stop"),
        ("queue_stray_stop", "queue_mac_hold"),
        ("queue_mac_hold", "queue_running_jobs"),
        ("queue_running_jobs", "queue_two_slots"),
        ("queue_two_slots", "queue_pause_note"),
        ("queue_pause_note", ""),
    ]
    bodies = [[s.body for s in source.build()][0] for source in sources]
    assert ["batches" in body for body in bodies] == [False] * 3 + [True] * 9


# -- hold and resume ---------------------------------------------------------------------------------------------------


def test_hold_prepares_without_changing_anything_then_confirms_once(env, controls, inbox_jobs):
    prepared, ack = ask(env, "hold")

    assert ack["outcome"] == "applied", ack
    summary = ack["receipt"]["action_summary"]
    assert summary["title"] == "Hold this batch"
    assert inbox_jobs.queue.held == [], "a prepare changes nothing"

    confirmed = env.answer(env.confirm_control(prepared, summary["revision"], op="hold"))

    assert confirmed["outcome"] == "applied", confirmed
    assert len(inbox_jobs.queue.held) == 1
    again = env.answer(env.confirm_control(prepared, summary["revision"], op="hold"))
    assert again["outcome"] == "duplicate" and len(inbox_jobs.queue.held) == 1


def test_resume_releases_a_held_batch(env, controls, inbox_jobs):
    controls.run("hold", BATCH_ID)
    prepared, ack = ask(env, "resume")
    summary = ack["receipt"]["action_summary"]
    assert summary["title"] == "Resume this batch"

    confirmed = env.answer(env.confirm_control(prepared, summary["revision"], op="resume"))

    assert confirmed["outcome"] == "applied", confirmed
    assert inbox_jobs.queue.held == []


def test_holding_a_held_batch_and_resuming_a_free_one_change_nothing(env, controls):
    assert refused(ask(env, "resume")[1]) == ("action_unavailable", "no_change")
    controls.run("hold", BATCH_ID)
    assert refused(ask(env, "hold")[1]) == ("action_unavailable", "no_change")


def test_a_batch_held_between_the_steps_gives_a_new_summary_and_is_not_flipped_back(
    env, controls, inbox_jobs
):
    prepared, ack = ask(env, "hold")
    revision = ack["receipt"]["action_summary"]["revision"]
    controls.run("hold", BATCH_ID)  # the owner held it on the PC meanwhile
    controls.run("resume", BATCH_ID)

    confirmed = env.answer(env.confirm_control(prepared, revision, op="hold"))

    # Back to how it was at the prepare, so the same identity: it is held now, as asked.
    assert confirmed["outcome"] == "applied" and len(inbox_jobs.queue.held) == 1


def test_a_batch_that_is_not_in_the_inbox_is_unavailable(env, controls):
    assert refused(ask(env, "hold", "no-such-batch")[1]) == (
        "action_unavailable",
        "choice_unavailable",
    )


def test_hold_all_batches_blocks_resume_from_the_phone(env, controls, inbox_jobs):
    controls.run("hold", BATCH_ID)
    inbox_jobs.settings[HOLD_ALL_SETTING] = True

    assert refused(ask(env, "resume")[1]) == ("action_unavailable", "operation_unsupported")


def test_a_refusal_from_the_controls_is_a_refusal_not_a_raise(env, controls, monkeypatch):
    prepared, ack = ask(env, "hold")
    revision = ack["receipt"]["action_summary"]["revision"]
    monkeypatch.setattr(
        controls, "run", lambda *_: SimpleNamespace(ok=False, message="no", level="warning")
    )

    confirmed = env.answer(env.confirm_control(prepared, revision, op="hold"))

    assert (confirmed["outcome"], confirmed["receipt"]["detail"]) == (
        "refused",
        "operation_unsupported",
    )


def test_without_an_inbox_hold_and_resume_of_a_batch_are_unsupported(env):
    for op in ("hold", "resume"):
        assert refused(ask(env, op)[1]) == ("action_unavailable", "operation_unsupported")


def test_hold_takes_a_batch_only_and_cancel_of_an_inbox_batch_is_not_offered(env, controls):
    record = env.control("queue_op", {}, op="hold")
    assert refused(env.answer(record)) == ("action_unavailable", "operation_unsupported")
    # cancel keeps its PB-5 meaning (a phone batch), which an inbox batch id is not.
    assert refused(ask(env, "cancel")[1])[0] == "action_unavailable"


# -- approve and cancel (PHONE-IDLE-BATCH-OK) ---------------------------------------------------------------------------


def decide(env, op: str, batch: str = BATCH_ID) -> tuple[dict, dict]:
    """Prepare and confirm, as the phone does once the owner has pressed the button."""

    prepared, ack = ask(env, op, batch)
    assert ack["outcome"] == "applied", ack
    revision = ack["receipt"]["action_summary"]["revision"]
    return prepared, env.answer(env.confirm_control(prepared, revision, op=op))


def test_the_section_offers_approve_and_cancel_only_to_a_gateway_that_takes_them(env, controls):
    (plain,) = section(env, batch=True, runtime=True, inbox=True)["batches"]
    assert "can_approve" not in plain and "can_cancel" not in plain

    (batch,) = section(env, batch=True, runtime=True, inbox=True, decide=True)["batches"]

    assert (batch["can_approve"], batch["can_cancel"]) == (False, True)


def test_cancel_names_the_batch_and_the_jobs_then_cancels_once(env, controls, store, inbox_jobs):
    prepared, ack = ask(env, "inbox_cancel")

    summary = ack["receipt"]["action_summary"]
    assert summary["title"] == "Cancel this batch"
    assert summary["lines"][:2] == ["LIM-VIDEO re-run", "This batch has 3 jobs still to run."]
    assert summary["lines"][-1] == "This cannot be undone."
    assert store.record(BATCH_ID).status != STATUS_CANCELLED, "a prepare changes nothing"

    confirmed = env.answer(env.confirm_control(prepared, summary["revision"], op="inbox_cancel"))

    assert confirmed["outcome"] == "applied", confirmed
    assert store.record(BATCH_ID).status == STATUS_CANCELLED
    again = env.answer(env.confirm_control(prepared, summary["revision"], op="inbox_cancel"))
    assert again["outcome"] == "duplicate"
    # A new tap on a cancelled batch: the panel no longer lists it.
    assert refused(ask(env, "inbox_cancel")[1]) == ("action_unavailable", "choice_unavailable")


def test_approve_accepts_the_warnings_of_a_batch_that_needs_an_ok(env, controls, store):
    store.needs_ok(BATCH_ID, ["long_job"])
    (batch,) = section(env, batch=True, runtime=True, inbox=True, decide=True)["batches"]
    assert batch["can_approve"] is True

    prepared, ack = ask(env, "inbox_approve")
    summary = ack["receipt"]["action_summary"]
    assert summary["title"] == "Approve this batch"
    assert "This batch has 3 jobs still to run." in summary["lines"]
    assert "Approving accepts its warnings: long_job." in summary["lines"]
    assert store.record(BATCH_ID).status == STATUS_NEEDS_OK

    confirmed = env.answer(env.confirm_control(prepared, summary["revision"], op="inbox_approve"))

    assert confirmed["outcome"] == "applied", confirmed
    assert store.record(BATCH_ID).status != STATUS_NEEDS_OK
    assert refused(ask(env, "inbox_approve")[1]) == ("action_unavailable", "no_change")


def test_new_warnings_between_the_steps_are_shown_again_not_accepted(env, controls, store):
    store.needs_ok(BATCH_ID, ["long_job"])
    prepared, ack = ask(env, "inbox_approve")
    revision = ack["receipt"]["action_summary"]["revision"]
    store.needs_ok(BATCH_ID, ["long_job", "another_warning"])

    confirmed = env.answer(env.confirm_control(prepared, revision, op="inbox_approve"))

    assert confirmed["reason_code"] == "summary_changed", confirmed
    assert store.record(BATCH_ID).status == STATUS_NEEDS_OK


def test_approve_of_a_batch_that_is_not_waiting_for_an_ok_changes_nothing(env, controls, store):
    before = store.record(BATCH_ID)

    assert refused(ask(env, "inbox_approve")[1]) == ("action_unavailable", "no_change")
    assert store.record(BATCH_ID) == before


@pytest.mark.parametrize("op", ["inbox_approve", "inbox_cancel"])
def test_deciding_an_unknown_batch_or_without_an_inbox_is_refused(env, controls, op):
    assert refused(ask(env, op, "no-such-batch")[1]) == (
        "action_unavailable",
        "choice_unavailable",
    )
    del env.app.batch_inbox_panel
    assert refused(ask(env, op)[1]) == ("action_unavailable", "operation_unsupported")


# -- the wire ----------------------------------------------------------------------------------------------------------


def record_of(op: str, batch: str) -> dict:
    return {
        "record_id": "6b3c1f0e-2d4a-4b8e-9c7d-1a2b3c4d5e6f",
        "idempotency_key": "a" * 32,
        "device_id": "phone-device-01",
        "created_at": "2026-11-28T21:31:00.000Z",
        "kind": "control_request",
        "control_request": {
            "control": "queue_op",
            "target": {"batch": batch},
            "params": {"step": "prepare", "op": op},
        },
    }


@pytest.mark.parametrize("op", ["hold", "resume", "inbox_approve", "inbox_cancel"])
@pytest.mark.parametrize("batch", [BATCH_ID, "short", "a.b_c-9", "x" * 64])
def test_the_codec_takes_an_inbox_batch_id_for_hold_and_resume(op, batch):
    record = record_of(op, batch)
    validate_def(record, "outbox_record")

    assert parse_record(record).request.target == {"batch": batch}


@pytest.mark.parametrize("batch", ["", "Has Space", "x" * 65, "-lead", "../up", 12345678])
def test_the_codec_still_refuses_ids_that_are_not_inbox_ids(batch):
    with pytest.raises(ProtocolError):
        parse_record(record_of("hold", batch))


@pytest.mark.parametrize("batch", ["short", "a.b_c-9"])
def test_cancel_keeps_the_phone_batch_id_rule(batch):
    with pytest.raises(ProtocolError):
        parse_record(record_of("cancel", batch))
