"""IG-4: the owner's view of inbox batches (rows) and commands (Hold, Resume, Cancel, OK, Hold all batches)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.batch_inbox import InboxStore
from src.app.batch_inbox.controls import (
    STATE_CANCELLED,
    STATE_DEFERRED,
    STATE_HELD,
    STATE_NEEDS_OK,
    STATE_RUNNING,
    STATE_STALLED,
    STATE_WAITING,
    BatchInboxControls,
)
from src.app.batch_inbox.service import (
    HOLD_ALL_SETTING,
    LONG_JOB_WARNING,
    BatchInboxService,
    batch_token,
)
from src.queue.batch_membership import VERSIONED_DESCRIPTOR_KEY, build_inbox_descriptor
from src.queue.idle_batch_eligibility import DEFER_HELD_HIGHER, DEFER_PHONE_CONFIRM
from src.queue.job_model import JobStatus
from tests.app.batch_inbox.test_service import (
    BATCH_ID,
    NOW,
    FakeJobService,
    FakePlanner,
    hand_over,
    service,
)

TOKEN = batch_token(BATCH_ID)


class FakeQueue:
    """The queue surface the service and the controls use: holds, fence, job listing, removal, dispatch summary."""

    def __init__(self, repository: Any) -> None:
        self._repository = repository
        self.held: list[str] = []
        self.fenced = False
        self.deferred_reason: str | None = None
        self.running_ids: set[str] = set()

    def held_batches(self) -> tuple[str, ...]:
        return tuple(self.held)

    def hold_batch(self, token: str) -> bool:
        if token in self.held:
            return False
        self.held.append(token)
        return True

    def release_batch(self, token: str) -> bool:
        if token not in self.held:
            return False
        self.held.remove(token)
        return True

    def is_dispatch_fenced(self) -> bool:
        return self.fenced

    def dispatch_summary(self) -> dict[str, Any]:
        return {"deferred_low_reason": self.deferred_reason}

    def list_jobs(self, status: JobStatus | None = None) -> list[Any]:
        descriptor = build_inbox_descriptor(BATCH_ID, source_index=0, source_count=1)
        snapshot = {
            "normalized_job": {"provenance": {"metadata": {VERSIONED_DESCRIPTOR_KEY: descriptor}}}
        }
        return [
            SimpleNamespace(job_id=job_id, snapshot=snapshot, status=entry.status)
            for job_id, entry in self._repository.entries.items()
            if status is None or entry.status == status
        ]

    def remove_many(self, job_ids: list[str], reason: str) -> Any:
        removed, running = [], []
        for job_id in job_ids:
            entry = self._repository.entries[job_id]
            if entry.status == JobStatus.QUEUED:
                entry.status = JobStatus.CANCELLED
                removed.append(job_id)
            else:
                running.append(job_id)
        return SimpleNamespace(removed=tuple(removed), running=tuple(running))


class Jobs(FakeJobService):
    """``FakeJobService`` with the queue the controls need, plus the settings store."""

    def __init__(self) -> None:
        super().__init__()
        self.queue = FakeQueue(self.history_store)
        self.job_queue = self.queue
        self.settings: dict[str, Any] = {}
        self.history_store.get_setting = lambda key, default=None: self.settings.get(key, default)
        self.history_store.set_setting = lambda key, value: self.settings.__setitem__(key, value)


@pytest.fixture
def store(tmp_path: Path) -> InboxStore:
    store = InboxStore(tmp_path / "batch-inbox", clock=lambda: NOW)
    store.ensure()
    return store


@pytest.fixture
def jobs() -> Jobs:
    return Jobs()


def admit(store: InboxStore, jobs: Jobs, inbox: Any, count: int = 3, **kwargs: Any):
    hand_over(store, inbox.encode(inbox.batch()))
    svc = service(store, jobs, inbox, FakePlanner(count=count), **kwargs)
    svc.tick()
    return svc, BatchInboxControls(svc, jobs)


def only_row(controls: BatchInboxControls):
    (row,) = controls.snapshot().rows
    return row


def test_an_admitted_batch_is_one_row_with_its_counts(store, jobs, inbox) -> None:
    _svc, controls = admit(store, jobs, inbox, count=3)
    ids = list(jobs.history_store.entries)
    jobs.history_store.entries[ids[0]].status = JobStatus.COMPLETED
    jobs.history_store.entries[ids[1]].status = JobStatus.RUNNING

    row = only_row(controls)

    assert (row.batch_id, row.token, row.priority) == (BATCH_ID, TOKEN, "LOW")
    assert row.state == STATE_RUNNING
    assert (row.waiting, row.running, row.done, row.failed, row.not_admitted) == (1, 1, 1, 0, 0)
    assert "1 running" in row.counts_text
    assert (row.can_hold, row.can_cancel, row.can_resume, row.can_approve) == (
        True,
        True,
        False,
        False,
    )


def test_a_batch_not_yet_planned_after_a_restart_shows_no_counts(store, jobs, inbox) -> None:
    admit(store, jobs, inbox)
    fresh = service(store, jobs, inbox, FakePlanner())  # no pass has run yet

    row = only_row(BatchInboxControls(fresh, jobs))

    assert row.waiting is None
    assert "not planned yet" in row.counts_text


def test_a_planned_batch_that_is_held_counts_its_jobs_as_not_yet_admitted(
    store, jobs, inbox
) -> None:
    jobs.settings[HOLD_ALL_SETTING] = True
    hand_over(store, inbox.encode(inbox.batch()))
    svc = service(store, jobs, inbox, FakePlanner(count=4))
    svc.tick()

    row = only_row(BatchInboxControls(svc, jobs))

    assert row.state == STATE_HELD
    assert (row.waiting, row.not_admitted) == (0, 4)


def test_waiting_for_your_work_is_the_plain_state(store, jobs, inbox) -> None:
    _svc, controls = admit(store, jobs, inbox)
    assert only_row(controls).state == STATE_WAITING


def test_the_defer_reason_is_shown_while_jobs_wait(store, jobs, inbox) -> None:
    _svc, controls = admit(store, jobs, inbox)
    jobs.queue.deferred_reason = DEFER_PHONE_CONFIRM

    row = only_row(controls)

    assert row.state == STATE_DEFERRED
    assert row.state_text == "deferred: a phone request is being confirmed"

    jobs.queue.deferred_reason = DEFER_HELD_HIGHER
    assert "WebUI" in only_row(controls).state_text


def test_a_running_job_outranks_the_defer_reason(store, jobs, inbox) -> None:
    _svc, controls = admit(store, jobs, inbox)
    jobs.queue.deferred_reason = DEFER_PHONE_CONFIRM
    next(iter(jobs.history_store.entries.values())).status = JobStatus.RUNNING

    assert only_row(controls).state == STATE_RUNNING


def test_hold_and_resume_go_through_the_queue_hold_set(store, jobs, inbox) -> None:
    _svc, controls = admit(store, jobs, inbox)

    held = controls.run("hold", BATCH_ID)
    assert held.ok
    assert jobs.queue.held == [TOKEN]
    row = only_row(controls)
    assert (row.state, row.held, row.can_hold, row.can_resume) == (STATE_HELD, True, False, True)

    resumed = controls.run("resume", BATCH_ID)
    assert resumed.ok
    assert jobs.queue.held == []
    assert only_row(controls).state == STATE_WAITING


def test_holding_twice_says_it_was_already_held(store, jobs, inbox) -> None:
    _svc, controls = admit(store, jobs, inbox)
    controls.run("hold", BATCH_ID)

    assert "already" in controls.run("hold", BATCH_ID).message


def test_cancel_removes_waiting_jobs_and_leaves_running_ones(store, jobs, inbox) -> None:
    svc, controls = admit(store, jobs, inbox, count=3)
    ids = list(jobs.history_store.entries)
    jobs.history_store.entries[ids[0]].status = JobStatus.RUNNING
    controls.run("hold", BATCH_ID)

    result = controls.run("cancel", BATCH_ID)

    assert result.ok
    assert "2 waiting jobs removed" in result.message
    assert "1 running job will finish" in result.message
    statuses = [entry.status for entry in jobs.history_store.entries.values()]
    assert statuses.count(JobStatus.CANCELLED) == 2
    assert jobs.queue.held == []  # no stale hold
    assert store.record(BATCH_ID).status == "cancelled"
    # While its job still runs the row stays, as cancelled; once it finishes the row goes.
    assert only_row(controls).state == STATE_CANCELLED
    jobs.history_store.entries[ids[0]].status = JobStatus.COMPLETED
    assert controls.snapshot().rows == ()
    # Nothing more is admitted for a cancelled batch.
    calls = len(jobs.calls)
    svc.tick()
    assert len(jobs.calls) == calls


def test_a_cancelled_batch_is_never_planned_again_after_a_restart(store, jobs, inbox) -> None:
    _svc, controls = admit(store, jobs, inbox, count=12)
    controls.run("cancel", BATCH_ID)
    calls = len(jobs.calls)

    again = service(store, jobs, inbox, FakePlanner(count=12))
    again.tick()

    assert len(jobs.calls) == calls


def test_a_long_job_batch_shows_needs_your_ok_and_the_tap_admits_it(store, jobs, inbox) -> None:
    hand_over(store, inbox.encode(inbox.batch()))
    svc = service(store, jobs, inbox, FakePlanner(), estimate=lambda record: 1800.0)
    svc.tick()
    controls = BatchInboxControls(svc, jobs)

    row = only_row(controls)
    assert row.state == STATE_NEEDS_OK
    assert row.state_text == f"needs your OK: {LONG_JOB_WARNING}"
    assert row.can_approve

    result = controls.run("approve", BATCH_ID)
    assert result.ok
    assert svc.tick().state == "admitted"
    assert not only_row(controls).can_approve


def test_approve_does_nothing_for_a_batch_that_is_not_waiting(store, jobs, inbox) -> None:
    _svc, controls = admit(store, jobs, inbox)

    result = controls.run("approve", BATCH_ID)

    assert not result.ok
    assert result.level == "warning"


def test_a_stalled_batch_shows_why(store, jobs, inbox) -> None:
    _svc, controls = admit(store, jobs, inbox)
    store.stall(BATCH_ID, "a model went missing")

    row = only_row(controls)

    assert row.state == STATE_STALLED
    assert row.state_text == "stalled: a model went missing"


def test_a_finished_batch_has_no_row(store, jobs, inbox) -> None:
    svc, controls = admit(store, jobs, inbox, count=2)
    jobs.history_store.finish()
    svc.tick()

    assert controls.snapshot().rows == ()


def test_hold_all_holds_known_batches_and_every_batch_that_arrives_later(
    store, jobs, inbox
) -> None:
    svc, controls = admit(store, jobs, inbox, count=12)

    assert controls.run("hold_all").ok
    assert jobs.settings[HOLD_ALL_SETTING] is True
    assert jobs.queue.held == [TOKEN]
    snapshot = controls.snapshot()
    assert snapshot.hold_all
    assert snapshot.rows[0].state == STATE_HELD
    assert not snapshot.rows[0].can_resume  # turn the switch off first
    assert "Hold all" in controls.run("resume", BATCH_ID).message
    assert jobs.queue.held == [TOKEN]

    # A hold-all batch is not topped up, even if the individual hold was somehow lost.
    jobs.queue.held.clear()
    jobs.history_store.finish()
    submitted = len(jobs.submitted)
    assert svc.tick().state == "held"
    assert jobs.queue.held == [TOKEN]
    assert len(jobs.submitted) == submitted


def test_a_new_batch_arrives_held_while_hold_all_is_on(store, jobs, inbox) -> None:
    jobs.settings[HOLD_ALL_SETTING] = True
    hand_over(store, inbox.encode(inbox.batch()))
    svc = service(store, jobs, inbox, FakePlanner())

    assert svc.tick().state == "held"
    assert jobs.calls == []
    assert jobs.queue.held == [TOKEN]


def test_turning_hold_all_off_releases_the_inbox_holds_only(store, jobs, inbox) -> None:
    svc, controls = admit(store, jobs, inbox, count=12)
    controls.run("hold_all")
    jobs.queue.held.append("review:other")

    assert controls.run("release_all").ok

    assert jobs.queue.held == ["review:other"]
    assert jobs.settings[HOLD_ALL_SETTING] is False
    assert svc.tick().state == "admitted" or svc.tick().state == "waiting"


def test_a_command_never_raises(store, jobs, inbox) -> None:
    _svc, controls = admit(store, jobs, inbox)

    unknown = controls.run("nonsense", BATCH_ID)
    missing = controls.run("cancel", "no-such-batch")
    jobs.queue.hold_batch = lambda token: (_ for _ in ()).throw(OSError("disk full"))
    broken = controls.run("hold", BATCH_ID)

    assert not unknown.ok
    assert not missing.ok
    assert not broken.ok
    assert "disk full" in broken.message


def test_an_unreadable_dispatch_summary_still_shows_the_row(store, jobs, inbox) -> None:
    _svc, controls = admit(store, jobs, inbox)
    jobs.queue.dispatch_summary = lambda: (_ for _ in ()).throw(RuntimeError("busy"))

    assert only_row(controls).state == STATE_WAITING


def test_the_service_exposes_its_planned_job_ids_only_after_planning(store, jobs, inbox) -> None:
    hand_over(store, inbox.encode(inbox.batch()))
    svc = service(store, jobs, inbox, FakePlanner(count=2))
    assert svc.job_ids_of(BATCH_ID) is None
    svc.tick()
    assert svc.job_ids_of(BATCH_ID) == tuple(jobs.history_store.entries)


def test_hold_all_reads_false_when_the_setting_cannot_be_read(store, jobs, inbox) -> None:
    svc = BatchInboxService(
        store, SimpleNamespace(queue=None, history_store=None), {}, source_roots=[]
    )
    assert svc.hold_all_enabled() is False
