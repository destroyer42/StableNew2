"""COMFY-HOLD-RECHECK-NOOP: the re-check really starts ComfyUI, alone, and gives way at once. Fakes only."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.controller.engine_failure_brake import engine_hold_info
from src.controller.video_backend_hold import (
    AUTOSTART_OFF_REASON,
    AUTOSTART_OFF_REMEDY,
    BUSY_RECHECK_S,
    HOLD_OWNER,
    TRIED,
    VideoBackendHold,
    video_backend_hold_info,
)
from src.queue.admission_holds import GPU_PROBE_OWNER
from src.queue.job_model import JobStatus
from src.queue.job_queue import JobQueue
from src.video import comfy_process_manager as process_manager
from src.video.comfy_process_manager import (
    ComfyAutostartOff,
    ComfyProcessConfig,
    ComfyProcessManager,
)
from tests.helpers.njr_factory import make_queue_job
from tests.queue.test_gpu_loss_hold_comfy import HEALTHY, Videos
from tests.queue.test_video_backend_hold_auto_recheck import FakeClock, place

USUAL_S = 2.0


class FakeProcess:
    pids = iter(range(5000, 9000))

    def __init__(self) -> None:
        self.pid, self.code = next(self.pids), None

    def poll(self) -> int | None:
        return self.code

    def wait(self, timeout: float | None = None) -> int:
        return 0


class FakeManaged:
    started: list[FakeManaged] = []
    contained = True

    def __init__(self, command: list[str], **_kwargs: Any) -> None:
        self.process: FakeProcess | None = None

    @property
    def pid(self) -> int | None:
        return self.process.pid if self.process else None

    def start(self) -> FakeProcess:
        self.process = FakeProcess()
        FakeManaged.started.append(self)
        return self.process

    def stop(self, *, grace_seconds: float = 5.0) -> None:
        if self.process:
            self.process.code = 0

    def is_running(self) -> bool:
        return self.process is not None and self.process.code is None

    def stdout_tail(self) -> list[str]:
        return []

    stderr_tail = stdout_tail

    def wait_output_drained(self, timeout: float) -> bool:
        return True


class Comfy:
    """A real process manager over a fake process; ``ready`` says when the fake ComfyUI answers."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, autostart: bool = True) -> None:
        FakeManaged.started = []
        self.ready, self.waiting = threading.Event(), threading.Event()
        monkeypatch.setattr(process_manager, "wait_for_comfy_ready", self._wait)
        monkeypatch.setattr(process_manager, "probe_comfy_endpoint", lambda *_a, **_k: "free")
        monkeypatch.setattr(process_manager, "install_owned_nodes", lambda *_a: {})
        monkeypatch.setattr(ComfyProcessManager, "_start_exit_watch", lambda *_a: None)
        self.manager = ComfyProcessManager(
            ComfyProcessConfig(command=["never-run"], autostart_enabled=autostart),
            process_factory=FakeManaged,  # type: ignore[arg-type]
        )
        self.manager.stop()  # as after a job: released, so no longer the registered one

    def _wait(self, _url: str, *, abort_if=None, cancel_token=None, **_options: Any) -> bool:
        self.waiting.set()
        while not self.ready.wait(0.01):
            if cancel_token is not None:
                cancel_token.check_cancelled()
            if abort_if is not None and abort_if():
                raise TimeoutError("the process exited")
        return True


@pytest.fixture
def comfy(monkeypatch: pytest.MonkeyPatch) -> Comfy:
    return Comfy(monkeypatch)


def held() -> tuple[JobQueue, VideoBackendHold, FakeClock]:
    queue, clock = JobQueue(), FakeClock()
    hold = VideoBackendHold(queue, schedule=clock)
    place(queue, hold)
    return queue, hold, clock


def forge_job(job_id: str = "forge") -> Any:
    return make_queue_job(job_id, backend_options={"image": {"backend_id": "forge_webui"}})


def in_background(clock: FakeClock, comfy: Comfy) -> threading.Thread:
    thread = threading.Thread(target=clock.fire, daemon=True)
    thread.start()
    assert comfy.waiting.wait(5.0)
    return thread


