"""FARM-2A-2: controllers and services read the list of running jobs. One job answers as before; two never mix."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from src.controller import job_service_shutdown
from src.controller.app_controller import AppController
from src.controller.app_controller_services import shutdown_coordinator
from src.controller.app_controller_services.stopping_display import STOPPING_LABEL, StoppingDisplay
from src.controller.job_service import JobService
from src.controller.pipeline_controller_services import queue_commands
from src.controller.running_rows import (
    RunningRows,
    jobs_in_runner,
    pc_row,
    pc_stage_labels,
    running_id_facts,
    show_rows,
)
from src.gui.app_state_v2 import AppStateV2
from src.gui.view_contracts.queue_chip_state import queue_chip_of
from src.queue.job_model import Job, JobStatus
from src.queue.job_queue import JobQueue
from src.queue.serial_attempt import CONSENT_KEY
from src.queue.stub_runner import StubRunner
from src.utils.diagnostics_bundle_v2 import _select_bundle_job_summary
from tests.helpers.app_controller_factory import make_test_app_controller
from tests.helpers.njr_factory import make_pipeline_njr, make_queue_job

BOTH_ORDERS = pytest.mark.parametrize("order", [("pc", "mac"), ("mac", "pc")])


def _job(name: str) -> Job:
    """A running job named after its worker: ``mac...`` is the Mac's, any other this PC's."""
    job = make_queue_job(name)
    extra = {}
    if name.startswith("mac"):
        extra = {CONSENT_KEY: {"target": "mac_image", "job_id": name}}
    job._normalized_record = make_pipeline_njr(job_id=name, extra_metadata=extra)
    job.status = JobStatus.RUNNING
    return job


def _ids(jobs: Any) -> list[str]:
    return [job.job_id for job in jobs]


# The rows ------------------------------------------------------------------------------------------------------


def test_no_job_and_one_job_answer_as_one_shown_row_did() -> None:
    rows = RunningRows()
    assert rows.shown() is None and rows.jobs() == [] and rows.owns_progress(None)
    for name in ("pc", "mac"):
        job = _job(name)
        assert rows.owns_progress(job)
        assert rows.update(job) is job
        assert rows.owns_progress(job)
        assert rows.update(None, job) is None


def test_a_new_start_on_the_same_worker_replaces_its_row() -> None:
    rows = RunningRows()
    rows.started(_job("pc1"))
    assert rows.update(_job("pc2")).job_id == "pc2"
    assert rows.ids() == ["pc2"]


@BOTH_ORDERS
def test_the_pc_is_shown_and_only_the_ended_row_goes(order) -> None:
    jobs = {name: _job(name) for name in order}
    rows = RunningRows()
    for name in order:
        rows.started(jobs[name])
    assert rows.ids() == ["pc", "mac"] and rows.ids_elsewhere() == ["mac"]
    assert not rows.owns_progress(jobs["mac"]) and rows.owns_progress(jobs["pc"])
    assert rows.update(None, jobs["mac"]) is jobs["pc"]
    rows.started(jobs["mac"])
    assert rows.update(None, jobs["pc"]) is jobs["mac"]
    assert rows.update(None) is None


@BOTH_ORDERS
def test_the_runner_list_and_the_old_runner_with_one_job(order) -> None:
    jobs = [_job(name) for name in order]
    assert _ids(jobs_in_runner(SimpleNamespace(running_jobs=lambda: jobs))) == ["pc", "mac"]
    assert _ids(jobs_in_runner(SimpleNamespace(current_job=jobs[0]))) == [order[0]]
    assert jobs_in_runner(SimpleNamespace(current_job=None)) == []
    assert jobs_in_runner(None) == []


# AppController -------------------------------------------------------------------------------------------------


@BOTH_ORDERS
def test_the_mac_finishing_leaves_the_pc_row_and_its_progress(order) -> None:
    app = make_test_app_controller()
    jobs = {name: _job(name) for name in order}
    for name in order:
        app._on_job_started(jobs[name])
    status = SimpleNamespace(job_id="pc")
    app.app_state.set_runtime_status(status)
    assert app.app_state.running_job.job_id == "pc"

    app._on_job_finished(jobs["mac"])

    assert app.app_state.running_job.job_id == "pc"
    assert app.app_state.runtime_status is status

    app._on_job_finished(jobs["pc"])

    assert app.app_state.running_job is None and app.app_state.runtime_status is None


def test_the_pc_finishing_first_shows_the_mac_row() -> None:
    app = make_test_app_controller()
    pc, mac = _job("pc"), _job("mac")
    app._on_job_started(pc)
    app._on_job_started(mac)
    app._on_job_finished(pc)
    assert app.app_state.running_job.job_id == "mac"
    app._on_job_status_for_panels(mac, JobStatus.QUEUED)
    assert app.app_state.running_job is None


def test_a_hidden_mac_row_that_goes_back_to_the_queue_is_forgotten() -> None:
    app = make_test_app_controller()
    pc, mac = _job("pc"), _job("mac")
    app._on_job_started(pc)
    app._on_job_started(mac)
    app._on_job_status_for_panels(mac, JobStatus.QUEUED)
    app._on_job_finished(pc)
    assert app.app_state.running_job is None


def test_progress_made_here_never_lands_on_the_mac_row() -> None:
    app = make_test_app_controller()
    app._on_job_started(_job("mac"))
    assert app.app_state.running_job.job_id == "mac"
    assert pc_row(app) is None and pc_stage_labels(app) == []
    app._on_job_started(_job("pc"))
    assert pc_row(app).job_id == "pc"


# A waiting job ends --------------------------------------------------------------------------------------------


def _snapshot(state: Any) -> tuple[Any, ...]:
    return state.running_job, state.running_jobs, state.runtime_status


@pytest.mark.parametrize("waiting", ["pc-waiting", "mac-waiting"])
@pytest.mark.parametrize("running", [("pc",), ("mac",), ("pc", "mac"), ("mac", "pc")])
def test_a_waiting_jobs_end_leaves_the_rows_progress_and_status(running, waiting) -> None:
    app = make_test_app_controller()
    for name in running:
        app._on_job_started(_job(name))
    status = SimpleNamespace(job_id=running[0])
    app.app_state.set_runtime_status(status)
    app._last_runtime_status = status
    before = _snapshot(app.app_state)
    assert len(before[1]) == len(running)

    app._on_job_failed(_job(waiting))

    assert _snapshot(app.app_state) == before
    assert app._last_runtime_status is status

    for name in running:
        app._on_job_finished(_job(name))
    assert _snapshot(app.app_state) == (None, (), None)


@pytest.mark.parametrize("waiting", ["pc-waiting", "mac-waiting"])
@BOTH_ORDERS
def test_the_pipeline_controllers_rows_ignore_a_waiting_jobs_end(order, waiting) -> None:
    state, rows = AppStateV2(), RunningRows()
    for name in order:
        show_rows(state, rows, _job(name), None)
    state.set_runtime_status(SimpleNamespace(job_id="pc"))
    before = _snapshot(state)

    show_rows(state, rows, None, _job(waiting))
    assert _snapshot(state) == before and rows.ids() == ["pc", "mac"]

    show_rows(state, rows, None, None)  # an end that names no job clears every row
    assert _snapshot(state) == (None, (), None)


def test_cancelling_a_waiting_job_in_the_queue_leaves_the_running_one_shown() -> None:
    """The whole way: the queue cancels, the service reports a failed job, the controller shows it."""
    app = make_test_app_controller()
    queue = JobQueue()
    service = JobService(queue, runner=StubRunner(queue))
    service.register_callback(JobService.EVENT_JOB_STARTED, app._on_job_started)
    service.register_callback(JobService.EVENT_JOB_FAILED, app._on_job_failed)
    ended: list[str] = []
    service.register_completion_handler(lambda job, _result: ended.append(job.job_id))
    for name in ("running", "waiting"):
        queue.submit(make_queue_job(name))
    queue.mark_running("running")
    status = SimpleNamespace(job_id="running")
    app.app_state.set_runtime_status(status)

    service.cancel_job("waiting")

    assert queue.get_job("waiting").status is JobStatus.CANCELLED and ended == ["waiting"]
    assert _ids(app.app_state.running_jobs) == ["running"]
    assert app.app_state.runtime_status is status

    service.cancel_job("running")
    assert ended == ["waiting", "running"]
    assert _snapshot(app.app_state) == (None, (), None)


def test_one_running_job_shows_its_start_so_the_queue_chip_counts() -> None:
    app = make_test_app_controller()
    job = _job("pc")
    job.started_at = datetime(2026, 1, 1)
    app._on_job_started(job)
    assert app.app_state.running_job.started_at == job.started_at
    chip, still = (queue_chip_of(app.app_state, None, clock=clock) for clock in (True, False))
    assert chip != still


# Stopping rows -------------------------------------------------------------------------------------------------


class _Display:
    def __init__(self, jobs: list[Job]) -> None:
        self.jobs = jobs
        self.rows = RunningRows()
        self.rows.replace(jobs)
        self.checks: list[Any] = []
        self.display = StoppingDisplay(
            running_jobs=lambda: jobs_in_runner(SimpleNamespace(running_jobs=lambda: self.jobs)),
            publish_running_job=self.rows.update,
            publish_running_jobs=self.rows.replace,
            schedule_later=lambda _ms, fn: self.checks.append(fn) or True,
        )


@BOTH_ORDERS
def test_an_unnamed_stop_marks_the_pc_row_and_only_that_one_is_released(order) -> None:
    jobs = {name: _job(name) for name in order}
    host = _Display([jobs[name] for name in order])
    host.display.begin()
    assert host.display.holds(jobs["pc"]) and not host.display.holds(jobs["mac"])
    assert host.display.keeps_row(jobs["pc"]) and not host.display.keeps_row(jobs["mac"])

    host.checks.pop()()
    assert host.display.holds(jobs["pc"]) and host.rows.ids() == ["pc", "mac"]

    host.jobs = [jobs["mac"]]
    host.checks.pop()()
    assert not host.display.holds(jobs["pc"]) and host.rows.ids() == ["mac"]


def test_a_named_stop_marks_that_row_and_a_job_that_is_gone_marks_none() -> None:
    pc, mac = _job("pc"), _job("mac")
    host = _Display([pc, mac])
    host.display.begin("gone")
    assert not host.display.holds(pc) and not host.checks
    host.display.begin("mac")
    assert host.display.holds(mac) and not host.display.holds(pc)


def test_the_panel_can_cancel_one_job_by_id() -> None:
    app = make_test_app_controller()
    app.pipeline_controller = MagicMock()
    app.on_cancel_current_job()
    app.pipeline_controller.on_cancel_job_v2.assert_called_once_with()
    app.on_cancel_current_job("mac")
    app.pipeline_controller.on_cancel_job_v2.assert_called_with("mac")

    service = MagicMock()
    host = SimpleNamespace(_job_service=service)
    queue_commands.cancel_running_job(host, return_to_queue=False)
    service.cancel_current.assert_called_once_with()
    queue_commands.cancel_running_job(host, return_to_queue=False, job_id="mac")
    service.cancel_current.assert_called_with(job_id="mac")


def test_the_stopping_label_is_only_on_the_cancelled_job() -> None:
    app = make_test_app_controller()
    pc, mac = _job("pc"), _job("mac")
    app._stopping_display._job_ids = {"mac"}
    assert app._build_running_job_summary(mac).status == STOPPING_LABEL
    assert app._build_running_job_summary(pc).status == "RUNNING"


# Stop and close ------------------------------------------------------------------------------------------------


class _Service:
    """What ``cancel_current_job`` needs, with a record of what it did."""

    def __init__(self, names: tuple[str, ...], *, closing: bool, sent: set[str]) -> None:
        self.did: list[tuple[str, str | None]] = []
        self._jobs = [_job(name) for name in names]
        self.closing, self.sent = closing, sent
        self.runner = SimpleNamespace(cancel_current=self._signal, current_job=None)
        self.job_queue = SimpleNamespace(repository=self, requeue_for_app_close=self._requeue)

    def running_jobs(self) -> list[Job]:
        return sorted(self._jobs, key=lambda job: job.job_id.startswith("mac"))

    def _signal(self, *, return_to_queue: bool = False, job_id: str | None = None) -> None:
        self.did.append(("signal", job_id))

    def _requeue(self, job_id: str) -> object:
        self.did.append(("requeue", job_id))
        return object()

    def cleanup_external_processes(self, job_id: str, *, reason: str) -> None:
        self.did.append(("cleanup", job_id))

    def cancel_job(self, job_id: str, *, reason: str) -> None:
        self.did.append(("cancel", job_id))


@pytest.fixture
def stop(monkeypatch):
    monkeypatch.setattr(job_service_shutdown, "is_shutting_down", lambda service: service.closing)
    monkeypatch.setattr(
        job_service_shutdown, "owns_serial_attempt", lambda service, job_id: job_id in service.sent
    )

    def run(*names: str, closing: bool, sent: set[str] = frozenset(), **options: Any):  # type: ignore[assignment]
        service = _Service(names, closing=closing, sent=set(sent))
        job = job_service_shutdown.cancel_current_job(
            service, **{"return_to_queue": False, **options}
        )
        return getattr(job, "job_id", None), service.did

    return run


def test_stop_and_close_with_no_job_and_one_job_are_as_before(stop) -> None:
    assert stop(closing=False) == (None, [])
    assert stop(closing=True) == (None, [("signal", None)])
    assert stop("pc", closing=False) == ("pc", [("cancel", "pc"), ("signal", "pc")])
    assert stop("pc", closing=False, return_to_queue=True) == ("pc", [("signal", "pc")])
    closed = [("signal", None), ("requeue", "pc"), ("cleanup", "pc")]
    assert stop("pc", closing=True) == ("pc", closed)
    for closing in (False, True):
        assert stop("mac", closing=closing, sent={"mac"}) == ("mac", [])


@BOTH_ORDERS
def test_close_puts_the_pc_job_back_beside_a_sent_mac_job(stop, order) -> None:
    done = [("signal", "pc"), ("requeue", "pc"), ("cleanup", "pc")]
    assert stop(*order, closing=True, sent={"mac"}) == ("pc", done)


@BOTH_ORDERS
def test_close_puts_both_back_when_the_mac_job_was_not_sent(stop, order) -> None:
    _job_id, did = stop(*order, closing=True)
    assert did[:2] == [("signal", "pc"), ("signal", "mac")]
    assert [name for what, name in did if what == "requeue"] == ["pc", "mac"]


@BOTH_ORDERS
def test_stop_touches_only_the_pc_job_or_the_named_one(stop, order) -> None:
    assert stop(*order, closing=False) == ("pc", [("cancel", "pc"), ("signal", "pc")])
    named = stop(*order, closing=False, job_id="mac")
    assert named == ("mac", [("cancel", "mac"), ("signal", "mac")])
    assert stop(*order, closing=False, job_id="gone") == (None, [])


@BOTH_ORDERS
def test_a_forced_exit_finds_the_hung_job_behind_the_other_one(monkeypatch, order) -> None:
    left: list[Any] = []

    def close_within(_store: Any, *, lock_timeout: float, interrupted: Any) -> bool:
        left.append(interrupted)
        return True

    def spawn(step: Any, *, phase: str) -> Any:
        step()
        return SimpleNamespace(join=lambda _timeout: None)

    monkeypatch.setattr(shutdown_coordinator, "close_within", close_within)
    monkeypatch.setattr(shutdown_coordinator, "queue_workers", lambda _service: (object(),))
    jobs = [_job(name) for name in order]
    requeued = SimpleNamespace(job_id="mac")
    host = SimpleNamespace(
        _thread_registry=SimpleNamespace(spawn_shutdown_step=spawn),
        job_service=SimpleNamespace(
            history_store=object(),
            job_queue=SimpleNamespace(requeued_on_close=requeued),
            runner=SimpleNamespace(running_jobs=lambda: jobs),
        ),
    )
    assert shutdown_coordinator.close_repository_for_forced_exit(host)
    assert left == [requeued]


# Diagnostics ---------------------------------------------------------------------------------------------------


def test_diagnostics_keep_the_one_id_and_add_the_list() -> None:
    queue = JobQueue()
    service = JobService(queue, runner=StubRunner(queue))
    facts = service.get_diagnostics_snapshot()["queue"]
    assert facts["current_job_id"] is None and facts["running_job_ids"] == []
    pc, mac = _job("pc"), _job("mac")
    two = SimpleNamespace(
        runner=SimpleNamespace(running_jobs=lambda: [mac, pc]), running_jobs=lambda: [pc, mac]
    )
    assert running_id_facts(two) == {"current_job_id": "pc", "running_job_ids": ["pc", "mac"]}


def test_the_bundle_picks_the_same_job_as_before_and_the_pc_of_two() -> None:
    rows = [{"job_id": "q", "status": "queued"}, {"job_id": "mac", "status": "running"}]
    pick = _select_bundle_job_summary
    assert pick({"jobs": []}) == {} and pick(None) == {}
    assert pick({"jobs": rows[:1]})["job_id"] == "q"
    assert pick({"jobs": rows})["job_id"] == "mac"
    assert pick({"jobs": rows, "queue": {"current_job_id": "q"}})["job_id"] == "q"
    rows.append({"job_id": "pc", "status": "running"})
    listed = {"current_job_id": None, "running_job_ids": ["pc", "mac"]}
    assert pick({"jobs": rows, "queue": listed})["job_id"] == "pc"


def test_stop_button_asks_the_runner_list(monkeypatch) -> None:
    app = make_test_app_controller()
    asked: list[str] = []
    monkeypatch.setattr(app, "on_cancel_current_job", lambda: asked.append("cancel"))
    app.on_stop_clicked()
    assert asked == []
    runner = SimpleNamespace(running_jobs=lambda: [_job("mac")])
    monkeypatch.setattr(app.job_service, "_runner", runner)
    AppController.on_stop_clicked(app)
    assert asked == ["cancel"]


# The application's state (FARM-2A-3) ---------------------------------------------------------------------------


@BOTH_ORDERS
def test_the_app_state_lists_every_running_job_with_its_own_start(order) -> None:
    app = make_test_app_controller()
    assert app.app_state.running_jobs == ()
    jobs = {name: _job(name) for name in order}
    for hour, name in enumerate(order, start=1):
        jobs[name].started_at = datetime(2026, 1, 1, hour)
        app._on_job_started(jobs[name])

    assert _ids(app.app_state.running_jobs) == ["pc", "mac"]
    assert app.app_state.running_job is app.app_state.running_jobs[0]
    assert [row.started_at for row in app.app_state.running_jobs] == [
        jobs["pc"].started_at,
        jobs["mac"].started_at,
    ]

    app._on_job_finished(jobs["pc"])
    assert _ids(app.app_state.running_jobs) == ["mac"]
    assert app.app_state.running_job.started_at == jobs["mac"].started_at
    app._on_job_finished(jobs["mac"])
    assert app.app_state.running_jobs == () and app.app_state.running_job is None


def test_the_pipeline_controllers_rows_fill_the_same_list() -> None:
    state, rows = AppStateV2(), RunningRows()
    pc, mac = _job("pc"), _job("mac")
    show_rows(state, rows, mac, None)
    assert _ids(state.running_jobs) == ["mac"]
    show_rows(state, rows, pc, None)
    assert _ids(state.running_jobs) == ["pc", "mac"] and state.running_job.job_id == "pc"
    show_rows(state, rows, None, mac)
    assert _ids(state.running_jobs) == ["pc"]
    show_rows(state, rows, None, pc)
    assert state.running_jobs == () and state.running_job is None


def test_cancel_and_return_names_the_job_only_when_asked_to() -> None:
    pipeline = MagicMock()
    app = make_test_app_controller(pipeline_controller=pipeline, _stopping_display=None)
    app.on_cancel_job_and_return_v2()
    pipeline.on_cancel_job_and_return_v2.assert_called_once_with()
    app.on_cancel_job_and_return_v2("mac")
    pipeline.on_cancel_job_and_return_v2.assert_called_with("mac")
