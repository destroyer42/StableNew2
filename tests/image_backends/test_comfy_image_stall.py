"""COMFY-STALL-LEFT: a stuck ComfyUI picture ends by itself, for the same reasons as a clip (``src/video/comfy_stall.py``).

The real queue-and-wait step runs on a fake clock against a scripted ComfyUI.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from src.api.http_transport import DispatchOutcomeUnknown
from src.image_backends.comfy_image_backend import ComfyImageBackend, ComfyImageExecutionError
from tests.helpers.comfy_image_fakes import FakeManager, FakeTransition, Pipeline, history_done

PROMPT = "prompt-1"
GRAPH = {
    "1": {"class_type": "UNETLoader", "inputs": {}},
    "2": {"class_type": "KSampler", "inputs": {"steps": 20}},
    "3": {"class_type": "VAEDecode", "inputs": {}},
}
NEVER = float("inf")


def event(kind: str, **data: Any) -> str:
    return json.dumps({"type": kind, "data": {"prompt_id": PROMPT, **data}})


class Comfy:
    """``events`` are (seconds, message); the picture is there at ``done_at``."""

    def __init__(
        self, *, events=(), done_at=NEVER, state="running", silent_from=NEVER, opens=True
    ) -> None:
        self.now = 0.0
        self.events, self.done_at = list(events), done_at
        self.state, self.silent_from = state, silent_from
        self.opens = opens
        self.calls: list[str] = []

    def sleep(self, seconds: float) -> None:
        self.now += max(seconds, 0.1)

    def open_progress_socket(self, client_id: str) -> Any:
        self.calls.append(f"open {client_id}")
        return self if self.opens else None

    def read_messages(self) -> list[str]:
        due = [text for at, text in self.events if at <= self.now]
        self.events = [item for item in self.events if item[0] > self.now]
        return due

    def close(self) -> None:
        self.calls.append("close")

    def queue_prompt(self, _payload: Any) -> dict[str, Any]:
        self.calls.append("queue")
        return {"prompt_id": PROMPT}

    def get_history(self, _prompt_id: str) -> dict[str, Any]:
        if self.now >= self.silent_from:
            self.now += 10.0
            raise DispatchOutcomeUnknown("no answer", method="GET", path="/history")
        return history_done(PROMPT) if self.now >= self.done_at else {}

    def get_queue(self) -> dict[str, Any]:
        entry = [[0, PROMPT, {}, {}, []]]
        other = [[0, "someone-elses", {}, {"client_id": "x"}, []]]
        return {
            "queue_running": {"running": entry, "behind": other}.get(self.state, []),
            "queue_pending": entry if self.state in ("pending", "behind") else [],
        }

    def interrupt(self, prompt_id: str) -> None:
        self.calls.append(f"interrupt {prompt_id}")

    def delete_from_queue(self, prompt_ids: list[str]) -> None:
        self.calls.append(f"delete {prompt_ids[0]}")


def run(comfy: Comfy, *, limit: float = 900.0, pipeline: Any = None) -> tuple[str, dict[str, Any]]:
    backend = ComfyImageBackend(
        transition=FakeTransition(),
        process_manager=FakeManager(),
        client_factory=lambda base_url: comfy,
        clock=lambda: comfy.now,
        sleep=comfy.sleep,
        poll_seconds=1.0,
    )
    profile = SimpleNamespace(
        display_name="Test model", resources=SimpleNamespace(history_timeout_seconds=limit)
    )
    request = SimpleNamespace(job_id="job-1", cancel_token=None)
    payload = {"prompt": GRAPH, "client_id": "stablenew-job-1"}
    return backend._run_prompt(pipeline or Pipeline(), request, comfy, payload, profile)


def failure(comfy: Comfy, **options: Any) -> str:
    with pytest.raises(ComfyImageExecutionError) as caught:
        run(comfy, **options)
    assert caught.value.code == "timeout"
    return str(caught.value)


def test_the_socket_is_open_before_the_prompt_is_queued_and_closed_after_it() -> None:
    comfy = Comfy(done_at=5)

    prompt_id, entry = run(comfy)

    assert prompt_id == PROMPT and entry["outputs"]
    assert comfy.calls == ["open stablenew-job-1", "queue", "close"]


@pytest.mark.parametrize(("limit", "ends"), [(600.0, 300), (900.0, 450)])
def test_a_freeze_outside_sampling_ends_at_half_the_limit_and_is_stopped(limit, ends) -> None:
    comfy = Comfy(events=[(2, event("executing", node="3"))])

    message = failure(comfy, limit=limit)

    assert "outside sampling (last seen: decoding)" in message
    assert ends <= comfy.now <= ends + 10
    assert f"interrupt {PROMPT}" in comfy.calls


def test_a_frozen_sampler_ends_and_names_its_step() -> None:
    step = event("progress", node="2", value=3, max=20)
    comfy = Comfy(events=[(2, event("executing", node="2")), (9, step)])

    assert "sampling stopped at step 3/20" in failure(comfy)
    assert comfy.now <= 470


def test_a_silent_comfyui_ends_at_half_the_limit() -> None:
    comfy = Comfy(silent_from=0)

    assert "ComfyUI said nothing at all" in failure(comfy)
    assert 450 <= comfy.now <= 490


def test_a_vanished_prompt_ends_after_a_minute() -> None:
    comfy = Comfy(state="gone")

    assert "neither its queue nor its history" in failure(comfy)
    assert 60 <= comfy.now <= 70


def test_a_picture_that_waits_its_turn_leaves_the_queue_at_the_full_limit() -> None:
    comfy = Comfy(state="pending")

    message = failure(comfy)

    assert "took longer than 900 s" in message and "still waiting in ComfyUI's queue" in message
    assert f"delete {PROMPT}" in comfy.calls


def test_a_slow_load_and_a_slow_decode_are_not_ended() -> None:
    events = [
        (2, event("executing", node="1")),
        (400, event("executing", node="2")),  # over six minutes to read the model
        (440, event("progress", node="2", value=20, max=20)),
        (445, event("executing", node="3")),
    ]
    comfy = Comfy(events=events, done_at=850)

    assert run(comfy)[0] == PROMPT


def test_a_picture_without_live_progress_says_so_at_the_full_limit() -> None:
    comfy = Comfy(opens=False)

    message = failure(comfy)

    assert "took longer than 900 s" in message and "no live progress" in message
    assert len([call for call in comfy.calls if call.startswith("open")]) > 5


def test_a_picture_behind_another_programs_prompt_says_so_and_leaves_the_queue() -> None:
    shown: list[dict[str, Any]] = []
    comfy = Comfy(state="behind")

    message = failure(comfy, pipeline=SimpleNamespace(_emit_status_update=shown.append))

    assert "another program's prompt" in message and 450 <= comfy.now <= 465
    assert f"delete {PROMPT}" in comfy.calls and f"interrupt {PROMPT}" not in comfy.calls
    words = "Test model: waiting for another program's job in ComfyUI ("
    assert shown and all(status["stage_detail"].startswith(words) for status in shown)
    assert len(shown) < 60  # every ten seconds, not at every poll
    assert shown[-1]["job_id"] == "job-1" and shown[-1]["current_stage"] == "txt2img"
