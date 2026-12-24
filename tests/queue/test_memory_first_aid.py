"""OOM-FIRST-AID: unload and retry once, restart the owned engine once, then hold it. Fakes only: no engine, no process."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from src.controller import engine_failure_brake as brake
from src.controller.memory_first_aid import (
    MemoryFirstAid,
    driver_changed,
    holders_text,
    suggestion,
)
from src.controller.video_backend_hold import TRIED
from src.queue.job_model import JobStatus
from src.queue.job_repository import JobRepository
from src.utils.stray_engine_process import FAILED, GONE, STOPPED, StrayEngine
from src.video.after_clip import step_warnings_of
from tests.queue.test_brake_per_model import comfy_error, forge_error
from tests.queue.test_webui_outage_containment_171 import (
    CONNECTION,
    Stack,
    comfy,
    failed,
    image,
    settle,
    svd,
    wait_for,
)

OOM = "txt2img error: OutOfMemoryError: CUDA out of memory. Tried to allocate 2.00 GiB"
DONE = {"success": True, "variants": [{"path": "out/a.png"}]}
SNAPSHOT = {
    "memory": "graphics_card",
    "driver_at_start": "1",
    "driver_now": "1",
    "own_processes": [{"kind": "Forge", "card_mib": 9216}, {"kind": "app", "card_mib": 512}],
    "largest_other_card_users": [{"program": "game.exe", "card_mib": 2048}],
}
STRAY = StrayEngine("Forge", 4711, 1000.0, 2048)


class FakeCare:
    """The runtimes' owner: counts, and answers what the test says."""

    def __init__(self) -> None:
        self.unloads: list[str] = []
        self.restarts: list[str] = []
        self.owned = True
        self.free: Callable[[], int | None] = lambda: 11000
        self.during_unload: Callable[[], None] = lambda: None

    def unload(self, engine: str) -> bool:
        self.unloads.append(engine)
        self.during_unload()
        return self.owned

    def restart(self, engine: str) -> bool:
        self.restarts.append(engine)
        return self.owned

    def free_mib(self) -> int | None:
        return self.free()


class Aided(Stack):
    """The real queue, worker, coordinator and brake, with the first aid's hands replaced."""

    def __init__(
        self, tmp_path: Path, behavior: Any, care: FakeCare | None = None, **fields: Any
    ) -> None:
        super().__init__(tmp_path, behavior, up=True, **fields)
        self.care = care or FakeCare()
        self.found: StrayEngine | None = None
        self.stop_answer = STOPPED
        self.stopped: list[StrayEngine] = []
        self.first_aid = MemoryFirstAid(
            self.queue,
            self.coordinator._brake,
            webui_manager=lambda: None,
            care=self.care,
            find_stray=lambda: self.found,
            stop_stray=self._stop,
            look_s=0.005,
            measure_every_s=0.01,
        )
        self.coordinator.first_aid = self.first_aid
        self.coordinator._memory._collect = lambda parts: parts.update(SNAPSHOT)

    def _stop(self, stray: StrayEngine) -> str:
        self.stopped.append(stray)
        return self.stop_answer

    def saved(self, job_id: str) -> Any:
        return next(
            job for job in self.repository.list_recent_jobs(limit=50) if job.job_id == job_id
        )


@pytest.fixture
def make(tmp_path: Path):
    stacks: list[Aided] = []

    def build(behavior: Any, **fields: Any) -> Aided:
        stacks.append(Aided(tmp_path, behavior, **fields))
        return stacks[-1]

    yield build
    for stack in stacks:
        stack.close()


def after(
    failures: int, failure: Callable[[Any], Any] = lambda _job: forge_error(OOM)
) -> Callable[[Any], Any]:
    """The first ``failures`` runs fail."""

    runs = iter(range(1000))
    return lambda job: failure(job) if next(runs) < failures else DONE


def finished(stack: Aided, *job_ids: str) -> Callable[[], bool]:
    ended = {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED}
    return lambda: all(stack.status(job_id) in ended for job_id in job_ids)


# -- the steps -------------------------------------------------------------------------------------------------------


