"""VIDEO-BACKEND-HOLD-RECHECK: the video-backend hold is released by "Try again", with no app restart.

The 2026-12-18 incident: two clips failed "Managed ComfyUI did not become ready", the third start went back to QUEUED and
the whole queue was held "until restart" though the GPU was healthy. Offline, on the real queue, runner and coordinators
(the scenario helpers of ``test_gpu_loss_hold_comfy``): nothing contacts a backend or touches a GPU.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.controller.app_controller_services.dispatch_hold_status import format_dispatch_hold
from src.controller.job_service_outage import try_video_backend_again
from src.controller.video_backend_hold import (
    GPU_QUARANTINED,
    HOLD_OWNER,
    HOLD_REASON,
    NOT_HELD,
    TRIED,
    video_backend_hold_info,
)
from src.queue.job_model import JobStatus
from src.queue.job_queue import JobQueue
from src.services.queue_idle_report import idle_reason
from tests.queue.test_gpu_loss_containment_180 import LOST
from tests.queue.test_gpu_loss_hold_comfy import HEALTHY, JOBS, Videos, lost_connection
from tests.queue.test_webui_outage_containment_171 import settle, wait_for


@pytest.fixture
def videos(tmp_path: Path):
    built: list[Videos] = []

    def factory(*args: Any, **kwargs: Any) -> Videos:
        built.append(Videos(tmp_path, *args, **kwargs))
        return built[-1]

    yield factory
    for scenario in built:
        scenario.stack.close()


def held_run(videos):
    """The incident: the first clip fails its start, the second is returned and the queue is held."""

    run = videos(HEALTHY, [lost_connection])
    run.drain()
    assert video_backend_hold_info(run.queue) is not None
    assert run.stack.queued_order() == run.jobs[1:]
    return run


# -- the queue: who may release an until_restart hold ------------------------------------------------------------------


def test_an_until_restart_hold_is_released_only_by_its_owner(tmp_path: Path) -> None:
    queue = JobQueue()
    assert queue.hold_admission_dispatch(reason="a", until_restart=True, owner="video_backend")

    assert queue.release_admission_dispatch() is False
    assert queue.release_admission_dispatch("someone_else") is False
    assert queue.admission_hold_info()["owner"] == "video_backend"

    assert queue.release_admission_dispatch("video_backend") is True
    assert queue.admission_hold_info() is None


def test_an_until_restart_hold_without_an_owner_stays_until_restart() -> None:
    queue = JobQueue()
    assert queue.hold_admission_dispatch(reason="other", until_restart=True)

    assert queue.release_admission_dispatch() is False
    assert queue.release_admission_dispatch("video_backend") is False
    assert queue.admission_hold_info()["until_restart"] is True


def test_an_ordinary_admission_hold_is_still_released_by_anyone() -> None:
    queue = JobQueue()
    assert queue.hold_admission_dispatch(reason="runtime")

    assert queue.release_admission_dispatch() is True
    assert queue.release_admission_dispatch() is False  # nothing to release


# -- the hold's words --------------------------------------------------------------------------------------------------


def test_the_hold_says_comfyui_did_not_start_and_names_the_remedy(videos) -> None:
    run = held_run(videos)

    info = run.queue.admission_hold_info()
    assert (info["reason"], info["owner"], info["until_restart"]) == (HOLD_REASON, HOLD_OWNER, True)
    sentence = format_dispatch_hold(run.queue.dispatch_summary())
    assert "GPU looks fine" in sentence and "Try again" in sentence
    assert "video backend is failing" in sentence
    assert "GPU looks fine" in idle_reason(run.service)


# -- releasing it ------------------------------------------------------------------------------------------------------


def test_try_again_releases_the_hold_and_the_queue_runs_on(videos) -> None:
    run = held_run(videos)
    run.script.extend([None] * len(JOBS))

    assert try_video_backend_again(run.service) == TRIED

    wait_for(lambda: len(run.with_status(JobStatus.COMPLETED)) == len(JOBS) - 1)
    settle()
    assert run.queue.admission_hold_info() is None
    assert run.with_status(JobStatus.FAILED) == run.jobs[:1]


def test_a_release_that_fails_puts_the_hold_back_and_returns_the_job(videos) -> None:
    run = held_run(videos)
    started = len(run.stack.calls)  # the script is empty: every further start fails

    assert try_video_backend_again(run.service) == TRIED

    wait_for(lambda: len(run.stack.calls) > started and video_backend_hold_info(run.queue))
    settle()
    assert video_backend_hold_info(run.queue) is not None
    assert run.with_status(JobStatus.FAILED) == run.jobs[:1]  # the returned job did not fail
    assert run.stack.queued_order() == run.jobs[1:]
    assert len(run.stack.calls) == started + 1  # one trial, then held again


def test_try_again_with_no_hold_does_nothing(videos) -> None:
    run = videos(HEALTHY, [None] * 3, jobs=JOBS[:3])

    assert try_video_backend_again(run.service) == NOT_HELD


def test_a_gpu_quarantine_wins_and_is_left_alone(videos) -> None:
    run = videos(LOST, [lost_connection])
    run.drain()
    assert run.queue.is_gpu_quarantined()

    assert try_video_backend_again(run.service) == GPU_QUARANTINED

    assert run.queue.is_gpu_quarantined()
    assert video_backend_hold_info(run.queue) is None  # a quarantine is not the video hold
    assert run.stack.queued_order() == run.jobs[1:]


def test_a_service_without_the_coordinator_answers_not_held() -> None:
    class Bare:
        _webui_outage = None

    assert try_video_backend_again(Bare()) == NOT_HELD
