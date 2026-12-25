"""FARM-6A: an unreachable Mac waits, an unreadable record has its own release, and an old hold is reported."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from src.controller.app_controller_services.dispatch_hold_status import describe_dispatch_hold
from src.queue import mac_hold_watch, serial_attempt_runtime
from src.queue.job_model import JobStatus
from src.queue.mac_hold_watch import AGE_SECONDS, STALL_SECONDS, MacHoldWatch
from src.queue.serial_attempt import (
    CHOICE_KEY,
    CONSENT_KEY,
    AttemptConflict,
    AttemptState,
    worker_of,
)
from src.queue.serial_attempt_repository import (
    SERIAL_WRITER_VERSION,
    UNREADABLE_RECORD,
    fence_writer,
    owns_serial_attempt,
    read_attempt,
    release_unreadable,
    release_writer,
)
from src.services.mac_pilot_desk import MacPilotDesk, UnreadableRecord
from src.services.serial_pilot import held_mac_jobs, release_mac_job, unreadable_mac_job
from tests.app.test_mac_image_route import (  # noqa: F401 - stack is a fixture
    JOB,
    completions,
    join,
    recheck,
    row,
    run,
    stack,
)
from tests.helpers.serial_pilot import pilot_job


def gone(**_kwargs):
    raise ConnectionRefusedError("private transport details")


def set_clock(service, now: list[float]) -> None:
    service.job_queue.serial_routes._clock = lambda: now[0]


def local_job(s, name: str) -> None:
    s.service.job_queue.submit(pilot_job(s.tmp, name, None))


# 1. An unreachable Mac --------------------------------------------------------------------------------------------


def test_an_unreachable_mac_lets_the_job_wait_and_pc_jobs_pass(stack, monkeypatch, caplog) -> None:  # noqa: F811
    s, now = stack, [100.0]
    set_clock(s.service, now)
    looks = []
    monkeypatch.setattr(s.mac, "observe", lambda **_: looks.append(now[0]) or gone())
    run(s)
    queue = s.service.job_queue
    found = row(s.service)
    assert found.status == JobStatus.QUEUED and found.error_message is None
    assert not owns_serial_attempt(s.mac.repo, JOB) and not s.mac.sent and not s.local
    line = describe_dispatch_hold(queue)
    assert "1 waiting because the Mac cannot be reached" in line and "route is off" not in line
    assert "private" not in caplog.text and "waits: the Mac cannot be reached" in caplog.text

    local_job(s, "pc-job")
    claimed = queue.claim_next_job()
    assert claimed is not None and claimed.job_id == "pc-job"
    queue.mark_completed("pc-job", {"success": True})

    # Every look doubles the pause, up to the limit; between two looks nothing asks the Mac.
    for pause in (30, 60, 120, 240, 480, 600, 600):
        before = len(looks)
        now[0] += pause - 1
        assert queue.claim_next_job() is None and len(looks) == before
        now[0] += 1
        assert s.service.run_next_now()
        join(s.service.runner)
        assert len(looks) == before + 1
        assert row(s.service).status == JobStatus.QUEUED

    monkeypatch.undo()
    now[0] += 600
    assert s.service.run_next_now()
    join(s.service.runner)
    assert len(s.mac.sent) == 1 and not s.local
    assert not queue.serial_routes._waits


def test_a_waiting_job_survives_a_restart_and_can_be_removed(stack, monkeypatch) -> None:  # noqa: F811
    s = stack
    monkeypatch.setattr(s.mac, "observe", gone)
    run(s)
    s.service = s.reopen()
    assert row(s.service).status == JobStatus.QUEUED and not s.mac.sent
    assert s.service.run_next_now()
    join(s.service.runner)
    assert row(s.service).status == JobStatus.QUEUED and not s.mac.sent
    outcomes = s.service.job_queue.cancel_queued_jobs([JOB, JOB])
    assert row(s.service).status == JobStatus.CANCELLED and len(outcomes) == 1


def test_cancel_while_asking_an_unreachable_mac_ends_the_job(stack, monkeypatch) -> None:  # noqa: F811
    s = stack

    def cancelled(**_kwargs):
        s.service.runner._cancel_current.set()
        gone()

    monkeypatch.setattr(s.mac, "observe", cancelled)
    run(s)
    assert row(s.service).status == JobStatus.FAILED and not s.mac.sent
    assert not s.service.job_queue._serial_attempt_ids


def test_a_mac_lost_after_begin_gives_the_job_back(stack, monkeypatch) -> None:  # noqa: F811
    s, real, calls = stack, stack.mac.observe, []

    def second_is_gone(**kwargs):
        calls.append(1)
        return real(**kwargs) if len(calls) == 1 else gone()

    monkeypatch.setattr(s.mac, "observe", second_is_gone)
    run(s)
    assert len(calls) == 2 and row(s.service).status == JobStatus.QUEUED
    assert not owns_serial_attempt(s.mac.repo, JOB) and not s.mac.sent
    assert not s.service.job_queue._serial_attempt_ids


@pytest.mark.parametrize("two_slots", [True, False])
def test_a_close_between_begin_and_send_gives_the_job_back(stack, monkeypatch, two_slots) -> None:  # noqa: F811
    """With two slots the job goes back. With one it ends as before: a plain failure that says nothing was sent."""
    s, real, calls = stack, stack.mac.observe, []

    def closes_at_the_second(**kwargs):
        calls.append(1)
        if len(calls) == 2:
            s.service.job_queue._two_slots = two_slots
            s.service.job_queue.request_dispatch_fence()
        return real(**kwargs)

    monkeypatch.setattr(s.mac, "observe", closes_at_the_second)
    run(s)
    assert len(calls) == 2 and not s.mac.sent
    assert row(s.service).status == (JobStatus.QUEUED if two_slots else JobStatus.FAILED)
    assert not owns_serial_attempt(s.mac.repo, JOB) or not two_slots


def test_a_send_without_an_answer_is_held_and_never_goes_back(stack, monkeypatch) -> None:  # noqa: F811
    s = stack
    real = s.mac.submit

    def sent_then_lost(*args, **kwargs):
        real(*args, **kwargs)
        gone()

    monkeypatch.setattr(s.mac, "submit", sent_then_lost)
    run(s)
    assert read_attempt(s.mac.repo, JOB).state == AttemptState.DISPATCH_UNKNOWN
    assert row(s.service).status == JobStatus.RUNNING and len(s.mac.sent) == 1
    assert not serial_attempt_runtime.return_unsent(s.service.job_queue, JOB, wait=True)
    assert row(s.service).status == JobStatus.RUNNING


# 2. An unreadable record ------------------------------------------------------------------------------------------


def run_open(s) -> None:
    """The Mac has the job, and its picture never arrives: the job stays open."""
    s.mac.drop_picture = True
    run(s)
    assert row(s.service).status == JobStatus.RUNNING and len(s.mac.sent) == 1


def damage(s, raw: str | None = None) -> str:
    """The stored record as a newer version, or a fault, may leave it. Then a restart."""
    with s.mac.repo.transaction() as connection:
        text = connection.execute(
            "SELECT execution_metadata FROM jobs WHERE job_id = ?", (JOB,)
        ).fetchone()[0]
        if raw is None:
            data = json.loads(text)
            data["serial_attempt"]["version"] = 99
            raw = json.dumps(data)
        connection.execute("UPDATE jobs SET execution_metadata = ? WHERE job_id = ?", (raw, JOB))
    s.service = s.reopen()
    return raw


@pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")
@pytest.mark.parametrize("raw", [None, '{"serial_attempt": null}', '{"serial_attempt": {'])
def test_an_unreadable_record_needs_its_own_confirmation(stack, raw) -> None:  # noqa: F811
    s = stack
    run_open(s)
    raw = damage(s, raw)
    queue = s.service.job_queue
    assert held_mac_jobs(queue) == [JOB] and unreadable_mac_job(queue, JOB)
    local_job(s, "pc-job")
    assert "cannot read its record" in describe_dispatch_hold(queue)
    s.service.runner.recheck_serial()
    join(s.service.runner)
    assert queue.claim_next_job() is None  # it never releases itself
    for answers in ({"confirmed": True}, {"confirmed": False, "unreadable": True}):
        with pytest.raises(AttemptConflict):
            release_mac_job(queue, JOB, **answers)
    assert queue.claim_next_job() is None

    release_mac_job(queue, JOB, confirmed=True, unreadable=True)
    found = row(s.service)
    assert found.status == JobStatus.FAILED and "Not sent again" in found.error_message
    assert found.result[UNREADABLE_RECORD] == raw
    with pytest.raises(AttemptConflict):  # the second click
        release_mac_job(queue, JOB, confirmed=True, unreadable=True)
    assert len(s.mac.sent) == 1 and not completions(s)
    claimed = queue.claim_next_job()
    assert claimed is not None and claimed.job_id == "pc-job"
    queue.mark_completed("pc-job", {"success": True})

    s.service = s.reopen()
    assert row(s.service).status == JobStatus.FAILED and not held_mac_jobs(s.service.job_queue)
    assert s.service.job_queue.claim_next_job() is None and len(s.mac.sent) == 1


def test_a_readable_record_cannot_take_the_forced_release(stack) -> None:  # noqa: F811
    s = stack
    run_open(s)
    with pytest.raises(AttemptConflict):
        release_mac_job(s.service.job_queue, JOB, confirmed=True, unreadable=True)
    with pytest.raises(AttemptConflict):
        release_unreadable(s.mac.repo, JOB)
    assert owns_serial_attempt(s.mac.repo, JOB)
    release_mac_job(s.service.job_queue, JOB, confirmed=True)
    assert row(s.service).status == JobStatus.FAILED


def test_the_desk_asks_the_second_question(stack) -> None:  # noqa: F811
    s = stack
    run_open(s)
    damage(s)
    desk = MacPilotDesk(s.service, None, None, None, output_root=s.tmp)
    desk.target = "mac_image"
    with pytest.raises(AttemptConflict, match="nothing to look up"):
        desk.check_again()
    with pytest.raises(UnreadableRecord, match="may have finished it"):
        desk.release(confirmed=True)
    assert "Released" in desk.release(confirmed=True, unreadable=True)
    with pytest.raises(AttemptConflict):
        desk.release(confirmed=True, unreadable=True)
    assert len(s.mac.sent) == 1


# 4. Stall and age -------------------------------------------------------------------------------------------------


def test_a_job_that_does_not_move_is_reported_once(caplog) -> None:
    now = [0.0]
    watch = MacHoldWatch(clock=lambda: now[0])
    begun = datetime.now(UTC)
    watch.observe({"a": (begun, (1,))})
    now[0] = STALL_SECONDS - 1
    assert watch.holds()[0].late == ""
    now[0] = STALL_SECONDS
    with caplog.at_level(logging.WARNING):
        assert "has not moved for 30 min" in watch.holds()[0].late
        watch.observe({"a": (begun, (1,))})  # another look at the same record is no progress
        assert watch.holds()[0].late
    assert caplog.text.count("MAC_HOLD_LATE") == 1
    watch.observe({"a": (begun, (2,))})
    assert watch.holds()[0].late == ""
    watch.observe({})
    assert watch.holds() == ()


def test_an_old_job_is_reported_also_after_a_restart() -> None:
    old = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=AGE_SECONDS + 60)
    watch = MacHoldWatch()
    watch.observe({"a": (old, (1,)), "b": (None, None)})
    aged, unreadable = watch.holds()
    assert "has been open for 2 h" in aged.late and not aged.unreadable
    assert unreadable.unreadable and unreadable.late == mac_hold_watch.UNREADABLE_WORDS


def test_a_late_job_is_only_reported(stack) -> None:  # noqa: F811
    s = stack
    run_open(s)
    queue, before = s.service.job_queue, read_attempt(s.mac.repo, JOB)
    local_job(s, "pc-job")
    assert "has not moved" not in describe_dispatch_hold(queue)
    queue.serial_routes.watch._clock = lambda: 10**9
    assert "has not moved for" in describe_dispatch_hold(queue)
    asked = len(s.mac.calls)
    assert queue.claim_next_job() is None and read_attempt(s.mac.repo, JOB) == before
    assert len(s.mac.calls) == asked and len(s.mac.sent) == 1
    recheck(s.service)  # Check again reads; it does not send
    assert len(s.mac.sent) == 1


# 5. The worker and the database fence -----------------------------------------------------------------------------


@pytest.mark.parametrize("key", [CONSENT_KEY, CHOICE_KEY])
def test_the_writer_fence_covers_either_mark(stack, key) -> None:  # noqa: F811
    repo = stack.mac.repo
    snapshot = json.dumps({"metadata": {key: "damaged"}}, separators=(",", ":"))

    def version(connection) -> int:
        query = "SELECT value FROM repository_metadata WHERE key='schema_version'"
        return int(connection.execute(query).fetchone()[0])

    with repo.transaction() as connection:
        fence_writer(connection, '{"metadata":{}}')
        assert version(connection) == 1
        fence_writer(connection, snapshot)
        assert version(connection) == SERIAL_WRITER_VERSION
        release_writer(connection, '{"metadata":{}}')
        assert version(connection) == SERIAL_WRITER_VERSION
        release_writer(connection, snapshot)
        assert version(connection) == 1


def test_one_function_names_the_worker() -> None:
    def record(**metadata):
        return SimpleNamespace(job_id="j", extra_metadata=metadata)

    consent = {"job_id": "j", "target": "mac_image"}
    assert worker_of(record()) == "local" and worker_of(None) == "local"
    assert worker_of(record(**{CONSENT_KEY: consent})) == "mac"
    assert worker_of(record(**{CHOICE_KEY: {"worker": "mac"}})) == "unreadable"
    assert worker_of(record(**{CONSENT_KEY: "damaged"})) == "unreadable"