def test_the_first_memory_error_unloads_once_and_retries_the_unchanged_job_in_its_place(
    make,
) -> None:
    stack = make(after(1))
    job = image("a")
    before = job._normalized_record.to_dict()
    stack.submit(job, image("b"))
    stack.start()
    wait_for(finished(stack, "a", "b"))

    assert stack.calls == ["a", "a", "b"]
    assert stack.status("a") is JobStatus.COMPLETED
    assert (stack.care.unloads, stack.care.restarts) == (["Forge"], [])
    assert job._normalized_record.to_dict() == before
    assert brake.engine_hold_info(stack.queue) is None
    assert (stack.first_aid._restart_due, stack.first_aid._used_up) == (set(), set())


def test_a_failed_retry_is_published_with_its_reason_and_the_engine_restarts_before_the_next_job(
    make,
) -> None:
    stack = make(after(2))
    stack.submit(image("a"), image("b"))
    stack.start()
    wait_for(finished(stack, "a", "b"))

    assert stack.calls == ["a", "a", "b"]
    assert (stack.status("a"), stack.status("b")) == (JobStatus.FAILED, JobStatus.COMPLETED)
    assert (stack.care.unloads, stack.care.restarts) == (["Forge"], ["Forge"])
    assert brake.engine_hold_info(stack.queue) is None
    (note,) = step_warnings_of(stack.saved("a").result)
    assert note == (
        "Forge ran out of graphics card memory. In use: Forge 9.0 GB, game.exe 2.0 GB, StableNew 0.5 GB. "
        "Try a smaller picture size."
    )


@pytest.mark.parametrize(
    ("build", "failure", "engine", "field"),
    [
        (image, lambda _job: forge_error(OOM), "Forge", "webui_only"),
        (
            comfy,
            lambda job: comfy_error(job, "torch.OutOfMemoryError: Allocation on device"),
            "ComfyUI",
            "comfy_only",
        ),
    ],
    ids=["forge", "comfy"],
)
def test_the_next_job_with_the_same_error_holds_the_engine_and_goes_back(
    make, build, failure, engine, field
) -> None:
    stack = make(lambda job: DONE if job.job_id == "other" else failure(job))
    other = comfy("other") if engine == "Forge" else image("other")
    stack.submit(build("a"), build("b"), build("c"), other)
    stack.start()
    wait_for(lambda: stack.status("other") is JobStatus.COMPLETED)
    settle(0.1)

    assert stack.calls == ["a", "a", "b", "other"]
    assert stack.queued_order() == ["b", "c"]
    assert (stack.care.unloads, stack.care.restarts) == ([engine], [engine])
    shown = brake.engine_hold_info(stack.queue)
    assert shown["engine"] == engine
    assert "keeps running out of graphics card memory" in shown["reason"]
    assert "Forge 9.0 GB" in shown["reason"]
    assert stack.queue.admission_hold_info(brake.HOLD_OWNER)[field] is True

    stack.behavior = lambda _job: DONE
    assert stack.coordinator.try_video_backend_again() == TRIED
    wait_for(finished(stack, "b", "c"))
    assert stack.status("c") is JobStatus.COMPLETED
    assert stack.first_aid._used_up == set()


def test_a_success_gives_the_next_failure_the_whole_procedure_again(make) -> None:
    stack = make(lambda job: DONE if job.job_id == "good" else forge_error(OOM))
    stack.submit(image("a"), image("good"), image("b"))
    stack.start()
    wait_for(finished(stack, "a", "good", "b"))

    assert stack.calls == ["a", "a", "good", "b", "b"]
    assert stack.care.restarts == ["Forge"]
    assert brake.engine_hold_info(stack.queue) is None


def test_a_restart_of_the_app_does_not_give_a_second_retry(make, tmp_path: Path) -> None:
    care = FakeCare()
    first = make(lambda _job: forge_error(OOM), care=care)
    care.during_unload = first.queue.pause
    first.submit(image("a"))
    first.start()
    wait_for(lambda: first.status("a") is JobStatus.QUEUED and care.unloads == ["Forge"])
    first.close()

    second = make(lambda _job: forge_error(OOM), repository=JobRepository(tmp_path / "queue.db"))
    second.queue.resume()
    assert second.queue.get_job("a").execution_metadata.memory_retry_used is True
    second.start()
    wait_for(finished(second, "a"))
    assert (second.calls, second.care.unloads) == (["a"], [])
    assert second.status("a") is JobStatus.FAILED


