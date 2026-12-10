"""IG-3 admission: deterministic ids, a window of LOW jobs through ``submit_njrs`` only, and restart reconciliation."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.batch_inbox import BatchRejected, InboxStore, RejectReason
from src.app.batch_inbox.planning import inbox_job_id
from src.app.batch_inbox.schema import INTENT_VIDEO_WORKFLOW
from src.app.batch_inbox.service import (
    LONG_JOB_WARNING,
    BatchInboxService,
    batch_token,
)
from src.pipeline.cli_njr_builder import build_cli_njr
from src.queue.batch_membership import VERSIONED_DESCRIPTOR_KEY, BatchKind
from src.queue.job_model import JobPriority, JobStatus

BATCH_ID = "lim-video-2026-12-08"
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


class FakeQueue:
    def __init__(self) -> None:
        self.held: tuple[str, ...] = ()
        self.fenced = False
        self.held_error: Exception | None = None

    def held_batches(self) -> tuple[str, ...]:
        if self.held_error is not None:
            raise self.held_error
        return self.held

    def is_dispatch_fenced(self) -> bool:
        return self.fenced


class FakeRepository:
    """The durable job store: it survives a service restart, as ``state/jobs.sqlite3`` does."""

    def __init__(self) -> None:
        self.entries: dict[str, SimpleNamespace] = {}

    def get_job_entries(self, job_ids: list[str]) -> dict[str, SimpleNamespace]:
        return {job_id: self.entries[job_id] for job_id in job_ids if job_id in self.entries}

    def finish(self, *job_ids: str, status: JobStatus = JobStatus.COMPLETED) -> None:
        for job_id in job_ids or tuple(self.entries):
            self.entries[job_id].status = status


class FakeJobService:
    def __init__(self) -> None:
        self.queue = FakeQueue()
        self.history_store = FakeRepository()
        self.calls: list[tuple[list[Any], Any]] = []
        self.fail_next: Exception | None = None
        self.commit_before_failing = False

    def submit_njrs(self, records: list[Any], policy: Any = None) -> list[str]:
        if self.fail_next is not None and not self.commit_before_failing:
            error, self.fail_next = self.fail_next, None
            raise error
        self.calls.append((list(records), policy))
        for record in records:
            assert record.job_id not in self.history_store.entries, "admitted twice"
            self.history_store.entries[record.job_id] = SimpleNamespace(
                status=JobStatus.QUEUED, record=record
            )
        if self.fail_next is not None:
            error, self.fail_next = self.fail_next, None
            raise error
        return [record.job_id for record in records]

    @property
    def submitted(self) -> list[Any]:
        return [record for records, _policy in self.calls for record in records]


class FakePlanner:
    """Plans ``count`` plain txt2img records per intent through the real CLI builder."""

    def __init__(self, count: int = 1, error: Exception | None = None) -> None:
        self.count = count
        self.error = error
        self.calls = 0

    def plan(self, batch: Any, index: int, intent: Any) -> list[Any]:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return [
            build_cli_njr(
                prompt=f"intent {index} job {n}",
                config={"txt2img": {"model": "model-a.safetensors", "steps": 4, "seed": n}},
                batch_size=1,
            )
            for n in range(self.count)
        ]


@pytest.fixture
def store(tmp_path: Path) -> InboxStore:
    store = InboxStore(tmp_path / "batch-inbox", clock=lambda: NOW)
    store.ensure()
    return store


@pytest.fixture
def jobs() -> FakeJobService:
    return FakeJobService()


def hand_over(store: InboxStore, data: bytes, name: str = f"{BATCH_ID}.batch.json") -> None:
    temp = store.incoming / f"{name}.tmp"
    temp.write_bytes(data)
    os.replace(temp, store.incoming / name)


def service(
    store: InboxStore, jobs: FakeJobService, inbox: Any, planner: FakePlanner, **kwargs: Any
) -> BatchInboxService:
    return BatchInboxService(
        store, jobs, {INTENT_VIDEO_WORKFLOW: planner}, source_roots=[inbox.root], **kwargs
    )


def digest(store: InboxStore) -> str:
    record = store.record(BATCH_ID)
    assert record is not None
    return record.digest


def test_job_ids_are_deterministic_and_distinct() -> None:
    first = inbox_job_id("b", "sha256:1", 0, 0)
    assert first == inbox_job_id("b", "sha256:1", 0, 0)
    assert len(first) == 32
    assert (
        len({first, inbox_job_id("b", "sha256:1", 0, 1), inbox_job_id("b", "sha256:1", 1, 0)}) == 3
    )
    assert first != inbox_job_id("b", "sha256:2", 0, 0)
    assert first != inbox_job_id("c", "sha256:1", 0, 0)


def test_an_empty_inbox_is_idle(store, jobs, inbox) -> None:
    assert service(store, jobs, inbox, FakePlanner()).tick().state == "idle"
    assert jobs.calls == []


def test_a_batch_is_admitted_once_at_low_priority_with_the_inbox_descriptor(
    store, jobs, inbox
) -> None:
    hand_over(store, inbox.encode(inbox.batch()))
    svc = service(store, jobs, inbox, FakePlanner(count=2))

    result = svc.tick()

    expected = tuple(inbox_job_id(BATCH_ID, digest(store), 0, n) for n in range(2))
    assert (result.state, result.batch_id, result.admitted) == ("admitted", BATCH_ID, expected)
    ((records, policy),) = jobs.calls
    assert policy.priority is JobPriority.LOW
    assert tuple(record.job_id for record in records) == expected
    descriptor = records[0].provenance.metadata[VERSIONED_DESCRIPTOR_KEY]
    assert descriptor["batch_kind"] == BatchKind.INBOX.value
    assert descriptor["batch_id"] == BATCH_ID
    assert descriptor["label"] == "LIM-VIDEO re-run"
    assert descriptor["digest"] == digest(store)
    # Every job is one batch for History: the same descriptor identity on both.
    assert {r.provenance.metadata[VERSIONED_DESCRIPTOR_KEY]["batch_id"] for r in records} == {
        BATCH_ID
    }


def test_a_restart_never_admits_a_job_twice(store, jobs, inbox) -> None:
    hand_over(store, inbox.encode(inbox.batch()))
    service(store, jobs, inbox, FakePlanner(count=3)).tick()

    # A fresh service, as after an app restart: the store and the job repository are what survive.
    again = service(store, jobs, inbox, FakePlanner(count=3))
    assert again.tick().state == "waiting"
    jobs.history_store.finish()
    assert again.tick().state == "done"
    assert len(jobs.submitted) == 3
    assert store.record(BATCH_ID).status == "done"
    assert service(store, jobs, inbox, FakePlanner(count=3)).tick().state == "idle"


def test_the_window_admits_ten_then_tops_up_as_jobs_finish(store, jobs, inbox) -> None:
    hand_over(store, inbox.encode(inbox.batch()))
    svc = service(store, jobs, inbox, FakePlanner(count=25))

    assert len(svc.tick().admitted) == 10
    assert svc.tick().state == "waiting"  # ten are active: no room
    first_three = [record.job_id for record in jobs.submitted[:3]]
    jobs.history_store.finish(*first_three)

    topped = svc.tick()
    assert len(topped.admitted) == 3
    assert topped.admitted[0] == inbox_job_id(BATCH_ID, digest(store), 0, 10)  # plan order
    jobs.history_store.finish()
    assert len(svc.tick().admitted) == 10
    jobs.history_store.finish()
    assert len(svc.tick().admitted) == 2
    jobs.history_store.finish(status=JobStatus.FAILED)
    assert svc.tick().state == "done"  # failed jobs are finished jobs; the batch is not retried
    assert len(jobs.submitted) == 25 == len({r.job_id for r in jobs.submitted})


def test_a_restart_mid_batch_tops_up_from_where_it_was(store, jobs, inbox) -> None:
    hand_over(store, inbox.encode(inbox.batch()))
    service(store, jobs, inbox, FakePlanner(count=12)).tick()
    jobs.history_store.finish()

    result = service(store, jobs, inbox, FakePlanner(count=12)).tick()

    assert result.admitted == tuple(inbox_job_id(BATCH_ID, digest(store), 0, n) for n in (10, 11))


def test_a_held_batch_is_not_topped_up(store, jobs, inbox) -> None:
    hand_over(store, inbox.encode(inbox.batch()))
    svc = service(store, jobs, inbox, FakePlanner(count=12))
    svc.tick()
    jobs.history_store.finish()
    jobs.queue.held = (batch_token(BATCH_ID),)

    assert svc.tick().state == "held"
    assert len(jobs.submitted) == 10
    jobs.queue.held = ()
    assert len(svc.tick().admitted) == 2


def test_an_unreadable_hold_set_never_stops_the_service(store, jobs, inbox) -> None:
    hand_over(store, inbox.encode(inbox.batch()))
    jobs.queue.held_error = ValueError("held_batches setting is corrupt")

    assert service(store, jobs, inbox, FakePlanner()).tick().state == "admitted"


def test_a_fenced_queue_admits_nothing(store, jobs, inbox) -> None:
    hand_over(store, inbox.encode(inbox.batch()))
    jobs.queue.fenced = True

    assert service(store, jobs, inbox, FakePlanner()).tick().state == "fenced"
    assert jobs.calls == []


def test_a_long_job_waits_for_the_owner_ok_then_runs(store, jobs, inbox) -> None:
    hand_over(store, inbox.encode(inbox.batch()))
    svc = service(store, jobs, inbox, FakePlanner(), estimate=lambda record: 1800.0)

    result = svc.tick()
    assert (result.state, result.detail) == ("needs_ok", LONG_JOB_WARNING)
    record = store.record(BATCH_ID)
    assert (record.status, record.detail) == ("needs_ok", LONG_JOB_WARNING)
    assert svc.tick().state == "idle"  # held for the owner's tap; nothing is admitted
    assert jobs.calls == []

    store.approve_warnings(BATCH_ID, [LONG_JOB_WARNING])
    assert svc.tick().state == "admitted"
    assert store.record(BATCH_ID).approved_warnings == (LONG_JOB_WARNING,)


def test_a_short_or_unknown_estimate_needs_no_ok(store, jobs, inbox) -> None:
    hand_over(store, inbox.encode(inbox.batch()))

    def broken(record: Any) -> float | None:
        raise RuntimeError("no stats")

    assert service(store, jobs, inbox, FakePlanner(), estimate=broken).tick().state == "admitted"


def test_an_owner_plan_that_declares_the_warning_needs_no_tap(store, jobs, inbox) -> None:
    batch = inbox.batch(
        authorization={"kind": "owner_plan", "reference": "plan 2026-12-09"},
        accepted_warnings=["experimental_workflow", LONG_JOB_WARNING],
    )
    hand_over(store, inbox.encode(batch))

    svc = service(store, jobs, inbox, FakePlanner(), estimate=lambda record: 1800.0)
    assert svc.tick().state == "admitted"


def test_a_missing_model_refuses_the_batch_and_downloads_nothing(store, jobs, inbox) -> None:
    hand_over(store, inbox.encode(inbox.batch()))
    missing = BatchRejected(RejectReason.MODEL_MISSING, "wan.safetensors is not installed")

    result = service(store, jobs, inbox, FakePlanner(error=missing)).tick()

    assert result.state == "rejected"
    assert result.detail.startswith("model_missing")
    assert store.record(BATCH_ID) is None or store.record(BATCH_ID).status != "received"
    assert jobs.calls == []


def test_a_planning_error_is_a_refusal_not_a_crash(store, jobs, inbox) -> None:
    hand_over(store, inbox.encode(inbox.batch()))

    result = service(store, jobs, inbox, FakePlanner(error=ValueError("bad field"))).tick()

    assert (result.state, result.detail) == ("rejected", "planning_failed: bad field")


def test_a_refusal_after_jobs_were_queued_stalls_instead(store, jobs, inbox) -> None:
    hand_over(store, inbox.encode(inbox.batch()))
    service(store, jobs, inbox, FakePlanner(count=12)).tick()
    jobs.history_store.finish()

    missing = BatchRejected(RejectReason.MODEL_MISSING, "the model was removed")
    result = service(store, jobs, inbox, FakePlanner(error=missing)).tick()

    assert result.state == "stalled"
    assert store.record(BATCH_ID).status == "stalled"
    assert len(jobs.submitted) == 10


def test_a_submission_error_after_the_commit_counts_the_jobs(store, jobs, inbox) -> None:
    hand_over(store, inbox.encode(inbox.batch()))
    jobs.fail_next, jobs.commit_before_failing = RuntimeError("late"), True

    result = service(store, jobs, inbox, FakePlanner(count=2)).tick()

    assert len(result.admitted) == 2


def test_a_failed_submission_is_retried_next_pass(store, jobs, inbox) -> None:
    hand_over(store, inbox.encode(inbox.batch()))
    jobs.fail_next = RuntimeError("database busy")
    svc = service(store, jobs, inbox, FakePlanner(count=2))

    assert svc.tick().admitted == ()
    assert len(svc.tick().admitted) == 2


def test_reprocess_records_go_through_the_reprocess_wrapper(
    store, jobs, inbox, monkeypatch
) -> None:
    from src.app.batch_inbox import service as service_module

    hand_over(store, inbox.encode(inbox.batch()))
    seen: list[tuple[list[str], str, Any]] = []

    def submit_reprocess(
        job_service: Any, records: list[Any], *, surface: str, policy: Any
    ) -> None:
        seen.append(([r.job_id for r in records], surface, policy.priority))
        job_service.submit_njrs(records, policy)

    monkeypatch.setattr(service_module, "is_reprocess", lambda record: True)
    svc = service(store, jobs, inbox, FakePlanner(), submit_reprocess=submit_reprocess)

    svc.tick()

    ((ids, surface, priority),) = seen
    assert surface == "batch_inbox" and priority is JobPriority.LOW and len(ids) == 1


def test_the_window_must_hold_a_job(store, jobs, inbox) -> None:
    with pytest.raises(ValueError):
        service(store, jobs, inbox, FakePlanner(), window=0)


def test_start_returns_a_stop_event_and_ticks_on_a_tracked_thread(store, jobs, inbox) -> None:
    svc = service(store, jobs, inbox, FakePlanner())
    stop = svc.start(interval_s=0.01)
    try:
        hand_over(store, inbox.encode(inbox.batch()))
        for _ in range(500):
            if jobs.calls:
                break
            stop.wait(0.01)
    finally:
        stop.set()
    assert len(jobs.submitted) == 1


def test_app_shutdown_stops_the_loop_and_a_late_start_admits_nothing(
    store, jobs, inbox, monkeypatch
) -> None:
    import threading

    from src.app.batch_inbox import service as service_module

    class Registry:
        def __init__(self, shutting_down: bool = False) -> None:
            self.listeners: list[Any] = []
            self.threads: list[threading.Thread] = []
            self.shutting_down = shutting_down

        def add_shutdown_listener(self, listener: Any) -> Any:
            self.listeners.append(listener)
            return lambda: self.listeners.remove(listener) if listener in self.listeners else None

        def spawn(self, *, target: Any, name: str, purpose: str) -> threading.Thread:
            if self.shutting_down:
                raise RuntimeError("Thread registry is shutting down")
            thread = threading.Thread(target=target, name=name)
            thread.start()
            self.threads.append(thread)
            return thread

    registry = Registry()
    monkeypatch.setattr(service_module, "get_thread_registry", lambda: registry)
    stop = service(store, jobs, inbox, FakePlanner()).start(interval_s=0.01)
    for listener in list(registry.listeners):
        listener()  # what ThreadRegistry.begin_shutdown does
    (thread,) = registry.threads
    thread.join(timeout=2.0)
    assert stop.is_set() and not thread.daemon and not thread.is_alive()
    assert registry.listeners == []

    late = Registry(shutting_down=True)
    monkeypatch.setattr(service_module, "get_thread_registry", lambda: late)
    assert service(store, jobs, inbox, FakePlanner()).start(interval_s=0.01).is_set()
    assert late.listeners == [] and jobs.calls == []
