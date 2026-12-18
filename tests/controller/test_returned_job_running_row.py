"""VIDEO-BACKEND-HOLD-RECHECK: a job the queue took back is no longer the PC's running row.

The 2026-12-18 incident: 52bc0faf went back to QUEUED (its ComfyUI did not start) while the Queue panel kept showing it
as running. The running row is set by the job-started event and cleared by finish and fail; a return to the queue sent
neither, so ``AppController._on_job_status_for_panels`` now clears it for that job's own row.
"""

from __future__ import annotations

from types import MethodType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.controller.app_controller import AppController
from src.queue.job_model import JobStatus


def controller(*, running: str | None, stopping: bool = False) -> SimpleNamespace:
    host = SimpleNamespace(
        app_state=SimpleNamespace(running_job=SimpleNamespace(job_id=running) if running else None),
        _runtime_projection_coordinator=MagicMock(),
        _clear_runtime_status_cache=MagicMock(),
        _stopping_display=SimpleNamespace(keeps_row=lambda job: stopping),
    )
    for name in (
        "_clear_running_row",
        "_on_job_finished",
        "_on_job_failed",
        "_on_job_status_for_panels",
    ):
        setattr(host, name, MethodType(getattr(AppController, name), host))
    host._handle_structured_job_failure = MagicMock()
    return host


def cleared(host: SimpleNamespace) -> bool:
    calls = host._runtime_projection_coordinator.publish_running_job.call_args_list
    return any(call.args == (None,) for call in calls)


@pytest.mark.parametrize("status", [JobStatus.QUEUED, "queued"])
def test_a_job_back_in_the_queue_is_not_the_running_row(status) -> None:
    host = controller(running="52bc0faf")

    host._on_job_status_for_panels(SimpleNamespace(job_id="52bc0faf"), status)

    assert cleared(host)
    host._runtime_projection_coordinator.publish_runtime_status.assert_called_with(None)


def test_another_jobs_return_to_the_queue_leaves_the_running_row() -> None:
    """A failed job queued again (retry) while another one runs must not blank the running one."""

    host = controller(running="running-now")

    host._on_job_status_for_panels(SimpleNamespace(job_id="retried"), JobStatus.QUEUED)

    assert not cleared(host)


def test_a_stopping_row_waits_for_the_runner_even_when_the_job_is_returned() -> None:
    host = controller(running="job-1", stopping=True)

    host._on_job_status_for_panels(SimpleNamespace(job_id="job-1"), JobStatus.QUEUED)

    assert not cleared(host)


@pytest.mark.parametrize("status", [JobStatus.RUNNING, JobStatus.COMPLETED])
def test_other_statuses_do_not_clear_the_row_here(status) -> None:
    host = controller(running="job-1")

    host._on_job_status_for_panels(SimpleNamespace(job_id="job-1"), status)

    assert not cleared(host)


@pytest.mark.parametrize("name", ["_on_job_finished", "_on_job_failed"])
def test_finish_and_fail_still_clear_the_row_and_refresh(name) -> None:
    host = controller(running="job-1")

    getattr(host, name)(SimpleNamespace(job_id="job-1"))

    assert cleared(host)
    coordinator = host._runtime_projection_coordinator
    coordinator.publish_history_refresh.assert_called_once()
    coordinator.publish_queue_refresh.assert_called_once()
    host._clear_runtime_status_cache.assert_called_once()