def test_a_retry_that_cannot_be_saved_is_not_made(make, monkeypatch) -> None:
    stack = make(lambda _job: forge_error(OOM))

    def broken(_job: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(stack.queue, "persist_runtime_state", broken)
    job = image("a")
    assert stack.first_aid._retry(job, "Forge") is False
    assert stack.care.unloads == []


# -- when not ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "failure",
    [
        {**failed(timeout=True), "error": OOM},
        {**failed(http_status=500, request_may_have_executed=True, timeout=True), "error": OOM},
        {**failed(**CONNECTION, request_may_have_executed=True), "error": OOM},
        {**forge_error(OOM), "variants": [{"path": "out/a.png"}]},
        {**failed(http_status=422), "error": OOM},
        forge_error("RuntimeError: something else"),
    ],
    ids=["timeout", "may-have-executed", "lost", "output", "refused", "another-error"],
)
def test_an_uncertain_failure_or_one_with_output_is_left_to_the_brake(make, failure) -> None:
    stack = make(lambda _job: failure)
    stack.submit(image("a"))
    stack.start()
    wait_for(finished(stack, "a"))

    assert (stack.calls, stack.care.unloads, stack.care.restarts) == (["a"], [], [])
    assert stack.queue.get_job("a").execution_metadata.memory_retry_used is False


def test_a_checkpoint_or_a_finished_segment_prevents_the_retry(make) -> None:
    from src.queue.job_model import StageCheckpoint

    stack = make(lambda _job: DONE)
    job = image("a")
    job.execution_metadata.stage_checkpoints.append(
        StageCheckpoint(stage_name="txt2img", output_paths=["a.png"])
    )
    engine, _text, _assessment = stack.first_aid._memory_error(job, forge_error(OOM), None)
    assert engine is None

    error = comfy_error(comfy("c"), "torch.OutOfMemoryError: Allocation on device")
    assert stack.first_aid._memory_error(comfy("c"), error, None)[0] == "ComfyUI"
    segment = {"sequence_artifact": {"completed_segments": [{"path": "s.mp4"}]}}
    for made, build in ((error, comfy), ({"error": "CUDA out of memory"}, svd)):
        made = {**made, "metadata": {**made.get("metadata", {}), **segment}}
        assert stack.first_aid._memory_error(build("c"), made, None)[0] is None


def test_an_engine_of_somebody_else_is_never_touched(make) -> None:
    care = FakeCare()
    care.owned = False
    stack = make(lambda _job: forge_error(OOM), care=care)
    stack.submit(image("a"), image("b"))
    stack.start()
    wait_for(lambda: brake.engine_hold_info(stack.queue) is not None)
    settle(0.1)

    assert stack.calls == ["a", "b"]  # no retry
    assert (stack.status("a"), stack.status("b")) == (JobStatus.FAILED, JobStatus.QUEUED)


def test_a_quarantined_card_is_left_alone(make) -> None:
    stack = make(lambda _job: DONE)
    stack.queue.quarantine_gpu_dispatch({"incident_id": "gpu-test"})
    stack.first_aid._restart_due.add("Forge")
    stack.queue.submit(image("a"))

    recorded: list[int] = []
    answer = stack.first_aid.assess(
        image("x"), result=forge_error(OOM), record=lambda: recorded.append(1)
    )
    assert (answer, recorded) == (None, [])
    assert stack.first_aid.prepare_next() is None
    assert (stack.care.unloads, stack.care.restarts) == ([], [])


# -- SVD and Diffusers ---------------------------------------------------------------------------------------------------


