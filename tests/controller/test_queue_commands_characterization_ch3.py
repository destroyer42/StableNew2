"""CODE-HEALTH slice 3: what the operator's queue commands do, pinned before they get one owner.

Each command runs on a fully built ``AppController`` against the real ``JobQueue``, ``JobRepository`` and
``JobExecutionController``. A test records the queue order and statuses, the saved queue flags, how many times the
flags were written, how many queue-view refreshes were published, the operator log and the return value.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from unittest.mock import Mock

import pytest

from src.queue.job_model import JobStatus
from tests.helpers.app_controller_factory import make_test_app_controller
from tests.helpers.njr_factory import make_queue_job


class _Rig:
    """One controller with three queued jobs and spies on the flag writes, the view refresh and the log."""

    def __init__(self) -> None:
        self.controller = make_test_app_controller()
        self.service = self.controller.job_service
        self.queue = self.service.job_queue
        self.job_controller = self.controller.pipeline_controller._job_controller
        self.flag_writes = 0
        self.refreshes = 0
        self.log: list[str] = []
        for job_id in ("j1", "j2", "j3"):
            self.queue.submit(make_queue_job(job_id))

        original_persist = self.job_controller._persist_queue_state

        def _count_persist() -> None:
            self.flag_writes += 1
            original_persist()

        self.job_controller._persist_queue_state = _count_persist
        coordinator = self.controller._runtime_projection_coordinator
        original_refresh = coordinator.publish_queue_refresh

        def _count_refresh(*args: Any, **kwargs: Any) -> Any:
            self.refreshes += 1
            return original_refresh(*args, **kwargs)

        coordinator.publish_queue_refresh = _count_refresh
        coordinator.append_operator_log = self.log.append

    def order(self) -> list[tuple[str, str]]:
        return [(job.job_id, job.status.value) for job in self.queue.list_active_jobs_ordered()]

    def saved_flags(self) -> dict[str, Any]:
        repository = self.job_controller._history_store
        return {
            "auto_run_enabled": repository.get_setting("auto_run_enabled", None),
            "queue_paused": repository.get_setting("queue_paused", None),
        }

    def reset_counts(self) -> None:
        self.flag_writes = 0
        self.refreshes = 0
        self.log.clear()


@pytest.fixture
def rig() -> _Rig:
    built = _Rig()
    built.reset_counts()
    return built


_QUEUED = JobStatus.QUEUED.value

_EDITS: list[tuple[str, Callable[[Any], Any], Any, list[str], int, int]] = [
    # name, command, returned, order after, flag writes, view refreshes (the explicit one, plus those the
    # queue's own status callbacks publish when a removal cancels a job)
    ("move_queue_job_up", lambda c: c.move_queue_job_up("j2"), True, ["j2", "j1", "j3"], 1, 1),
    (
        "move_queue_job_up at top",
        lambda c: c.move_queue_job_up("j1"),
        False,
        ["j1", "j2", "j3"],
        0,
        0,
    ),
    ("on_queue_move_up_v2", lambda c: c.on_queue_move_up_v2("j3"), True, ["j1", "j3", "j2"], 1, 1),
    ("move_queue_job_down", lambda c: c.move_queue_job_down("j1"), True, ["j2", "j1", "j3"], 1, 1),
    (
        "move_queue_job_down at bottom",
        lambda c: c.move_queue_job_down("j3"),
        False,
        ["j1", "j2", "j3"],
        0,
        0,
    ),
    (
        "on_queue_move_down_v2",
        lambda c: c.on_queue_move_down_v2("j2"),
        True,
        ["j1", "j3", "j2"],
        1,
        1,
    ),
    (
        "move_queue_job_to_front",
        lambda c: c.move_queue_job_to_front("j3"),
        True,
        ["j3", "j1", "j2"],
        1,
        1,
    ),
    (
        "move_queue_job_to_front at front",
        lambda c: c.move_queue_job_to_front("j1"),
        False,
        ["j1", "j2", "j3"],
        0,
        0,
    ),
    (
        "move_queue_job_to_back",
        lambda c: c.move_queue_job_to_back("j1"),
        True,
        ["j2", "j3", "j1"],
        1,
        1,
    ),
    (
        "move_queue_job_to_back unknown",
        lambda c: c.move_queue_job_to_back("nope"),
        False,
        ["j1", "j2", "j3"],
        0,
        0,
    ),
    ("on_queue_remove_job_v2", lambda c: c.on_queue_remove_job_v2("j2"), True, ["j1", "j3"], 1, 4),
    (
        "on_queue_remove_job_v2 unknown",
        lambda c: c.on_queue_remove_job_v2("nope"),
        False,
        ["j1", "j2", "j3"],
        0,
        0,
    ),
    ("on_queue_clear_v2", lambda c: c.on_queue_clear_v2(), 3, [], 1, 8),
]


@pytest.mark.parametrize(
    ("command", "returned", "order_after", "flag_writes", "refreshes"),
    [
        pytest.param(cmd, ret, order, writes, refresh, id=name)
        for name, cmd, ret, order, writes, refresh in _EDITS
    ],
)
def test_queue_edit_commands(
    rig: _Rig,
    command: Callable[[Any], Any],
    returned: Any,
    order_after: list[str],
    flag_writes: int,
    refreshes: int,
) -> None:
    result = command(rig.controller)

    assert result == returned
    assert type(result) is type(returned)
    assert rig.order() == [(job_id, _QUEUED) for job_id in order_after]
    assert rig.flag_writes == flag_writes
    assert rig.refreshes == refreshes
    assert rig.log == []


def test_clearing_an_empty_queue_still_saves_the_flags_but_publishes_nothing(rig: _Rig) -> None:
    rig.controller.on_queue_clear_v2()
    rig.reset_counts()

    assert rig.controller.on_queue_clear_v2() == 0
    assert (rig.flag_writes, rig.refreshes) == (1, 0)


@pytest.mark.parametrize("enabled", [True, False])
def test_auto_run_toggle(rig: _Rig, enabled: bool) -> None:
    rig.controller.on_set_auto_run_v2(enabled)

    assert rig.controller.app_state.auto_run_queue is enabled
    assert rig.service.auto_run_enabled is enabled
    assert rig.job_controller.auto_run_enabled is enabled
    assert rig.saved_flags()["auto_run_enabled"] is enabled
    # JobExecutionController.set_auto_run_enabled writes once, then the command saves again.
    assert rig.flag_writes == 2
    assert rig.refreshes == 0


def test_cancel_and_return_saves_the_flags(rig: _Rig) -> None:
    service = Mock()
    rig.controller.job_service = service
    rig.controller.pipeline_controller._job_service = service

    rig.controller.on_cancel_job_and_return_v2()

    service.cancel_current.assert_called_once_with(return_to_queue=True)
    assert rig.flag_writes == 1


@pytest.mark.parametrize(
    ("method", "service_call", "log_line"),
    [
        (
            "on_cancel_current_job",
            "cancel_current",
            "[controller] Cancel requested for the current job",
        ),
        ("on_pause_current_job", "pause", "[controller] Paused current job"),
        ("on_resume_current_job", "resume", "[controller] Resumed current job"),
    ],
)
def test_running_job_panel_commands(
    rig: _Rig, method: str, service_call: str, log_line: str
) -> None:
    service = Mock()
    rig.controller.job_service = service
    rig.controller.pipeline_controller._job_service = service

    getattr(rig.controller, method)()

    getattr(service, service_call).assert_called_once_with()
    assert rig.log == [log_line]
    assert rig.refreshes == 0


def test_the_running_job_panel_cancel_shows_stopping(rig: _Rig) -> None:
    started: list[bool] = []
    rig.controller._begin_stopping_row = lambda job_id=None: started.append(True)
    service = Mock()
    rig.controller.job_service = service
    rig.controller.pipeline_controller._job_service = service

    rig.controller.on_cancel_current_job()
    rig.controller.on_cancel_job_and_return_v2()

    assert started == [True, True]


def test_pause_and_resume_queue_through_the_queue_panel(rig: _Rig) -> None:
    rig.controller.on_pause_queue_v2()
    assert rig.queue.is_paused() is True
    assert rig.controller.app_state.is_queue_paused is True
    assert rig.saved_flags()["queue_paused"] is True

    rig.controller.on_resume_queue_v2()
    assert rig.queue.is_paused() is False
    assert rig.controller.app_state.is_queue_paused is False
    assert rig.saved_flags()["queue_paused"] is False


def test_send_job_reports_whether_anything_was_dispatched(rig: _Rig) -> None:
    service = Mock()
    service.run_next_now.return_value = None
    rig.controller.job_service = service
    rig.controller.pipeline_controller._job_service = service

    assert rig.controller.on_queue_send_job_v2() is False
    service.run_next_now.assert_called_once_with()


def test_a_failing_queue_edit_returns_false_and_saves_nothing(
    rig: _Rig, caplog: pytest.LogCaptureFixture
) -> None:
    def _boom(_job_id: str) -> bool:
        raise RuntimeError("queue broke")

    rig.queue.move_up = _boom

    assert rig.controller.move_queue_job_up("j2") is False
    assert (rig.flag_writes, rig.refreshes) == (0, 0)
    # Slice 3: the owner logs the failure with its traceback in the application log; before, the AppController
    # wrote "[controller] on_queue_move_up_v2 error: RuntimeError('queue broke')" to the operator log instead.
    assert rig.log == []
    assert "Queue move_up of job j2 failed" in caplog.text
