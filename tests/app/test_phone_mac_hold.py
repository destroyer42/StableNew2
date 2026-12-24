"""FARM-6A: the open Mac job on the phone. The real queue, ledger and Mac picture route; the Mac is a fake."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.app.phone_control import queue_ops
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.sections import envelope
from src.app.phone_control.sections_queue import MAC_HOLD_FEATURE, queue_section
from src.app.review_gateway_protocol import utc_now
from src.queue.job_model import JobStatus
from src.queue.serial_attempt import AttemptState
from src.queue.serial_attempt_repository import read_attempt
from src.services.mac_pilot_desk import MacPilotDesk
from src.services.serial_pilot import UNREADABLE_QUESTION
from tests.app.test_mac_holds import damage, run_open
from tests.app.test_mac_image_route import (  # noqa: F401 - stack is a fixture
    JOB,
    join,
    row,
    stack,
)
from tests.app.test_phone_control_queue import QueueEnv, refused
from tests.helpers.review_gateway_fakes import validate_def


@pytest.fixture
def phone(tmp_path, stack):  # noqa: F811
    env = QueueEnv(tmp_path / "phone")
    env.pair()
    env.mac = stack
    yield env
    env.close()


def connect(env) -> None:
    """The phone looks at the Mac stack's service, and the app has the PC's own desks."""
    service = env.mac.service
    video = MacPilotDesk(service, None, None, None, output_root=env.mac.tmp)
    video.picture = MacPilotDesk(service, None, None, None, output_root=env.mac.tmp)
    video.picture.target = "mac_image"
    env.app.job_service = service
    env.app.mac_pilot_desk = video


def body(env, *, mac: bool = True) -> dict:
    section = queue_section(env.app, batch=True, runtime=True, inbox=True, video=True, mac=mac)
    payload = envelope(section, utc_now())
    validate_def(payload, "catalog_section")
    validate_def(payload["body"], "section_body_queue")
    return payload["body"]


def test_the_open_job_is_shown_with_reason_and_age_and_no_job_shows_nothing(phone) -> None:
    connect(phone)
    assert "mac_hold" not in body(phone)
    run_open(phone.mac)
    shown = body(phone)["mac_hold"]
    assert shown["job"] == JOB and shown["reason"] and "private" not in shown["reason"]
    assert shown["since"] == body(phone)["running"]["started_at"]
    assert not shown["late"] and not shown["unreadable"]
    phone.mac.service.job_queue.serial_routes.watch._clock = lambda: 10**9
    late = body(phone)["mac_hold"]
    assert late["late"] and "has not moved for" in late["reason"]
    assert "mac_hold" not in body(phone, mac=False)  # an older gateway


def test_check_again_reads_once_more_and_sends_nothing(phone) -> None:
    s = phone.mac
    run_open(s)
    connect(phone)
    s.mac.drop_picture = False
    assert phone.do("mac_check", JOB)["outcome"] == "applied"
    join(s.service.runner)
    assert row(s.service).status == JobStatus.COMPLETED and len(s.mac.sent) == 1
    assert refused(phone.ask("mac_check", JOB)[1])[1] == "choice_unavailable"


def test_check_again_without_a_route_is_refused(phone) -> None:
    run_open(phone.mac)
    phone.mac.service = phone.mac.reopen(None)
    connect(phone)
    phone.mac.service.job_queue.serial_routes.switch("mac_image", None)
    phone.mac.mac.calls.clear()
    assert refused(phone.do("mac_check", JOB))[1] == "operation_unsupported"
    assert not phone.mac.mac.calls


def test_the_release_asks_the_pcs_question_and_works_once(phone) -> None:
    s = phone.mac
    run_open(s)
    connect(phone)
    s.mac.calls.clear()
    prepared, ack = phone.ask("mac_release", JOB)
    summary = ack["receipt"]["action_summary"]
    assert "Did you look at ComfyUI on the Mac?" in str(summary) and "that picture" in str(summary)
    assert row(s.service).status == JobStatus.RUNNING  # asking released nothing
    second, again = phone.ask("mac_release", JOB)
    confirm = phone.confirm_control(prepared, summary["revision"], op="mac_release")
    first = phone.answer(confirm)
    assert first["outcome"] == "applied" and row(s.service).status == JobStatus.FAILED
    assert phone.answer(confirm) == first  # the same record again
    late = again["receipt"]["action_summary"]["revision"]
    answer = phone.answer(phone.confirm_control(second, late, op="mac_release"))
    assert refused(answer)[1] == "choice_unavailable"  # the second click
    assert read_attempt(s.mac.repo, JOB).state == AttemptState.RELEASED
    assert not s.mac.calls and len(s.mac.sent) == 1 and "mac_hold" not in body(phone)


def test_an_unreadable_record_takes_the_second_question(phone) -> None:
    s = phone.mac
    run_open(s)
    connect(phone)
    assert refused(phone.ask("mac_release_unreadable", JOB)[1])[1] == "operation_unsupported"
    damage(s)
    connect(phone)
    shown = body(phone)["mac_hold"]
    assert shown["unreadable"] and shown["late"] and "cannot read its record" in shown["reason"]
    assert refused(phone.do("mac_check", JOB))[1] == "operation_unsupported"
    assert refused(phone.do("mac_release", JOB))[1] == "operation_unsupported"
    assert body(phone)["mac_hold"] == shown
    prepared, ack = phone.ask("mac_release_unreadable", JOB)
    summary = ack["receipt"]["action_summary"]
    assert " ".join(summary["lines"]) == UNREADABLE_QUESTION
    done = phone.confirm_control(prepared, summary["revision"], op="mac_release_unreadable")
    assert phone.answer(done)["outcome"] == "applied"
    assert row(s.service).status == JobStatus.FAILED and len(s.mac.sent) == 1


@pytest.mark.parametrize("op", sorted(queue_ops.MAC_OPS))
def test_the_ops_need_the_open_mac_job(phone, op) -> None:
    run_open(phone.mac)
    connect(phone)
    assert refused(phone.ask(op, "another")[1])[1] == "choice_unavailable"
    assert refused(phone.ask(op)[1])[1] == "operation_unsupported"


def test_only_a_gateway_that_lists_the_feature_is_sent_the_field(phone) -> None:
    context = ControlContext(app=SimpleNamespace(), ledger=phone.ledger)
    sources = queue_ops.HANDLER.section_sources(context)
    assert [source.build._mac for source in sources] == [False] * (len(sources) - 2) + [True, True]
    assert sources[-2].feature == MAC_HOLD_FEATURE == sources[-3].without
