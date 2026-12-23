"""VIDEO-BACKEND-HOLD-AUTO: a bounded automatic re-check releases the video-backend hold. Fakes only: no ComfyUI, no timers."""

from __future__ import annotations

import threading
from collections.abc import Callable
from types import SimpleNamespace

import pytest

from src.controller.job_service import JobService
from src.controller.video_backend_hold import (
    BUSY_RECHECK_S,
    HOLD_OWNER,
    RECHECK_DELAYS_S,
    RECHECK_THREAD_NAME,
    TRIED,
    VideoBackendHold,
    video_backend_hold_info,
)
from src.controller.webui_outage_coordinator import WebUIOutageCoordinator
from src.queue.job_queue import JobQueue
from tests.helpers.njr_factory import make_queue_job


class FakeClock:
    """Collects what would be scheduled; ``fire`` runs the oldest pending action."""

    def __init__(self) -> None:
        self.pending: list[tuple[float, Callable[[], None]]] = []
        self.delays: list[float] = []

    def __call__(self, delay: float, action: Callable[[], None]) -> None:
        self.delays.append(delay)
        self.pending.append((delay, action))

    def fire(self) -> bool:
        if not self.pending:
            return False
        _, action = self.pending.pop(0)
        action()
        return True


def comfy_job() -> SimpleNamespace:
    return SimpleNamespace(job_id="clip")


def place(queue: JobQueue, hold: VideoBackendHold) -> None:
    """Place the hold the way ``assess`` does (second consecutive failed start)."""

    assert queue.hold_admission_dispatch(
        reason="x", until_restart=True, owner=HOLD_OWNER, comfy_only=True
    )
    hold._arm_recheck()


def build(answers: list[bool | Exception]):
    queue = JobQueue()
    clock = FakeClock()
    calls: list[int] = []

    def start(_token: object) -> bool:
        calls.append(1)
        answer = answers.pop(0) if answers else False
        if isinstance(answer, Exception):
            raise answer
        return answer

    hold = VideoBackendHold(queue, start_backend=start, schedule=clock)
    return queue, hold, clock, calls


def test_the_default_is_three_tries_over_fifteen_minutes() -> None:
    assert len(RECHECK_DELAYS_S) == 3 and sum(RECHECK_DELAYS_S) == 900.0


def test_a_backend_that_answers_releases_the_hold() -> None:
    queue, hold, clock, calls = build([False, True])
    place(queue, hold)

    clock.fire()
    assert video_backend_hold_info(queue) is not None and len(calls) == 1
    clock.fire()

    assert video_backend_hold_info(queue) is None and len(calls) == 2
    assert not clock.pending


def test_after_the_last_try_the_hold_stays_for_try_again() -> None:
    queue, hold, clock, calls = build([])
    place(queue, hold)

    while clock.fire():
        pass

    assert len(calls) == len(RECHECK_DELAYS_S)
    assert clock.delays == list(RECHECK_DELAYS_S)
    assert video_backend_hold_info(queue) is not None
    assert hold.try_again() == "tried"


def test_a_start_that_raises_counts_as_a_failed_try() -> None:
    queue, hold, clock, calls = build([RuntimeError("boom"), True])
    place(queue, hold)

    clock.fire()
    clock.fire()

    assert video_backend_hold_info(queue) is None


def test_try_again_cancels_the_pending_rechecks() -> None:
    queue, hold, clock, calls = build([True])
    place(queue, hold)

    assert hold.try_again() == "tried"
    clock.fire()

    assert calls == []  # the pending re-check did nothing


def test_a_gpu_quarantine_stops_the_rechecks() -> None:
    queue, hold, clock, calls = build([True])
    place(queue, hold)
    queue.is_gpu_quarantined = lambda: True  # type: ignore[method-assign]

    clock.fire()

    assert calls == []


def test_a_new_hold_starts_a_fresh_count() -> None:
    queue, hold, clock, calls = build([])
    place(queue, hold)
    clock.fire()
    clock.pending.clear()
    queue.release_admission_dispatch(HOLD_OWNER)

    place(queue, hold)
    while clock.fire():
        pass

    assert len(calls) == 1 + len(RECHECK_DELAYS_S)


def _pending_timers() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == RECHECK_THREAD_NAME and t.is_alive()]


@pytest.mark.parametrize("ending", ["close", "try_again", "new_hold", "app_shutdown"])
def test_no_recheck_timer_outlives_the_hold_that_armed_it(ending: str) -> None:
    """A left-running timer calls ``ensure_running`` on whatever ComfyUI manager is registered minutes later."""

    queue = JobQueue()
    coordinator = WebUIOutageCoordinator(queue)
    hold = coordinator._video  # the real timer schedule
    place(queue, hold)
    first = hold._pending

    if ending == "close":
        coordinator.close()
    elif ending == "try_again":
        assert coordinator.try_video_backend_again() == TRIED
    elif ending == "new_hold":
        hold._arm_recheck()
    else:
        service = JobService(queue, runner=SimpleNamespace())
        service.webui_outage = coordinator
        service.request_shutdown()
    first.join(2.0)

    assert not first.is_alive()
    hold.close()
    assert _pending_timers() == []
    hold._arm_recheck()  # a closed hold arms nothing
    assert _pending_timers() == []


def test_a_recheck_waits_while_another_job_runs_and_is_not_counted() -> None:
    queue, hold, clock, calls = build([True])
    place(queue, hold)
    queue.submit(make_queue_job("forge", backend_options={"image": {"backend_id": "forge_webui"}}))
    assert queue.claim_next_job() is not None  # the hold lets Forge work through

    clock.fire()
    assert calls == [] and clock.delays[-1] == BUSY_RECHECK_S

    queue.mark_completed("forge")
    clock.fire()
    assert calls == [1] and video_backend_hold_info(queue) is None