def running() -> list[FakeManaged]:
    return [managed for managed in FakeManaged.started if managed.is_running()]


def test_the_recheck_starts_the_released_comfyui_and_the_held_job_can_go_on(comfy: Comfy) -> None:
    queue, hold, clock = held()
    queue.submit(make_queue_job("clip", backend_options={"image": {"backend_id": "comfy"}}))
    comfy.ready.set()

    clock.fire()

    assert len(FakeManaged.started) == 1 and running() == []
    assert video_backend_hold_info(queue) is None
    claimed = queue.claim_next_job()
    assert claimed is not None and claimed.job_id == "clip"


def test_no_job_is_claimed_during_the_start_and_none_is_lost(comfy: Comfy) -> None:
    queue, hold, clock = held()
    thread = in_background(clock, comfy)
    queue.submit(forge_job())

    assert queue.claim_next_job() is None and queue.get_next_job() is None
    assert queue.mark_running("forge") is None and queue.peek_next_dispatch_candidate() is None
    assert not queue.try_reserve_dispatch()

    comfy.ready.set()
    thread.join(5.0)
    claimed = queue.claim_next_job()
    assert claimed is not None and claimed.job_id == "forge"


@pytest.mark.parametrize("blocker", ["running", "paused", "update", "gpu_probe"])
def test_nothing_starts_while_a_job_runs_or_the_queue_waits(comfy: Comfy, blocker: str) -> None:
    queue, hold, clock = held()
    comfy.ready.set()
    if blocker == "running":
        queue.submit(forge_job())
        assert queue.claim_next_job() is not None
    elif blocker == "paused":
        queue.pause()
    elif blocker == "gpu_probe":
        queue.hold_admission_dispatch(reason="x", until_restart=True, owner=GPU_PROBE_OWNER)
    else:
        queue.hold_dispatch_for_update(reason="x")

    clock.fire()

    assert FakeManaged.started == [] and clock.delays[-1] == BUSY_RECHECK_S
    assert video_backend_hold_info(queue) is not None


def test_try_again_ends_a_slow_start_and_the_job_can_start_at_once(comfy: Comfy) -> None:
    queue, hold, clock = held()
    thread = in_background(clock, comfy)

    began = time.monotonic()
    assert hold.try_again() == TRIED
    thread.join(5.0)

    assert time.monotonic() - began < USUAL_S and not thread.is_alive()
    assert running() == [] and not clock.pending
    assert video_backend_hold_info(queue) is None and queue.try_reserve_dispatch()


def test_a_pause_ends_a_slow_start_and_the_try_is_not_counted(comfy: Comfy) -> None:
    queue, hold, clock = held()
    thread = in_background(clock, comfy)

    queue.pause()
    thread.join(5.0)

    assert not thread.is_alive() and running() == []
    assert clock.delays[-1] == BUSY_RECHECK_S and hold._rechecks_done == 0
    assert video_backend_hold_info(queue) is not None


def test_cancel_and_app_close_do_not_wait_for_a_slow_start(comfy: Comfy) -> None:
    queue, hold, clock = held()
    queue.submit(forge_job())
    thread = in_background(clock, comfy)

    began = time.monotonic()
    queue.mark_cancelled("forge")
    hold.close(0.0)
    comfy.manager.stop()
    assert time.monotonic() - began < USUAL_S
    thread.join(5.0)

    assert queue.get_job("forge").status is JobStatus.CANCELLED
    assert not thread.is_alive() and running() == [] and len(FakeManaged.started) == 1
    assert video_backend_hold_info(queue) is not None and not clock.pending


def test_a_close_before_the_launch_prevents_it(comfy: Comfy, monkeypatch) -> None:
    queue, hold, clock = held()
    monkeypatch.setattr(process_manager, "install_owned_nodes", lambda *_a: hold.close(0.0) or {})

    clock.fire()

    assert FakeManaged.started == []


