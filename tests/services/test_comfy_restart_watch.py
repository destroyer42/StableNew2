"""COMFY-RESTART-WATCHDOG-LINE: one line when the managed ComfyUI ends or is started again during a job."""

from __future__ import annotations

import logging
import sys
import time
from types import SimpleNamespace

import pytest

from src.services import comfy_restart_watch
from src.services.comfy_restart_watch import ComfyRestartWatch
from src.services.watchdog_system_v2 import SystemWatchdogV2
from src.video.comfy_process_manager import (
    ComfyProcessConfig,
    ComfyProcessManager,
    clear_global_comfy_process_manager,
)


class _Process:
    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.code: int | None = None

    def poll(self) -> int | None:
        return self.code

    def wait(self, timeout: float | None = None) -> int | None:
        return self.code


class _Managed:
    """Stands in for ManagedProcess: nothing is spawned."""

    next_pid = 100

    def __init__(self, _command, **_kwargs) -> None:
        self.process: _Process | None = None
        self.contained = True

    @property
    def pid(self) -> int | None:
        return self.process.pid if self.process else None

    def start(self) -> _Process:
        _Managed.next_pid += 1
        self.process = _Process(_Managed.next_pid)
        return self.process

    def stop(self, *, grace_seconds: float = 5.0) -> None:
        if self.process is not None and self.process.code is None:
            self.process.code = 1

    def is_running(self) -> bool:
        return self.process is not None and self.process.code is None

    def stdout_tail(self) -> list[str]:
        return []

    def stderr_tail(self) -> list[str]:
        return []


@pytest.fixture
def manager(monkeypatch):
    monkeypatch.setattr(_Managed, "next_pid", 100)
    monkeypatch.setattr(ComfyProcessManager, "_start_exit_watch", lambda *_args: None)
    made = ComfyProcessManager(
        ComfyProcessConfig(command=(sys.executable, "-c", "pass")), process_factory=_Managed
    )
    yield made
    clear_global_comfy_process_manager()


@pytest.fixture
def lines(caplog):
    caplog.set_level(logging.INFO, logger=comfy_restart_watch.__name__)

    def read() -> list[str]:
        return [r.getMessage() for r in caplog.records if r.name == comfy_restart_watch.__name__]

    return read


def _end(manager: ComfyProcessManager) -> None:
    manager.process.code = 3


def test_a_restart_during_a_job_is_one_line_with_both_pids_and_the_reason(manager, lines) -> None:
    watch = ComfyRestartWatch()
    manager.start()
    watch.observe("job-1")
    manager.restart(wait_ready=False)
    for _ in range(3):
        watch.observe("job-1")
    (line,) = lines()
    assert "was started again" in line and "job=job-1" in line
    assert "old_pid=101 new_pid=102" in line and "stopped by StableNew (restart)" in line


def test_a_stop_and_a_later_start_are_one_line(manager, lines) -> None:
    watch = ComfyRestartWatch()
    manager.start()
    watch.observe("job-1")
    manager.stop(reason="health check failed")
    watch.observe("job-1")
    assert lines() == []
    manager.start()
    watch.observe("job-1")
    (line,) = lines()
    assert "health check failed" in line and "old_pid=101 new_pid=102" in line


def test_a_dead_comfy_is_one_line_and_its_restart_another(manager, lines) -> None:
    watch = ComfyRestartWatch()
    manager.start()
    watch.observe("job-1")
    _end(manager)
    for _ in range(3):
        watch.observe("job-1")
    (line,) = lines()
    assert "ended during a job" in line and "old_pid=101 new_pid=none" in line
    assert "not asked by StableNew" in line
    manager.stop(reason="clean up")  # clearing a dead process away is not why it ended
    manager.start()
    watch.observe("job-1")
    assert len(lines()) == 2
    assert "old_pid=101 new_pid=102 why=the old process ended by itself" in lines()[1]


def test_the_line_says_how_long_the_job_had_run_and_the_exit_code(manager, lines) -> None:
    now = [1000.0]
    watch = ComfyRestartWatch(lambda: manager, clock=lambda: now[0])
    manager.start()
    watch.observe("job-1")
    now[0] += 125.0
    _end(manager)
    watch.observe("job-1")
    manager.stop(reason="clean up")  # the manager lets go of the dead process
    manager.start()
    now[0] += 5.0
    watch.observe("job-1")
    ended, again = lines()
    assert "ran_s=125 exit_code=3" in ended
    assert "ran_s=130 exit_code=3" in again


def test_the_run_time_starts_over_with_the_next_job_and_no_exit_code_is_said_so(lines) -> None:
    now = [0.0]
    fake = SimpleNamespace(pid=7, is_running=lambda: True, stop_reason=lambda _pid: None)
    watch = ComfyRestartWatch(lambda: fake, clock=lambda: now[0])
    watch.observe("job-1")
    now[0] = 500.0
    watch.observe("job-2")
    now[0] = 520.0
    fake.pid = 8
    watch.observe("job-2")
    (line,) = lines()
    assert "job=job-2 ran_s=20 exit_code=unknown" in line


def test_normal_starts_and_stops_say_nothing(manager, lines) -> None:
    watch = ComfyRestartWatch()
    manager.start()
    watch.observe(None)
    manager.restart(wait_ready=False)
    watch.observe(None)
    _end(manager)
    watch.observe(None)
    manager.stop()
    watch.observe("job-1")
    manager.start()  # the job's own first start
    watch.observe("job-1")
    manager.stop(reason="released by the image backend")
    watch.observe("job-1")
    watch.observe(None)
    manager.start()  # another job's start is not a restart for this one
    watch.observe("job-2")
    assert lines() == []


def test_the_watch_only_reads(lines) -> None:
    fake = SimpleNamespace(pid=7, is_running=lambda: True, stop_reason=lambda _pid: None)
    watch = ComfyRestartWatch(lambda: fake)  # any other attribute would raise and hide the line
    watch.observe("job-1")
    fake.pid = 8
    watch.observe("job-1")
    assert len(lines()) == 1


def test_a_manager_module_nobody_loaded_is_not_loaded(monkeypatch) -> None:
    monkeypatch.delitem(sys.modules, comfy_restart_watch._MANAGER_MODULE)
    assert comfy_restart_watch._loaded_manager() is None
    assert comfy_restart_watch._MANAGER_MODULE not in sys.modules


@pytest.mark.parametrize(("closing", "seen"), [(False, 1), (True, 0)])
def test_the_watchdog_loop_looks_unless_the_app_closes(manager, lines, closing, seen) -> None:
    app = SimpleNamespace(
        _is_shutting_down=False,
        last_ui_heartbeat_ts=time.monotonic(),
        last_runner_activity_ts=time.monotonic(),
        has_running_jobs=lambda: True,
        job_service=SimpleNamespace(
            runner=SimpleNamespace(running_jobs=lambda: [SimpleNamespace(job_id="job-1")])
        ),
    )
    watchdog = SystemWatchdogV2(app, None)
    watchdog._queue_idle = SimpleNamespace(observe=lambda *_args: None)
    manager.start()
    watchdog._check()
    app._is_shutting_down = closing
    _end(manager)
    watchdog._check()
    assert len(lines()) == seen