def test_a_row_of_failing_svd_jobs_stops_early_and_only_svd_is_held(make) -> None:
    def behavior(job: Any) -> Any:
        return RuntimeError("CUDA out of memory") if job.job_id.startswith("svd") else DONE

    stack = make(behavior)
    stack.submit(*(svd(f"svd-{n}") for n in range(38)), image("picture"), comfy("clip"))
    stack.start()
    wait_for(finished(stack, "picture", "clip"))
    settle(0.1)

    assert stack.calls == ["svd-0", "svd-0", "svd-1", "picture", "clip"]
    assert len(stack.queued_order()) == 37
    shown = brake.engine_hold_info(stack.queue)
    assert shown["engine"] == "SVD" and "Restart StableNew" in shown["reason"]
    assert (stack.care.unloads, stack.care.restarts) == (["svd_native"], [])


# -- the time limit ------------------------------------------------------------------------------------------------------


def test_a_memory_error_after_twenty_minutes_is_handled_and_another_error_is_still_not_counted(
    make,
) -> None:
    from datetime import timedelta

    def late(text: str) -> Callable[[Any], Any]:
        def run(job: Any) -> Any:
            job.started_at -= timedelta(minutes=20)
            return forge_error(text)

        return run

    stack = make(late(OOM))
    stack.submit(image("a"))
    stack.start()
    wait_for(finished(stack, "a"))
    assert stack.calls == ["a", "a"]

    stack.behavior = late("RuntimeError: something else")
    stack.submit(*(image(f"b{n}") for n in range(5)))
    wait_for(finished(stack, *(f"b{n}" for n in range(5))))
    assert brake.engine_hold_info(stack.queue) is None


# -- the wait ------------------------------------------------------------------------------------------------------------


def rising() -> Callable[[], int]:
    state = {"free": 1000}

    def read() -> int:
        state["free"] += 500
        return state["free"]

    return read


def test_the_wait_ends_when_memory_stops_rising_or_the_idle_level_is_back(make) -> None:
    stack = make(lambda _job: DONE)
    job = image("a")
    stack.queue.submit(job)
    job.status = JobStatus.RUNNING
    readings = iter([2000, 6000, 9000, 9010, 9020, 9015, 1])
    stack.care.free = lambda: next(readings)
    assert stack.first_aid._wait_for_memory(job, "Forge", time.monotonic()) == 9020
    assert next(readings) == 1  # three steady readings were enough

    readings = iter([3000, 9000, 1])
    stack.care.free = lambda: next(readings)
    assert stack.first_aid._wait_for_memory(job, "Forge", time.monotonic()) == 9000
    assert next(readings) == 1  # the level of an idle engine: no more readings


def test_the_wait_is_never_longer_than_its_limit(make) -> None:
    stack = make(lambda _job: DONE)
    job = image("a")
    stack.queue.submit(job)
    job.status = JobStatus.RUNNING
    stack.first_aid._wait_s = 0.1
    stack.care.free = rising()
    started = time.monotonic()
    stack.first_aid._wait_for_memory(job, "Forge", started)
    assert 0.09 <= time.monotonic() - started < 3


def test_cancel_during_the_wait_ends_it_and_cancels_the_job(make) -> None:
    stack = make(lambda _job: forge_error(OOM))
    stack.care.free = rising()
    stack.submit(image("a"), comfy("b"))
    stack.start()
    wait_for(lambda: stack.care.unloads == ["Forge"])
    stack.behavior = lambda _job: DONE
    settle(0.05)
    started = time.monotonic()
    stack.queue.mark_cancelled("a")
    wait_for(finished(stack, "b"))

    assert time.monotonic() - started < 5
    assert stack.status("a") is JobStatus.CANCELLED
    assert stack.calls == ["a", "b"]


def test_closing_the_app_during_the_wait_ends_it_and_keeps_the_job(make) -> None:
    stack = make(lambda _job: forge_error(OOM))
    stack.care.free = rising()
    stack.submit(image("a"))
    stack.start()
    wait_for(lambda: stack.care.unloads == ["Forge"])
    started = time.monotonic()
    stack.queue.fence_dispatch()
    wait_for(lambda: stack.status("a") is not JobStatus.RUNNING)
    assert time.monotonic() - started < 5
    assert stack.calls == ["a"]
    assert stack.saved("a").status is not JobStatus.FAILED


