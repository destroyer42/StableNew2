"""FARM-1A: both Mac routes on, one job at a time, and a fault at every attempt state with a restart after it."""

from __future__ import annotations

import threading
from dataclasses import replace
from uuid import uuid4

import pytest

from src.gui.view_contracts.job_summary_contract import summarize_job
from src.queue.job_model import JobStatus
from src.queue.serial_attempt import CHOICE_KEY, AttemptConflict, AttemptState, chosen_worker
from src.queue.serial_attempt_repository import (
    begin_attempt,
    owns_serial_attempt,
    read_attempt,
    release_attempt,
)
from src.queue.serial_attempt_runtime import SerialRoute
from src.services import mac_image_collector
from src.services.mac_image_request import MacImageRefusal
from src.services.serial_attempt_service import SerialAttemptService
from src.services.serial_pilot import held_mac_jobs, open_mac_jobs, release_mac_job
from tests.app.test_mac_image_route import (  # noqa: F401 - stack is a fixture
    APPROVAL,
    JOB,
    PINS,
    completions,
    join,
    pictures,
    recheck,
    row,
    run,
    stack,
)
from tests.helpers.serial_pilot import pilot_job
from tests.services.test_mac_image_request import _record


class Video(SerialRoute):
    """The other route. It is on, and no picture job may ever reach it."""

    target_id = "mac_pilot"

    def __init__(self) -> None:
        self.enabled, self.busy, self.holds = True, threading.Lock(), {}

    def accepts(self, _record) -> bool:
        pytest.fail("another route's job was offered to the video pilot")

    execute = recover = accepts


@pytest.fixture
def two(stack):  # noqa: F811
    stack.video = Video()
    stack.service = stack.reopen(stack.route, stack.video)
    return stack


def restart(s, *routes):
    s.service = s.reopen(*(routes or (s.route, s.video)))


def state(s) -> AttemptState:
    return read_attempt(s.mac.repo, JOB).state


def slot_is_taken(s) -> bool:
    """A local job behind the open attempt cannot start: one job in total."""
    name = f"local-{uuid4().hex}"
    s.service.queue.submit(pilot_job(s.tmp, name, None))
    taken = s.service.queue.claim_next_job() is None
    s.service.queue.cancel_if_queued(name)
    return taken


def test_the_job_picks_its_route_and_registering_contacts_nothing(two) -> None:
    s = two
    routes = s.service.queue.serial_routes
    assert routes.get("mac_image") is s.route and routes.get("mac_pilot") is s.video
    assert not s.mac.calls
    run(s)
    done = row(s.service)
    assert done.status == JobStatus.COMPLETED and len(s.mac.sent) == completions(s) == 1
    assert chosen_worker(done._normalized_record) == "mac_image"  # frozen, still there in History
    assert done._normalized_record.extra_metadata[CHOICE_KEY]["version"] == 1
    assert summarize_job(done._normalized_record.to_dict()).type_label.endswith("on the Mac")
    assert not s.local


def test_an_approval_that_changed_holds_the_job_before_the_claim(two) -> None:
    s = two
    s.route.queue_preview(s.service, s.route.preview(_record()), confirmed=True)
    other = replace(s.route, approval=replace(APPROVAL, pins=replace(PINS, peer_sha256="1" * 64)))
    restart(s, other, s.video)
    assert s.service.queue.is_job_held(JOB) and not s.service.run_next_now()
    assert not s.mac.calls and not s.local
    restart(s)  # the approval it was queued with
    assert not s.service.queue.is_job_held(JOB)


@pytest.mark.parametrize("only", ["none", "video"])
def test_a_route_that_is_off_after_a_restart_holds_the_job(two, only) -> None:
    s = two
    s.route.queue_preview(s.service, s.route.preview(_record()), confirmed=True)
    restart(s, s.video if only == "video" else None)
    assert s.service.queue.is_job_held(JOB) and not s.service.run_next_now()
    assert s.service.queue.dispatch_summary()["held_worker"] == 1
    assert open_mac_jobs(s.service.queue, "mac_image") == [JOB]
    assert open_mac_jobs(s.service.queue, "mac_pilot") == []
    assert not s.mac.calls and not s.local


def test_before_intent_an_unreachable_mac_fails_the_job_and_sends_nothing(two, monkeypatch) -> None:
    s = two

    def gone(*, deadline):
        raise ConnectionRefusedError("private transport details")

    monkeypatch.setattr(s.mac, "observe", gone)
    run(s)
    for _ in range(2):
        assert row(s.service).status == JobStatus.FAILED
        assert "private" not in str(row(s.service).error_message)
        assert not owns_serial_attempt(s.mac.repo, JOB)
        assert not s.mac.sent and not s.local
        restart(s)


def test_before_intent_a_stop_right_after_the_claim_never_runs_here(two) -> None:
    s = two
    s.route.queue_preview(s.service, s.route.preview(_record()), confirmed=True)
    assert s.service.queue.claim_next_job().job_id == JOB
    restart(s, None)
    assert not s.service.run_next_now()
    assert not s.mac.calls and not s.local and not owns_serial_attempt(s.mac.repo, JOB)


