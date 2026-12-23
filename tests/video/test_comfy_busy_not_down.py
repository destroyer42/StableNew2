"""COMFY-BUSY-NOT-DOWN: a ComfyUI that is busy is asked again; a dead or frozen one still fails at once."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
import requests

from src.api.http_transport import DispatchOutcomeUnknown, EndpointUnavailable
from src.controller.runtime_state import CancellationError, CancelToken
from src.services.runtime_warm_hold import RuntimeWarmHold
from src.video import comfy_healthcheck, comfy_process_manager
from src.video.comfy_healthcheck import BUSY_ANSWER_MAX_SECONDS, read_system_stats
from src.video.comfy_process_manager import ComfyProcessConfig, ComfyProcessManager

BUSY = DispatchOutcomeUnknown("GET /system_stats: no response before the read timeout")


class _Clock:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 100.0
        monkeypatch.setattr(
            comfy_healthcheck,
            "time",
            SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep),
        )

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class _Client:
    """Each request takes 5 s and raises the scripted failure; the last entry repeats."""

    def __init__(self, clock: _Clock, *answers: Any) -> None:
        self.clock, self.answers, self.calls = clock, list(answers), 0

    def get_system_stats(self) -> dict[str, Any]:
        self.calls += 1
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            self.clock.now += 5.0
            raise answer
        return answer


def _working() -> Any:
    steps: Iterator[int] = iter(range(10_000))
    return SimpleNamespace(work_counters=lambda: (next(steps), 0, 0))


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    return _Clock(monkeypatch)


def test_a_busy_owned_server_is_asked_again(clock: _Clock) -> None:
    client = _Client(clock, BUSY, BUSY, {"system": {}})
    assert read_system_stats(client, _working()) == {"system": {}}
    assert client.calls == 3


@pytest.mark.parametrize(
    ("failure", "manager"),
    [
        pytest.param(BUSY, SimpleNamespace(work_counters=lambda: (7, 1, 1)), id="frozen"),
        pytest.param(BUSY, SimpleNamespace(work_counters=lambda: None), id="exited"),
        pytest.param(BUSY, None, id="not-owned"),
        pytest.param(EndpointUnavailable("refused"), _working(), id="refused"),
    ],
)
def test_a_dead_or_frozen_server_fails_on_the_first_request(
    clock: _Clock, failure: Exception, manager: Any
) -> None:
    client = _Client(clock, failure)
    with pytest.raises(type(failure)):
        read_system_stats(client, manager)
    assert client.calls == 1


def test_a_server_that_works_but_never_answers_ends_at_the_limit(clock: _Clock) -> None:
    started = clock.now
    with pytest.raises(DispatchOutcomeUnknown):
        read_system_stats(_Client(clock, BUSY), _working())
    assert BUSY_ANSWER_MAX_SECONDS <= clock.now - started <= BUSY_ANSWER_MAX_SECONDS + 6.0


def test_cancel_ends_the_wait_for_a_busy_server(clock: _Clock) -> None:
    token = CancelToken()
    token.cancel()
    client = _Client(clock, BUSY)
    with pytest.raises(CancellationError):
        read_system_stats(client, _working(), cancel_token=token)
    assert client.calls == 1


# -- the warm claim's look at the serving process -----------------------------------------------------------------


class _Managed:
    contained = True
    pid = 4242
    process = SimpleNamespace(pid=4242, poll=lambda: None)

    def is_running(self) -> bool:
        return True


def _serving(monkeypatch: pytest.MonkeyPatch, answer: Any) -> tuple[ComfyProcessManager, list[str]]:
    manager = ComfyProcessManager(
        ComfyProcessConfig(command=("python", "main.py"), base_url="http://127.0.0.1:8188")
    )
    manager._managed = _Managed()  # type: ignore[assignment]
    monkeypatch.setattr(comfy_process_manager, "listener_identity", lambda *a, **k: "700:111")
    asked: list[str] = []

    def get(url: str, *, timeout: float) -> Any:
        asked.append(url)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(comfy_healthcheck.requests, "get", get)
    return manager, asked


def _response(status: int, payload: Any) -> Any:
    return SimpleNamespace(status_code=status, json=lambda: payload)


def test_a_busy_held_server_keeps_its_identity_and_the_claim_stays_warm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager, _asked = _serving(monkeypatch, requests.exceptions.ReadTimeout("busy"))
    slot = RuntimeWarmHold(
        spawn=lambda **kwargs: None,
        shutdown_requested=lambda: False,
        add_shutdown_listener=lambda listener: None,
        identity_reader=lambda runtime: manager.serving_identity(),
    )
    slot.hold(
        runtime="comfy", key=("w", "1"), pid=4242, seconds=60, release=dict, identity="700:111"
    )
    assert slot.claim(runtime="comfy", key=("w", "1"), current_pid=lambda: 4242).warm


def test_the_identity_never_needs_the_slow_node_list(monkeypatch: pytest.MonkeyPatch) -> None:
    manager, asked = _serving(monkeypatch, _response(200, {"system": {}}))
    assert manager.serving_identity() == "700:111"
    assert asked == ["http://127.0.0.1:8188/system_stats"]


@pytest.mark.parametrize(
    "answer",
    [requests.exceptions.ConnectionError("refused"), _response(500, {}), _response(200, [])],
)
def test_a_server_that_is_gone_or_broken_has_no_identity(
    monkeypatch: pytest.MonkeyPatch, answer: Any
) -> None:
    manager, _asked = _serving(monkeypatch, answer)
    assert manager.serving_identity() is None


def test_work_counters_need_a_live_owned_process(monkeypatch: pytest.MonkeyPatch) -> None:
    manager, _asked = _serving(monkeypatch, _response(200, {}))
    manager._observe_activity = lambda pid: (pid, 0, 0)  # type: ignore[method-assign]
    assert manager.work_counters() == (4242, 0, 0)
    manager._managed = None
    assert manager.work_counters() is None