def test_two_rechecks_at_once_start_one_process(comfy: Comfy) -> None:
    queue, first, clock = held()
    second_clock = FakeClock()
    second = VideoBackendHold(queue, schedule=second_clock)
    second._arm_recheck()
    thread = in_background(clock, comfy)

    second_clock.fire()
    assert len(FakeManaged.started) == 1 and second_clock.delays[-1] == BUSY_RECHECK_S

    comfy.ready.set()
    thread.join(5.0)
    second_clock.fire()
    assert len(FakeManaged.started) == 1  # the hold is gone: nothing left to check


def test_a_hold_back_after_an_automatic_release_waits_for_the_operator(comfy: Comfy) -> None:
    """ComfyUI answers the re-check but no job can start it: without this the two would take turns for ever."""

    queue, hold, clock = held()
    comfy.ready.set()
    clock.fire()
    place(queue, hold)
    assert not clock.pending

    assert hold.try_again() == TRIED
    place(queue, hold)
    assert len(clock.pending) == 1


def test_with_automatic_start_off_the_recheck_starts_nothing(monkeypatch) -> None:
    comfy = Comfy(monkeypatch, autostart=False)
    comfy.ready.set()
    queue, hold, clock = held()

    while clock.fire():
        pass

    assert FakeManaged.started == [] and video_backend_hold_info(queue) is not None


def test_jobs_refused_because_automatic_start_is_off_are_all_held(tmp_path: Path) -> None:
    run = Videos(tmp_path, HEALTHY, [lambda: ComfyAutostartOff("automatic start is off")])
    try:
        run.drain()

        assert run.stack.queued_order() == run.jobs
        info = engine_hold_info(run.queue)
        assert info is not None and info["owner"] == HOLD_OWNER
        assert (info["reason"], info["remedy"]) == (AUTOSTART_OFF_REASON, AUTOSTART_OFF_REMEDY)
        assert run.service.webui_outage._video._pending is None
    finally:
        run.stack.close()


def test_two_starts_at_once_launch_one_process(comfy: Comfy) -> None:
    answers: list[bool] = []
    threads = [
        threading.Thread(target=lambda: answers.append(comfy.manager.ensure_running()), daemon=True)
        for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    assert comfy.waiting.wait(5.0)
    comfy.ready.set()
    for thread in threads:
        thread.join(5.0)

    assert answers == [True, True] and len(FakeManaged.started) == 1


def test_neither_a_stop_nor_a_cancelled_start_waits_for_a_slow_start(comfy: Comfy) -> None:
    outcomes: list[object] = []

    def start() -> None:
        try:
            outcomes.append(comfy.manager.ensure_running())
        except (RuntimeError, OSError) as exc:
            outcomes.append(type(exc).__name__)

    first = threading.Thread(target=start, daemon=True)
    first.start()
    assert comfy.waiting.wait(5.0)
    token = SimpleNamespace(check_cancelled=lambda: (_ for _ in ()).throw(KeyError("cancelled")))
    with pytest.raises(KeyError):  # a cancelled caller does not wait for the running start
        comfy.manager.ensure_running(cancel_token=token)  # type: ignore[arg-type]
    began = time.monotonic()
    assert comfy.manager.stop() is True
    assert time.monotonic() - began < USUAL_S
    first.join(5.0)

    assert not first.is_alive() and len(FakeManaged.started) == 1 and running() == []
    assert outcomes and outcomes[0] is not True


def test_a_stop_during_a_health_check_is_not_answered_with_a_new_launch(comfy: Comfy) -> None:
    comfy.ready.set()
    assert comfy.manager.ensure_running()
    comfy.ready.clear()
    comfy.waiting.clear()
    errors: list[str] = []

    def check() -> None:
        try:
            comfy.manager.ensure_running()
        except RuntimeError as exc:
            errors.append(str(exc))

    thread = threading.Thread(target=check, daemon=True)
    thread.start()
    assert comfy.waiting.wait(5.0)
    comfy.manager.stop()
    thread.join(5.0)

    assert errors == ["ComfyUI was stopped while it was starting"]
    assert len(FakeManaged.started) == 1
