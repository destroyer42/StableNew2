"""A stuck ComfyUI prompt ends long before the workflow's full limit (COMFY-VIDEO-STALL, COMFY-STALL-LEFT).

The real ``_wait_for_history_entry`` and ``ComfyPromptProgress`` run on a fake clock against a scripted ComfyUI.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from src.api.http_transport import DispatchOutcomeUnknown
from src.video import ComfyWorkflowVideoBackend
from src.video.comfy_progress import progress_socket, prompt_progress
from src.video.comfy_stall import (
    CLIP_MOST_OF_LIMIT,
    PromptStallWatch,
    clip_stall_watch,
    prompt_state,
)
from src.video.comfy_workflow_backend import _queue_membership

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
BEHIND_ANOTHER = {**PENDING, "queue_running": [[0, "someone-elses", {}, {"client_id": "x"}, []]]}


class Clock:
    now = 5_000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class Comfy:
    """``queue`` and ``events`` are (seconds, value) in time order; ``done_at`` is when the history has the clip.

    The progress socket drops at each of ``drops``; while ``reopens`` is false it cannot be opened again.  What
    ComfyUI sends while it is closed is lost.  Before ``opens_at`` nothing can open it."""

    def __init__(
        self,
        clock: Clock,
        *,
        queue,
        events=(),
        done_at=float("inf"),
        silent=(),
        drops=(),
        reopens=True,
        opens_at=0.0,
    ) -> None:
        self.drops, self.reopens, self.opens_at = list(drops), reopens, opens_at
        self.opened: list[float] = []
        self.deleted: list[str] = []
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

    def delete_from_queue(self, prompt_ids: list[str]) -> None:
        self.deleted += prompt_ids

    def open_progress_socket(self, _client_id: str) -> Any:
        self.opened.append(self.elapsed)
        if self.elapsed < self.opens_at or (len(self.opened) > 1 and not self.reopens):
            return None
        self.events = [item for item in self.events if item[0] >= self.elapsed]
        return self

    def read_messages(self) -> list[str]:
        if self.drops and self.drops[0] <= self.elapsed:
            self.drops.pop(0)
            raise ConnectionResetError("dropped")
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


def wait(
    comfy: Comfy,
    *,
    limit: float = 2400.0,
    owned: bool = True,
    socket: bool = True,
    report: Any = None,
) -> dict[str, Any]:
    # No ``stop``: the wait never touches the process.
    manager = SimpleNamespace(owns_process=owned, is_running=lambda: True)
    backend = ComfyWorkflowVideoBackend(history_poll_interval=1.0, process_manager=manager)
    with progress_socket(comfy, "client-1", object() if socket else None) as stream:
        progress = prompt_progress(stream, PROMPT, GRAPH, clock=comfy.clock.monotonic)
        return backend._wait_for_history_entry(
            comfy, prompt_id=PROMPT, progress=progress, timeout=limit, report_liveness=report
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
    comfy = Comfy(clock, queue=[(0, RUNNING)], events=events, done_at=900)

    assert wait(comfy) == DONE[PROMPT]  # 830 s in the next node, more than a frozen sampler gets


def test_a_prompt_waiting_behind_another_is_not_stuck(clock) -> None:
    comfy = Comfy(clock, queue=[(0, PENDING)], done_at=2300)

    assert wait(comfy) == DONE[PROMPT]


def test_a_prompt_that_never_had_a_socket_ends_at_the_full_limit_and_is_stopped(clock) -> None:
    comfy = Comfy(clock, queue=[(0, RUNNING)])

    with pytest.raises(TimeoutError, match="Timed out after 2400 s"):
        wait(comfy, owned=False, socket=False)

    assert comfy.stopped == [PROMPT]  # a ComfyUI that is not ours would go on working otherwise


def test_at_the_full_limit_a_waiting_prompt_leaves_the_queue_of_a_comfyui_that_is_not_ours(
    clock,
) -> None:
    comfy = Comfy(clock, queue=[(0, PENDING)])

    with pytest.raises(TimeoutError, match="still waiting in ComfyUI's queue"):
        wait(comfy, owned=False)

    assert comfy.deleted == [PROMPT] and comfy.stopped == []


@pytest.mark.parametrize(
    ("last", "words"),
    [
        ("1", "loading models"),
        ("2", "loading models"),
        ("4", "decoding"),
        ("5", "SomeInterpolation"),
    ],
)
def test_a_freeze_outside_sampling_ends_after_a_quarter_of_an_hour(clock, last, words) -> None:
    comfy = Comfy(clock, queue=[(0, RUNNING)], events=[(5, node(last))])

    with pytest.raises(TimeoutError, match=f"outside sampling .last seen: {words}"):
        wait(comfy, owned=False)

    assert 905 <= comfy.elapsed <= 915
    assert comfy.stopped == [PROMPT]


def test_any_event_of_the_prompt_counts_as_progress(clock) -> None:
    """A tiled decoder reports its own progress, which is no sampling step."""

    events = [(5, node("4"))] + [(at, step("4", at // 800, 9)) for at in range(800, 5000, 800)]
    comfy = Comfy(clock, queue=[(0, RUNNING)], events=events, done_at=5500)

    assert wait(comfy, limit=7000.0) == DONE[PROMPT]


def test_a_dropped_socket_is_opened_again_and_the_prompt_judged_as_before(clock) -> None:
    events = [(5, node("2")), (60, step("2", 1, 20)), (100, step("2", 2, 20))]
    comfy = Comfy(clock, queue=[(0, RUNNING)], events=events, drops=[70])

    with pytest.raises(TimeoutError, match="sampling stopped at step 2/20"):
        wait(comfy)

    assert len(comfy.opened) == 2 and 75 <= comfy.opened[1] <= 77
    assert 695 <= comfy.elapsed <= 710


@pytest.mark.parametrize("reopens", [True, False])
def test_a_lost_socket_that_brings_no_news_ends_after_half_an_hour(clock, reopens) -> None:
    events = [(5, node("2")), (60, step("2", 1, 20))]
    comfy = Comfy(clock, queue=[(0, RUNNING)], events=events, drops=[70], reopens=reopens)

    with pytest.raises(TimeoutError, match="the progress socket was lost"):
        wait(comfy)

    assert 1860 <= comfy.elapsed <= 1880
    assert comfy.stopped == [PROMPT]
    assert (len(comfy.opened) == 2) if reopens else (len(comfy.opened) > 50)


def test_a_slow_clip_whose_socket_is_lost_still_finishes(clock) -> None:
    """The longest whole prompt on record took 1,383 s."""

    events = [(5, node("2")), (60, step("2", 1, 30))]
    comfy = Comfy(
        clock, queue=[(0, RUNNING)], events=events, drops=[70], reopens=False, done_at=1400
    )

    assert wait(comfy) == DONE[PROMPT]
    assert comfy.stopped == []


@pytest.mark.parametrize("socket", [True, False])
def test_a_comfyui_that_says_nothing_at_all_ends_after_a_quarter_of_an_hour(clock, socket) -> None:
    comfy = Comfy(clock, queue=[(0, RUNNING)], silent=[(20, float("inf"))])

    with pytest.raises(TimeoutError, match="ComfyUI said nothing at all for 9"):
        wait(comfy, owned=False, socket=socket)

    assert 920 <= comfy.elapsed <= 970


def test_a_comfyui_too_busy_to_answer_is_not_given_up_on_while_it_reports_progress(clock) -> None:
    events = [(5, node("1"))] + [(at, node("5")) for at in range(600, 2000, 600)]
    comfy = Comfy(clock, queue=[(0, RUNNING)], events=events, silent=[(20, 2100)], done_at=2200)

    assert wait(comfy) == DONE[PROMPT]


def test_the_limit_follows_the_workflow_and_the_steps_seen() -> None:
    assert PromptStallWatch(1200).sampling_stall_seconds == 600
    assert PromptStallWatch(5400).sampling_stall_seconds == 1350
    assert [PromptStallWatch(limit).quiet_seconds for limit in (1200, 2400, 5400)] == [
        900,
        900,
        1350,
    ]
    assert [PromptStallWatch(limit).lost_socket_seconds for limit in (2400, 5400)] == [1800, 2700]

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


def test_a_socket_that_failed_to_open_is_tried_again_and_the_prompt_judged_as_usual(clock) -> None:
    events = [(50, node("2")), (60, step("2", 1, 20)), (100, step("2", 2, 20))]
    comfy = Comfy(clock, queue=[(0, RUNNING)], events=events, opens_at=3)

    with pytest.raises(TimeoutError, match="sampling stopped at step 2/20"):
        wait(comfy)

    assert len(comfy.opened) == 2 and comfy.opened[0] == 0 and 5 <= comfy.opened[1] <= 7
    assert 695 <= comfy.elapsed <= 710


def test_tries_to_open_the_socket_are_half_a_minute_apart(clock) -> None:
    comfy = Comfy(clock, queue=[(0, RUNNING)], opens_at=60, done_at=400)

    assert wait(comfy) == DONE[PROMPT]

    pauses = [b - a for a, b in zip(comfy.opened[1:], comfy.opened[2:], strict=False)]
    assert len(comfy.opened) == 4 and all(30 <= pause <= 32 for pause in pauses)


def test_a_socket_that_never_opens_ends_the_job_half_an_hour_after_the_prompt_started(
    clock,
) -> None:
    comfy = Comfy(clock, queue=[(0, PENDING), (400, RUNNING)], opens_at=float("inf"))

    with pytest.raises(TimeoutError, match="no live progress.*never opened"):
        wait(comfy)

    assert 2195 <= comfy.elapsed <= 2220  # 1,800 s, not counting the 400 s in the queue
    assert comfy.stopped == [PROMPT]


def test_without_a_socket_the_longest_prompt_on_record_still_finishes(clock) -> None:
    comfy = Comfy(clock, queue=[(0, RUNNING)], opens_at=float("inf"), done_at=1400)

    assert wait(comfy) == DONE[PROMPT]
    assert comfy.stopped == []


def test_the_full_limit_says_that_there_was_no_live_progress(clock) -> None:
    comfy = Comfy(clock, queue=[(0, RUNNING)], opens_at=float("inf"))

    with pytest.raises(TimeoutError, match="Timed out after 900 s.*no live progress"):
        wait(comfy, limit=900)


@pytest.mark.parametrize(("limit", "ends"), [(600, 480), (900, 720), (2400, 1800), (5400, 1800)])
def test_a_wait_behind_another_programs_prompt_ends_and_only_our_prompt_is_removed(
    clock, limit, ends
) -> None:
    shown: list[str] = []
    comfy = Comfy(clock, queue=[(0, BEHIND_ANOTHER)])

    with pytest.raises(TimeoutError, match="another program's prompt"):
        wait(comfy, limit=limit, report=lambda _seconds, phase=None: shown.append(phase.label))

    assert ends <= comfy.elapsed <= ends + 15
    assert comfy.deleted == [PROMPT] and comfy.stopped == []
    assert set(shown) == {"waiting for another program's job in ComfyUI"}


def test_the_wait_behind_another_program_is_logged_once(clock, caplog) -> None:
    comfy = Comfy(clock, queue=[(0, BEHIND_ANOTHER), (200, RUNNING)], done_at=300)

    with caplog.at_level("INFO", logger="src.video.comfy_stall"):
        assert wait(comfy) == DONE[PROMPT]

    assert len([r for r in caplog.records if "another program" in r.getMessage()]) == 1


def test_only_the_time_another_programs_prompt_runs_counts(clock) -> None:
    queue = [(0, BEHIND_ANOTHER), (1000, PENDING), (1900, BEHIND_ANOTHER), (2200, RUNNING)]
    comfy = Comfy(clock, queue=queue, done_at=2300)

    assert wait(comfy) == DONE[PROMPT]


def test_a_prompt_of_our_own_that_runs_first_is_not_another_program() -> None:
    def state(running: list[Any]) -> str:
        client = SimpleNamespace(get_queue=lambda: {**PENDING, "queue_running": [running]})
        return prompt_state(client, PROMPT, _queue_membership)

    mine = {"queue_running": [[0, "ours-earlier", {}, {}, []]], "queue_pending": []}
    earlier = SimpleNamespace(get_queue=lambda: mine)
    assert prompt_state(earlier, "ours-earlier", _queue_membership) == "running"

    assert state([0, "ours-earlier", {}, {}, []]) == "pending"
    # Left by an earlier run of the app: known by its client id.
    assert state([0, "unknown-id", {}, {"client_id": "stablenew-job-7"}, []]) == "pending"
    assert state([0, "unknown-id", {}, {"client_id": "x"}, []]) == "behind"
    assert state([0, "unknown-id"]) == "behind"


@pytest.mark.parametrize(("limit", "ends"), [(600, 480), (900, 720)])
def test_a_frozen_clip_with_a_short_limit_ends_before_that_limit(clock, limit, ends) -> None:
    comfy = Comfy(clock, queue=[(0, RUNNING)], events=[(5, node("4"))])

    with pytest.raises(TimeoutError, match="outside sampling .last seen: decoding"):
        wait(comfy, limit=limit)

    assert ends <= comfy.elapsed <= ends + 15


@pytest.mark.parametrize("limit", [600, 900])
def test_the_slowest_times_on_record_do_not_end_a_clip_with_a_short_limit(clock, limit) -> None:
    """First step 60 s, 45 s per step, decode 71 s; then the finishing nodes, which took 451 s together at most."""

    slow = [(5, node("2")), (65, step("2", 1, 4)), (110, step("2", 2, 4)), (155, step("2", 3, 4))]
    decoding = [*slow, (200, step("2", 4, 4)), (201, node("4"))]
    comfy = Comfy(clock, queue=[(0, RUNNING)], events=decoding, done_at=272)
    assert wait(comfy, limit=limit) == DONE[PROMPT]

    # All the finishing in one node without an event.
    comfy = Comfy(clock, queue=[(0, RUNNING)], events=[(5, node("5"))], done_at=456)
    assert wait(comfy, limit=limit) == DONE[PROMPT]
    assert comfy.stopped == []


def test_a_clips_clocks_use_at_most_their_share_of_a_limit_of_ten_minutes_or_more() -> None:
    assert CLIP_MOST_OF_LIMIT * 600 > 451
    watches = [clip_stall_watch(limit, None) for limit in (120, 600, 900, 2400)]
    assert [watch.quiet_seconds for watch in watches] == [120, 480, 720, 900]
    assert [watch.sampling_stall_seconds for watch in watches] == [120, 480, 600, 600]


def test_a_history_entry_without_a_status_yet_is_waited_on(clock) -> None:
    class NoStatusYet(Comfy):
        def get_history(self, prompt_id: str) -> dict[str, Any]:
            return super().get_history(prompt_id) or {PROMPT: {"prompt": []}}

    comfy = NoStatusYet(clock, queue=[(0, RUNNING)], done_at=100)

    assert wait(comfy) == DONE[PROMPT]
