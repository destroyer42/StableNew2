"""A status poll that gets no answer does not fail a video job (owner rule 2026-11-28: a job fails only on a real failure).

The real ``_wait_for_history_entry`` runs against a scripted Comfy client on a fake clock: a read timeout or dropped
connection on ``GET /history/<id>`` is retried with a short backoff until the job's own history timeout; only that
timeout, an execution error ComfyUI reports, or the owned ComfyUI process exiting fails the job.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

import pytest

from src.api.http_transport import DefiniteRefusal, DispatchOutcomeUnknown
from src.video import ComfyWorkflowVideoBackend
from src.video.comfy_workflow_backend import _HISTORY_POLL_BACKOFF_S, HistoryPollRetry

PROMPT_ID = "prompt-1"
DONE = {
    PROMPT_ID: {
        "outputs": {"9": {"videos": [{"filename": "clip.mp4"}]}},
        "status": {"completed": True},
    }
}
FAILED = {
    PROMPT_ID: {
        "outputs": {},
        "status": {
            "status_str": "error",
            "completed": False,
            "messages": [
                [
                    "execution_error",
                    {
                        "exception_type": "OutOfMemoryError",
                        "exception_message": "CUDA out of memory",
                    },
                ]
            ],
        },
    }
}


def _read_timeout() -> DispatchOutcomeUnknown:
    return DispatchOutcomeUnknown(
        "GET /history/prompt-1: no response before the read timeout; the server may have acted on it",
        method="GET",
        path="/history/prompt-1",
    )


class _Clock:
    def __init__(self) -> None:
        self.elapsed = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return 5_000.0 + self.elapsed

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.elapsed += seconds


class _Comfy:
    """``script`` items are returned (a mapping) or raised (an exception) in order; the last one repeats.

    Each unanswered poll costs the client's 10 s read timeout on the fake clock."""

    def __init__(self, clock: _Clock, script: list[Any]) -> None:
        self.clock = clock
        self.script = list(script)
        self.history_calls = 0

    def get_history(self, prompt_id: str | None = None, **_kwargs: Any) -> dict[str, Any]:
        self.history_calls += 1
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, BaseException):
            self.clock.elapsed += 10.0
            raise item
        return item

    def get_queue(self, **_kwargs: Any) -> dict[str, Any]:
        return {"queue_running": [[0, PROMPT_ID, {}, {}, []]], "queue_pending": []}


class _Manager:
    def __init__(self, *, owns: bool, running: bool) -> None:
        self.owns_process = owns
        self.running = running

    def is_running(self) -> bool:
        return self.running


@pytest.fixture
def clock(monkeypatch) -> _Clock:
    fake = _Clock()
    monkeypatch.setattr(
        "src.video.comfy_workflow_backend.time",
        SimpleNamespace(monotonic=fake.monotonic, sleep=fake.sleep),
    )
    return fake


def _wait(comfy: _Comfy, *, timeout: float = 2400.0, manager: Any = None) -> dict[str, Any]:
    backend = ComfyWorkflowVideoBackend(
        history_poll_interval=1.0, process_manager=manager or _Manager(owns=True, running=True)
    )
    return backend._wait_for_history_entry(comfy, prompt_id=PROMPT_ID, timeout=timeout)


def test_a_poll_that_times_out_twice_then_answers_completes_the_job(clock: _Clock, caplog) -> None:
    comfy = _Comfy(clock, [_read_timeout(), _read_timeout(), DONE])

    with caplog.at_level(logging.WARNING, logger="src.video.comfy_workflow_backend"):
        entry = _wait(comfy)

    assert entry == DONE[PROMPT_ID]
    assert comfy.history_calls == 3
    assert clock.sleeps == list(_HISTORY_POLL_BACKOFF_S[:2])  # short backoff, then the answer
    retries = [r for r in caplog.records if "got no answer" in r.getMessage()]
    assert len(retries) == 1  # the second retry fell inside the same minute


def test_a_dropped_connection_on_a_poll_is_retried_like_a_read_timeout(clock: _Clock) -> None:
    dropped = DispatchOutcomeUnknown(
        "GET /history/prompt-1: the connection dropped after the request was sent", method="GET"
    )
    comfy = _Comfy(clock, [dropped, DONE])

    assert _wait(comfy) == DONE[PROMPT_ID]


def test_a_poll_that_keeps_timing_out_fails_at_the_overall_timeout_with_a_clear_message(
    clock: _Clock, caplog
) -> None:
    comfy = _Comfy(clock, [_read_timeout()])

    with caplog.at_level(logging.WARNING, logger="src.video.comfy_workflow_backend"):
        with pytest.raises(TimeoutError) as caught:
            _wait(comfy, timeout=500.0)  # from 600 s on, ``comfy_stall`` ends it sooner

    message = str(caught.value)
    assert "Timed out after 500 s" in message and PROMPT_ID in message
    assert "status poll(s) got no answer" in message and "read timeout" in message
    assert 500.0 <= clock.elapsed < 500.0 + 10.0 + max(_HISTORY_POLL_BACKOFF_S)
    assert comfy.history_calls > 10
    retries = [r for r in caplog.records if "got no answer" in r.getMessage()]
    assert 1 <= len(retries) <= 11  # at most once a minute over eight minutes


def test_a_comfy_execution_error_still_fails_at_once(clock: _Clock) -> None:
    comfy = _Comfy(clock, [FAILED])

    with pytest.raises(RuntimeError, match="CUDA out of memory"):
        _wait(comfy)

    assert comfy.history_calls == 1 and clock.sleeps == []


def test_an_execution_error_after_unanswered_polls_still_fails_at_once(clock: _Clock) -> None:
    comfy = _Comfy(clock, [_read_timeout(), FAILED])

    with pytest.raises(RuntimeError, match="OutOfMemoryError"):
        _wait(comfy)

    assert comfy.history_calls == 2


def test_the_owned_comfy_process_exiting_fails_the_job_without_waiting_for_the_timeout(
    clock: _Clock,
) -> None:
    comfy = _Comfy(clock, [_read_timeout()])

    with pytest.raises(RuntimeError, match="ComfyUI exited"):
        _wait(comfy, manager=_Manager(owns=True, running=False))

    assert comfy.history_calls == 1


def test_an_external_comfy_is_retried_since_its_process_is_not_ours_to_judge(clock: _Clock) -> None:
    comfy = _Comfy(clock, [_read_timeout(), DONE])

    assert _wait(comfy, manager=_Manager(owns=False, running=False)) == DONE[PROMPT_ID]


def test_a_definite_refusal_is_not_retried(clock: _Clock) -> None:
    comfy = _Comfy(clock, [DefiniteRefusal("GET /history/prompt-1: HTTP 500", status_code=500)])

    with pytest.raises(DefiniteRefusal):
        _wait(comfy)

    assert comfy.history_calls == 1


def test_retry_logging_is_throttled_to_once_a_minute(caplog) -> None:
    retry = HistoryPollRetry("Comfy workflow", PROMPT_ID)
    with caplog.at_level(logging.WARNING, logger="src.video.comfy_workflow_backend"):
        delays = [retry.record(_read_timeout(), float(second)) for second in range(0, 180, 10)]

    assert len(caplog.records) == 3  # at 0, 60 and 120 s
    assert delays[:4] == list(_HISTORY_POLL_BACKOFF_S) and set(delays[4:]) == {
        _HISTORY_POLL_BACKOFF_S[-1]
    }
    retry.answered()
    assert retry.record(_read_timeout(), 200.0) == _HISTORY_POLL_BACKOFF_S[0]