def _prepared(s, monkeypatch) -> None:
    """The attempt is stored, then the app stops before the send mark."""

    def stop(*_args, **_kwargs):
        raise OSError("stopped")

    with monkeypatch.context() as patch:
        patch.setattr(SerialAttemptService, "record_dispatch_intent", stop)
        run(s)
    assert state(s) == AttemptState.PREPARED and not s.mac.sent


def _lost(s, monkeypatch) -> None:
    """The send mark is stored, then the send never reaches the Mac."""
    s.mac.receives, s.mac.lose_answer = False, True
    run(s)
    assert state(s) == AttemptState.DISPATCH_UNKNOWN


def _no_answer(s, monkeypatch) -> None:
    """The Mac got it, but its answer was lost."""
    s.mac.lose_answer = True
    run(s)


def _acknowledged(s, monkeypatch) -> None:
    def gone(*_args, **_kwargs):
        raise ConnectionResetError("private transport details")

    with monkeypatch.context() as patch:
        patch.setattr(s.mac, "receipt", gone)
        run(s)
    assert state(s) == AttemptState.ACKNOWLEDGED


def _receipt_ready(s, monkeypatch) -> None:
    s.mac.drop_picture = True
    run(s)
    s.mac.drop_picture = False
    assert state(s) == AttemptState.RECEIPT_READY


def _published(s, monkeypatch) -> None:
    """The picture is saved, then the app stops before the History write."""

    def stop(*_args):
        raise MacImageRefusal("stopped")

    with monkeypatch.context() as patch:
        patch.setattr(mac_image_collector.MacPictureCollector, "_result", stop)
        run(s)
    assert state(s) == AttemptState.RECEIPT_READY and len(pictures(s)) == 1


FAULTS = {
    "prepared": (_prepared, False),
    "lost": (_lost, False),
    "no-answer": (_no_answer, True),
    "acknowledged": (_acknowledged, True),
    "receipt-ready": (_receipt_ready, True),
    "published": (_published, True),
}


@pytest.mark.parametrize("fault", FAULTS)
def test_a_stop_at_every_state_keeps_the_slot_and_never_sends_twice(
    two, monkeypatch, fault
) -> None:
    s = two
    inject, settles = FAULTS[fault]
    inject(s, monkeypatch)
    sent = len(s.mac.sent)
    assert sent <= 1 and not s.local
    stopped = state(s)
    # Its own route is off, also while the other one is on: nothing moves and nothing runs here.
    for others in ((None,), (s.video,)):
        s.mac.calls.clear()
        restart(s, *others)
        assert state(s) == stopped and row(s.service).status == JobStatus.RUNNING
        assert held_mac_jobs(s.service.queue, "mac_image") == [JOB]
        assert not held_mac_jobs(s.service.queue, "mac_pilot")
        assert slot_is_taken(s) and not s.mac.calls and not s.local
    restart(s)
    assert len(s.mac.sent) == sent and not s.local
    if settles:
        assert state(s) == AttemptState.COMPLETED
        assert len(pictures(s)) == completions(s) == 1
        return
    if fault == "prepared":  # no send mark, so it was never sent: a plain failure frees the slot
        assert row(s.service).status == JobStatus.FAILED and not completions(s)
        assert not slot_is_taken(s)
        return
    assert slot_is_taken(s) and not completions(s)
    release_mac_job(s.service.queue, JOB, confirmed=True)
    assert state(s) == AttemptState.RELEASED and row(s.service).status == JobStatus.FAILED
    restart(s)
    assert not pictures(s) and not completions(s) and len(s.mac.sent) == sent
    assert not s.service.runner.reconcile_serial() and not slot_is_taken(s)


def test_a_released_attempt_never_publishes_when_the_mac_finishes_later(two, monkeypatch) -> None:
    s = two
    _acknowledged(s, monkeypatch)
    release_mac_job(s.service.queue, JOB, confirmed=True)
    s.mac.calls.clear()
    restart(s)
    assert state(s) == AttemptState.RELEASED and not s.mac.calls
    assert not pictures(s) and not completions(s)
    with pytest.raises(AttemptConflict):
        release_attempt(s.mac.repo, read_attempt(s.mac.repo, JOB))


def test_an_unconfirmed_release_and_a_foreign_attempt_are_refused(two, monkeypatch) -> None:
    s = two
    _no_answer(s, monkeypatch)
    if state(s) == AttemptState.DISPATCH_UNKNOWN:
        recheck(s.service)
    with pytest.raises(AttemptConflict, match="confirmation"):
        release_mac_job(s.service.queue, JOB, confirmed=False)
    identity = read_attempt(s.mac.repo, JOB).identity
    with pytest.raises(AttemptConflict):
        begin_attempt(s.mac.repo, replace(identity, target_id="mac_pilot"))


def test_a_replay_of_a_finished_mac_job_is_refused_not_run_here(two) -> None:
    s = two
    run(s)
    record = row(s.service)._normalized_record
    for again in (record, replace(record, job_id="again")):
        with pytest.raises(ValueError, match="does not keep that choice"):
            s.service.submit_njrs([again])
    join(s.service.runner)
    assert len(s.mac.sent) == 1 and not s.local
