"""COMFY-VIDEO-STALL: a prompt that vanished, or a sampler that froze, fails long before the workflow's full limit.

The real ``_wait_for_history_entry`` and ``ComfyPromptProgress`` run on a fake clock against a scripted ComfyUI.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from src.api.http_transport import DispatchOutcomeUnknown
from src.video import ComfyWorkflowVideoBackend
from src.video.comfy_progress import ComfyPromptProgress
from src.video.comfy_stall import PromptStallWatch

PROMPT = "prompt-1"
GRAPH = {
    "1": {"class_type": "UNETLoader", "inputs": {}},
    "2": {"class_type": "KSamplerAdvanced", "inputs": {}},
    "3": {"class_type": "KSamplerAdvanced", "inputs": {}},
    "4": {"class_type": "VAEDecode", "inputs": {}},
    "5": {"class_type": "SomeInterpolation", "inputs": {}},
}
DONE = {PROMPT: {"outputs": {"9": {"videos": []}}, "status": {"completed": True}}}
RUNNING = {"queue_running": [[0, PROMPT, {}, {}, []]], "queue_pending": []}
PENDING = {"queue_running": [], "queue_pending": [[0, PROMPT, {}, {}, []]]}
EMPTY: dict[str, Any] = {"queue_running": [], "queue_pending": []}


class Clock:
    now = 5_000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class Comfy:
    """``queue`` and ``events`` are (seconds, value) in time order; ``done_at`` is when the history has the clip."""

    def __init__(self, clock: Clock, *, queue, events=(), done_at=float("inf"), silent=()) -> None:
        self.clock, self.start = clock, clock.now
        self.queue, self.events, self.done_at, self.silent = queue, list(events), done_at, silent
        self.stopped: list[str] = []

    @property
    def elapsed(self) -> float:
        return self.clock.now - self.start

    def get_history(self, _prompt_id: str) -> dict[str, Any]:
        if any(a <= self.elapsed < b for a, b in self.silent):
            self.clock.now += 10.0
            raise DispatchOutcomeUnknown("no answer", method="GET", path="/history")
        return DONE if self.elapsed >= self.done_at else {}

    def get_queue(self, **_options: Any) -> Any:
        value = [value for at, value in self.queue if at <= self.elapsed][-1]
        if isinstance(value, Exception):
            raise value
        return value

    def interrupt(self, prompt_id: str) -> None:
        self.stopped.append(prompt_id)

    def read_messages(self) -> list[str]:
        due = [text for at, text in self.events if at <= self.elapsed]
        self.events = [item for item in self.events if item[0] > self.elapsed]
        return due

    def close(self) -> None:
        pass


def node(name: str) -> str:
    return json.dumps({"type": "executing", "data": {"node": name, "prompt_id": PROMPT}})


def step(name: str, value: int, total: int) -> str:
    data = {"value": value, "max": total, "node": name, "prompt_id": PROMPT}
    return json.dumps({"type": "progress", "data": data})


@pytest.fixture
def clock(monkeypatch) -> Clock:
    fake = Clock()
    monkeypatch.setattr(
        "src.video.comfy_workflow_backend.time",
        SimpleNamespace(monotonic=fake.monotonic, sleep=fake.sleep),
    )
    return fake


def wait(comfy: Comfy, *, limit: float = 2400.0) -> dict[str, Any]:
    manager = SimpleNamespace(owns_process=True, is_running=lambda: True)
    backend = ComfyWorkflowVideoBackend(history_poll_interval=1.0, process_manager=manager)
    progress = ComfyPromptProgress(
        comfy, prompt_id=PROMPT, graph=GRAPH, clock=comfy.clock.monotonic, sleep=comfy.clock.sleep
    )
    return backend._wait_for_history_entry(
        comfy, prompt_id=PROMPT, progress=progress, timeout=limit
    )


def test_a_prompt_in_neither_queue_nor_history_fails_after_a_minute(clock) -> None:
    comfy = Comfy(clock, queue=[(0, RUNNING), (300, EMPTY)])

    with pytest.raises(TimeoutError, match="neither its queue nor its history"):
        wait(comfy)

    assert 355 <= comfy.elapsed <= 375


@pytest.mark.parametrize("answer", [ConnectionError("busy"), {}, None])
def test_a_queue_that_gives_no_usable_answer_is_not_a_missing_prompt(clock, answer) -> None:
    comfy = Comfy(clock, queue=[(0, answer)], done_at=1000)

    assert wait(comfy) == DONE[PROMPT]


def test_unanswered_polls_restart_the_missing_minute(clock) -> None:
    comfy = Comfy(clock, queue=[(0, EMPTY)], silent=[(40, 100)], done_at=150)

    assert wait(comfy) == DONE[PROMPT]


def test_a_frozen_sampler_fails_in_minutes_and_its_prompt_is_stopped(clock) -> None:
    events = [(5, node("2")), (60, step("2", 1, 20)), (90, step("2", 2, 20))]
    comfy = Comfy(clock, queue=[(0, RUNNING)], events=events)

    with pytest.raises(TimeoutError, match="sampling stopped at step 2/20"):
        wait(comfy)

    assert 685 <= comfy.elapsed <= 700  # ten minutes after the last step, not the 2,400 s limit
    assert comfy.stopped == [PROMPT]


def test_a_slow_but_healthy_clip_is_never_given_up_on(clock) -> None:
    """Every phase that reports no step is far longer than the stall limit, and so is one later sampling step."""

    events = [
        (5, node("1")),
        (1500, node("2")),  # 25 minutes of loading models
        (2900, step("2", 1, 4)),  # a slow first step
        (3100, step("2", 2, 4)),
        (3300, step("2", 3, 4)),
        (4200, step("2", 4, 4)),  # 15 minutes in one step
        (5200, node("3")),  # the end of the pass; then the second model loads
        (6500, step("3", 1, 2)),
        (6700, step("3", 2, 2)),
        (6710, node("4")),  # decoding, then saving
    ]
    comfy = Comfy(clock, queue=[(0, RUNNING)], events=events, done_at=9000)

    assert wait(comfy, limit=10_000.0) == DONE[PROMPT]
    assert comfy.stopped == []


def test_a_sampler_that_ends_early_is_not_judged_in_the_next_node(clock) -> None:
    events = [(5, node("2")), (60, step("2", 1, 4)), (70, node("5"))]
    comfy = Comfy(clock, queue=[(0, RUNNING)], events=events, done_at=2000)

    assert wait(comfy) == DONE[PROMPT]


def test_a_prompt_waiting_behind_another_is_not_stuck(clock) -> None:
    comfy = Comfy(clock, queue=[(0, PENDING)], done_at=2300)

    assert wait(comfy) == DONE[PROMPT]


def test_without_a_progress_socket_only_the_full_limit_ends_a_listed_prompt(clock) -> None:
    comfy = Comfy(
        clock, queue=[(0, RUNNING)], events=[(5, node("2")), (60, step("2", 1, 4)), (61, "{")]
    )

    with pytest.raises(TimeoutError, match="Timed out after 2400 s"):
        wait(comfy)


def test_the_limit_follows_the_workflow_and_the_steps_seen() -> None:
    assert PromptStallWatch(1200).sampling_stall_seconds == 600
    assert PromptStallWatch(5400).sampling_stall_seconds == 1350

    watch = PromptStallWatch(2400)
    now = 0.0
    for number in (1, 2):
        for _ in range(20):  # 400 s per step
            assert watch.saw_step(("2", number, 9), now) is None
            now += 20.0
    assert watch.sampling_stall_seconds == 2000


def test_a_pc_that_slept_is_not_a_stall() -> None:
    watch = PromptStallWatch(2400)
    assert watch.saw_step(("2", 1, 9), 0.0) is None
    assert watch.saw_step(("2", 1, 9), 30_000.0) is None
