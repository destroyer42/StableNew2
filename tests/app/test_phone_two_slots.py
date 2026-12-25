"""FARM-2B-3: the switch for one job on each computer, on the phone. The real queue and ledger; no Mac."""

from __future__ import annotations

import pytest

from src.app.phone_control import queue_ops
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.sections import envelope
from src.app.phone_control.sections_queue import TWO_SLOTS_FEATURE, queue_section
from src.app.review_gateway_protocol import utc_now
from src.queue import two_slots
from tests.app.test_phone_control_queue import QueueEnv, refused
from tests.helpers.review_gateway_fakes import validate_def


@pytest.fixture
def phone(tmp_path):
    env = QueueEnv(tmp_path)
    env.pair()
    yield env
    env.close()


def shown(env, *, slots: bool = True) -> dict:
    payload = envelope(queue_section(env.app, batch=True, slots=slots), utc_now())
    validate_def(payload, "catalog_section")
    validate_def(payload["body"], "section_body_queue")
    return payload["body"]


def test_with_a_text_in_the_guard_it_says_why_and_cannot_be_turned_on(phone, monkeypatch) -> None:
    monkeypatch.setattr(two_slots, "NOT_READY", "It cannot be turned on yet.")
    state = shown(phone)["two_slots"]
    assert state["on"] is False and state["available"] is False
    assert "cannot be turned on yet" in state["reason"]
    assert refused(phone.ask("two_slots_on")[1])[1] == "operation_unsupported"
    assert refused(phone.ask("two_slots_off")[1])[1] == "no_change"
    assert not phone.jobs.job_queue.two_slots_on


def test_it_is_off_and_a_confirm_switches_it_and_asking_does_not(phone) -> None:
    queue = phone.jobs.job_queue
    assert shown(phone)["two_slots"] == {"on": False, "available": True, "reason": ""}
    prepared, ack = phone.ask("two_slots_on")
    assert ack["outcome"] == "applied" and not queue.two_slots_on
    revision = ack["receipt"]["action_summary"]["revision"]
    done = phone.answer(phone.confirm_control(prepared, revision, op="two_slots_on"))
    assert done["outcome"] == "applied" and queue.two_slots_on
    assert shown(phone)["two_slots"] == {"on": True, "available": True, "reason": ""}
    assert phone.do("two_slots_off")["outcome"] == "applied" and not queue.two_slots_on


def test_only_a_gateway_that_lists_the_feature_is_sent_the_field(phone) -> None:
    assert "two_slots" not in shown(phone, slots=False)
    context = ControlContext(app=phone.app, ledger=phone.ledger)
    sources = queue_ops.HANDLER.section_sources(context)
    assert ["two_slots" in source.build()[0].body for source in sources] == [False] * (
        len(sources) - 2
    ) + [True] * 2
    assert sources[-2].feature == TWO_SLOTS_FEATURE == sources[-3].without