def test_pause_during_the_wait_is_accepted_at_once_and_nothing_starts(make) -> None:
    stack = make(lambda _job: forge_error(OOM))
    release = threading.Event()
    stack.care.during_unload = lambda: release.wait(5)
    stack.submit(image("a"))
    stack.start()
    wait_for(lambda: stack.care.unloads == ["Forge"])
    started = time.monotonic()
    stack.queue.pause()
    assert time.monotonic() - started < 1
    release.set()
    wait_for(lambda: stack.status("a") is JobStatus.QUEUED)
    settle(0.1)
    assert stack.calls == ["a"]


def test_the_restart_is_left_to_the_worker_and_never_beside_a_job(make) -> None:
    stack = make(lambda _job: DONE)
    stack.first_aid._restart_due.add("Forge")
    stack.queue.submit(image("a"))
    assert stack.first_aid.prepare_next(allow_launch=False) == "launch_needed"
    assert stack.care.restarts == []
    assert stack.queue.try_reserve_dispatch()  # somebody else has the slot
    assert stack.first_aid.prepare_next() is None and stack.care.restarts == []
    stack.queue.release_dispatch_reservation()
    stack.first_aid.prepare_next()
    stack.first_aid.prepare_next()
    assert stack.care.restarts == ["Forge"]


# -- the words -----------------------------------------------------------------------------------------------------------


def test_the_suggestion_fits_the_job_and_a_changed_driver_comes_first() -> None:
    assert suggestion(image("a"), "Forge", SNAPSHOT, OOM) == "Try a smaller picture size"
    assert "fewer frames" in suggestion(svd("s"), "svd_native", SNAPSHOT, OOM)
    assert "decode chunk" in suggestion(comfy("c"), "ComfyUI", SNAPSHOT, "VAEDecode: out of memory")
    changed = {**SNAPSHOT, "driver_now": "2"}
    assert driver_changed(changed) and not driver_changed(SNAPSHOT) and not driver_changed(None)
    assert "restart StableNew" in suggestion(image("a"), "Forge", changed, OOM)


def test_holders_are_the_largest_three_and_missing_facts_are_left_out() -> None:
    assert holders_text(SNAPSHOT) == "Forge 9.0 GB, game.exe 2.0 GB, StableNew 0.5 GB"
    assert holders_text(None) == ""
    assert holders_text({"own_processes": "not available", "largest_other_card_users": []}) == ""


# -- a leftover engine ----------------------------------------------------------------------------------------------------


def test_a_leftover_engine_is_named_beside_the_hold_and_stopped_only_when_asked_for_exactly_it(
    make,
) -> None:
    stack = make(lambda _job: forge_error(OOM))
    stack.found = STRAY
    assert stack.first_aid.stray() is None
    stack.submit(image("a"), image("b"))
    stack.start()
    wait_for(lambda: stack.first_aid.stray() is not None)

    assert stack.stopped == []
    assert stack.first_aid.stop_stray(STRAY.pid, STRAY.created + 5) == GONE and stack.stopped == []
    stack.stop_answer = FAILED
    assert stack.first_aid.stop_stray(STRAY.pid, STRAY.created) == FAILED
    assert stack.first_aid.stray() == STRAY  # still offered
    stack.stop_answer = STOPPED
    assert stack.first_aid.stop_stray(STRAY.pid, STRAY.created) == STOPPED
    assert stack.first_aid.stray() is None
    assert brake.engine_hold_info(stack.queue) is not None  # stopping it releases nothing


def test_the_leftover_engine_is_not_offered_once_the_hold_is_gone(make) -> None:
    stack = make(lambda _job: forge_error(OOM))
    stack.found = STRAY
    stack.submit(image("a"), image("b"))
    stack.start()
    wait_for(lambda: stack.first_aid.stray() is not None)
    stack.queue.release_admission_dispatch(owner=brake.HOLD_OWNER)
    assert stack.first_aid.stray() is None
    assert stack.first_aid.stop_stray(STRAY.pid, STRAY.created) == GONE
