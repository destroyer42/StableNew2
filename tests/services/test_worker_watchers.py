"""FARM-2A-5: the watchers and busy checks know which computer a job runs on.

Each reader is asked with no job, a PC job, a Mac job and both. With no job or one PC job it answers as before.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app import runtime_stack
from src.app.phone_control import clip_estimate
from src.controller.job_service import JobService
from src.pipeline.job_facts import job_facts
from src.queue.job_history_store import JobHistoryEntry
from src.queue.job_model import Job, JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import CONSENT_KEY, worker_of, worker_of_snapshot
from src.queue.single_node_runner import SingleNodeJobRunner
from src.queue.stub_runner import StubRunner
from src.services.duration_stats_service import DurationStatsService
from src.services.queue_idle_report import QueueIdleReporter
from src.services.watchdog_system_v2 import SystemWatchdogV2
from src.utils.snapshot_builder_v2 import build_job_snapshot
from tests.helpers.njr_factory import make_pipeline_njr, make_queue_job
from tests.helpers.two_workers import mac_job, run_on_mac

NONE: tuple[str, ...] = ()
PC, MAC, BOTH = ("pc",), ("mac",), ("mac", "pc")


def _njr(job_id: str, mac: bool) -> Any:
    consent = {CONSENT_KEY: {"target": "mac_image", "job_id": job_id}}
    return make_pipeline_njr(job_id=job_id, extra_metadata=consent if mac else None)


def _job(job_id: str, mac: bool = False) -> Job:
    job = make_queue_job(job_id)
    job._normalized_record = _njr(job_id, mac)
    return job


@pytest.fixture
def queue(tmp_path: Path):
    repository = JobRepository(tmp_path / "queue.db")
    yield JobQueue(repository=repository)
    repository.close()


def _run(queue: JobQueue, names: tuple[str, ...]) -> list[Job]:
    """One running row per name, at most one for each computer."""
    jobs = []
    for name in names:
        if name.startswith("mac"):
            jobs.append(run_on_mac(queue, mac_job(name)))
            continue
        queue.submit(make_queue_job(name))
        job = queue.mark_running(name)
        assert job is not None
        jobs.append(job)
    return jobs


# --- watchdog ---------------------------------------------------------------------------------------------------


def _watched(running: list[Job], *, in_runner: bool = True, idle_s: float = 0.0) -> Any:
    runner = SimpleNamespace(running_jobs=lambda: running if in_runner else [])
    return SimpleNamespace(
        last_runner_activity_ts=time.monotonic() - idle_s,
        has_running_jobs=lambda: bool(running),
        job_service=SimpleNamespace(runner=runner, running_jobs=lambda: running),
        _last_runtime_status=None,
    )


STALLED_S = SystemWatchdogV2.RUNNER_STALL_S + 5.0


@pytest.mark.parametrize("in_runner", [True, False])
@pytest.mark.parametrize(
    ("names", "stalled"), [(NONE, False), (PC, True), (MAC, False), (BOTH, True)]
)
def test_the_watchdog_judges_only_the_pc_job(
    names: tuple[str, ...], stalled: bool, in_runner: bool
) -> None:
    running = [_job(name, name == "mac") for name in names]
    now = time.monotonic()
    for idle_s, expected in ((0.0, False), (STALLED_S, stalled)):
        watchdog = SystemWatchdogV2(_watched(running, in_runner=in_runner, idle_s=idle_s), None)
        # The first look starts the job's own clock, whatever ran before it.
        assert watchdog._queue_running_but_stalled(now - idle_s) is False
        assert watchdog._queue_running_but_stalled(now) is expected
    owner = "pc" if "pc" in names and in_runner else None
    assert watchdog._execution_owner()[0] == owner


def test_mac_progress_does_not_count_for_the_pc_job() -> None:
    app = _watched([_job("mac", True), _job("pc")], idle_s=STALLED_S)
    app._last_runtime_status = SimpleNamespace(job_id="mac", current_stage="txt2img", progress=0.5)
    watchdog = SystemWatchdogV2(app, None)
    now = time.monotonic()
    assert not watchdog._queue_running_but_stalled(now - STALLED_S)
    app._last_runtime_status.progress = 0.9  # the Mac job moves on; the PC's does not
    assert watchdog._queue_running_but_stalled(now)


@pytest.mark.parametrize(("mac", "ticks"), [(False, True), (True, False)])
def test_only_pc_work_ticks_the_activity_clock(queue: JobQueue, mac: bool, ticks: bool) -> None:
    seen: list[str] = []
    runner = SingleNodeJobRunner(queue, lambda _job: {"success": True})
    service = JobService(queue, runner=runner)
    service.set_activity_hooks(on_runner_activity=lambda: seen.append("tick"))
    job = _job("job", mac)
    runner._note_activity(job)
    assert bool(seen) is ticks
    seen.clear()
    service._handle_job_status_change(job, JobStatus.QUEUED)
    assert bool(seen) is ticks


# --- idle report ------------------------------------------------------------------------------------------------


def _idle_lines(queue: JobQueue, caplog: Any) -> list[str]:
    service = SimpleNamespace(
        job_queue=queue,
        auto_run_enabled=True,
        runner=SimpleNamespace(is_running=lambda: True),
    )
    reporter = QueueIdleReporter()
    caplog.clear()
    with caplog.at_level(logging.INFO):
        reporter.observe(0.0, service)
        reporter.observe(61.0, service)
    return [r.getMessage() for r in caplog.records if "QUEUE_IDLE" in r.getMessage()]


@pytest.mark.parametrize(
    ("names", "idle"),
    [
        (NONE, "has not started a job"),
        (PC, None),
        (MAC, "a job is running on the Mac"),
        (BOTH, None),
    ],
)
def test_the_idle_report_looks_at_the_pc(
    queue: JobQueue, caplog: Any, names: tuple[str, ...], idle: str | None
) -> None:
    _run(queue, names)
    queue.submit(_job("waiting"))
    lines = _idle_lines(queue, caplog)
    if idle is None:
        assert lines == []
    else:
        assert len(lines) == 1 and idle in lines[0]
        assert ("on this PC" in lines[0]) is (names == MAC)


def test_waiting_mac_jobs_do_not_make_the_pc_idle_while_the_mac_works(
    queue: JobQueue, caplog: Any
) -> None:
    _run(queue, MAC)
    queue.submit(make_queue_job("mac-next"))
    for job in queue.list_jobs(JobStatus.QUEUED):
        job._normalized_record = _njr(job.job_id, True)
    assert _idle_lines(queue, caplog) == []


# --- busy checks ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("names", [NONE, PC, MAC, BOTH])
def test_the_runner_check_counts_every_computer(names: tuple[str, ...]) -> None:
    runner = SimpleNamespace(running_jobs=lambda: [_job(name, name == "mac") for name in names])
    app = SimpleNamespace(job_service=SimpleNamespace(runner=runner))
    assert runtime_stack._runner_busy(app) is bool(names)
    assert not runtime_stack._runner_busy(SimpleNamespace(job_service=None))
    assert not runtime_stack._runner_busy(SimpleNamespace(job_service=SimpleNamespace(runner=None)))


def _captured(monkeypatch: Any, target: str, build: Any) -> dict[str, Any]:
    """What a builder hands to the class it composes, without starting that class."""
    seen: dict[str, Any] = {}

    def take(*_args: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        return SimpleNamespace()

    monkeypatch.setattr(target, take)
    build()
    return seen


@pytest.mark.parametrize("where", ["queue", "runner"])
@pytest.mark.parametrize("names", [NONE, PC, MAC, BOTH])
def test_updates_wait_for_both_computers(
    queue: JobQueue, tmp_path: Path, monkeypatch: Any, names: tuple[str, ...], where: str
) -> None:
    runner = StubRunner(queue)
    if where == "queue":
        _run(queue, names)
    else:
        jobs = [_job(name, name == "mac") for name in names]
        monkeypatch.setattr(runner, "running_jobs", lambda: jobs)
    app = SimpleNamespace(job_service=JobService(queue, runner=runner))

    update = _captured(
        monkeypatch,
        "src.app.live_update_service.LiveUpdateService",
        lambda: runtime_stack.build_live_update_service(app, state_dir=tmp_path),
    )
    assert update["busy"]() is bool(names)

    service = SimpleNamespace(
        store=SimpleNamespace(directory=tmp_path), repo_root=tmp_path, git_lock=None
    )
    remote = _captured(
        monkeypatch,
        "src.app.live_update_remote.RemoteUpdate",
        lambda: runtime_stack.build_remote_update(app, service),
    )
    assert remote["queue_state"]() == ("running" if names else "idle", 0)


# --- time estimates ---------------------------------------------------------------------------------------------


def _entry(job_id: str, seconds: int, mac: bool = False) -> JobHistoryEntry:
    job = _job(job_id, mac)
    return JobHistoryEntry(
        job_id=job_id,
        created_at=datetime(2026, 12, 24),
        status=JobStatus.COMPLETED,
        duration_ms=seconds * 1000,
        snapshot=build_job_snapshot(job, job._normalized_record),
    )


def _stats(entries: list[JobHistoryEntry]) -> DurationStatsService:
    service = DurationStatsService(SimpleNamespace(list_jobs=lambda limit: entries[:limit]))  # type: ignore[arg-type]
    service.refresh()
    return service


PC_RUNS = [_entry(f"pc{n}", 10) for n in range(3)]
MAC_RUNS = [_entry(f"mac{n}", 500, mac=True) for n in range(5)]


@pytest.mark.parametrize(
    ("entries", "pc", "mac"),
    [
        ([], None, None),
        (PC_RUNS, 10.0, None),
        (MAC_RUNS, None, 500.0),
        (MAC_RUNS + PC_RUNS, 10.0, 500.0),
    ],
)
def test_each_computer_has_its_own_times(
    entries: list[JobHistoryEntry], pc: float | None, mac: float | None
) -> None:
    stats = _stats(entries)
    for on_mac, expected in ((False, pc), (True, mac)):
        record = _njr("next", on_mac)
        found = stats.estimate_for_facts(job_facts(record))
        assert (None if found is None else found[0]) == expected
        chain = stats._extract_stage_chain(_entry("x", 1))
        assert chain
        assert stats.get_estimate_for_chain(chain, worker_of(record)) == expected
        if not on_mac:
            assert stats.get_estimate_for_chain(chain) == expected


def test_a_stored_job_keeps_its_worker_and_an_old_one_is_the_pcs() -> None:
    assert worker_of_snapshot(MAC_RUNS[0].snapshot) == "mac"
    assert worker_of_snapshot(PC_RUNS[0].snapshot) == "local"
    for old in (None, {}, {"normalized_job": {"stage_chain": ["txt2img"]}}, {"normalized_job": 3}):
        assert worker_of_snapshot(old, "old") == "local"
    copied = {"normalized_job": {**MAC_RUNS[0].snapshot["normalized_job"], "job_id": "copy"}}
    assert worker_of_snapshot(copied) == "unreadable"


def test_old_duration_records_without_a_worker_still_count_for_the_pc() -> None:
    old = [
        JobHistoryEntry(
            job_id=f"old{n}",
            created_at=datetime(2026, 1, 1),
            status=JobStatus.COMPLETED,
            duration_ms=20_000,
            snapshot={"normalized_job": {"stage_chain": ["txt2img"]}},
        )
        for n in range(3)
    ]
    stats = _stats(old)
    assert stats.get_estimate_for_chain(["txt2img"]) == 20.0
    assert stats.get_estimate_for_chain(["txt2img"], "mac") is None


def test_mac_clips_stay_out_of_the_pc_clip_times(monkeypatch: Any) -> None:
    def record(snapshot: dict[str, Any]) -> Any:
        job_id = snapshot["id"]
        block = {"workflow_id": "engine", "workflow_version": "1", "frame_count": 81}
        consent = {CONSENT_KEY: {"target": "mac_pilot", "job_id": job_id}}
        return SimpleNamespace(
            job_id=job_id,
            workload_kind=SimpleNamespace(value="video"),
            stage_chain_labels=("video_workflow",),
            config={"video_workflow": {**block, "width": 832, "height": 480}},
            extra_metadata=consent if job_id.startswith("mac") else {},
        )

    monkeypatch.setattr("src.services.duration_stats_service.normalized_job_from_snapshot", record)
    entries = [
        JobHistoryEntry(
            job_id=job_id,
            created_at=datetime(2026, 12, 24),
            status=JobStatus.COMPLETED,
            duration_ms=seconds * 1000,
            snapshot={"id": job_id},
        )
        for job_id, seconds in (("pc", 100), ("mac", 900))
    ]
    stats = _stats(entries)
    assert stats.clip_samples("engine", "1") == ([(81, 100.0)], False)
    assert stats.clip_samples("engine", "1", worker="mac") == ([(81, 900.0)], False)


def test_the_phone_batch_estimate_leaves_mac_clips_out(monkeypatch: Any) -> None:
    monkeypatch.setattr(clip_estimate, "clip_facts", lambda _snapshot: ("engine", 81))

    def median(entries: list[JobHistoryEntry]) -> float | None:
        repository = SimpleNamespace(list_recent_jobs=lambda **_kwargs: entries)
        return clip_estimate.median_seconds(repository, "engine", 81)

    assert median(MAC_RUNS + PC_RUNS) == 10.0
    assert median(MAC_RUNS) is None
