"""DIFFUSERS-WAIT-COMFY-CLOSE: a diffusers job waits for a foreign keep-warm ComfyUI to close (fakes only, no ports)."""

from __future__ import annotations

from types import SimpleNamespace

from src.services.runtime_transition_service import (
    RUNTIME_DIFFUSERS,
    RuntimeTransitionCoordinator,
    RuntimeTransitionStatus,
)


class _Comfy:
    def __init__(self, *, running=False, owns=False):
        self.running = running
        self.owns_process = owns
        self.stops = 0

    def is_running(self):
        return self.running

    def stop(self, **_kwargs):
        self.stops += 1
        self.running = False


def _coordinator(comfy, *, live, ended=None):
    return RuntimeTransitionCoordinator(
        webui_manager_getter=lambda: None,
        comfy_manager_getter=lambda: comfy,
        svd_service_factory=lambda: SimpleNamespace(clear_model_cache=lambda: None),
        webui_endpoint_present=lambda: False,
        comfy_endpoint_present=lambda: live(),
        warm_hold_ender=(lambda reason: ended.append(reason))
        if ended is not None
        else (lambda _r: None),
    )


class _Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def test_owned_keep_warm_comfy_is_closed_and_the_job_proceeds():
    comfy = _Comfy(running=True, owns=True)
    ended: list[str] = []
    result = _coordinator(comfy, live=lambda: comfy.running, ended=ended).prepare_for(
        RUNTIME_DIFFUSERS
    )
    assert result.ready
    assert comfy.stops == 1
    assert ended and "diffusers" in ended[0]


def test_foreign_endpoint_is_refused_with_the_unchanged_text():
    result = _coordinator(_Comfy(), live=lambda: True).prepare_for(RUNTIME_DIFFUSERS)
    assert result.status is RuntimeTransitionStatus.ACTION_REQUIRED
    assert "live or occupied without StableNew ownership" in result.blockers[0]
    clock = _Clock()
    again = _coordinator(_Comfy(), live=lambda: True).prepare_for_waiting(
        RUNTIME_DIFFUSERS, wait_seconds=0, clock=clock, sleep=clock.sleep
    )
    assert again.blockers == result.blockers and clock.now == 0.0


def test_waiting_ends_when_the_foreign_comfy_closes():
    clock = _Clock()
    coordinator = _coordinator(_Comfy(), live=lambda: clock.now < 120)
    result = coordinator.prepare_for_waiting(
        RUNTIME_DIFFUSERS, wait_seconds=600, poll_seconds=30, clock=clock, sleep=clock.sleep
    )
    assert result.ready
    assert clock.now == 120


def test_timeout_fails_with_clear_text_and_never_stops_the_foreign_process():
    clock = _Clock()
    comfy = _Comfy(running=True, owns=False)
    coordinator = _coordinator(comfy, live=lambda: True)
    result = coordinator.prepare_for_waiting(
        RUNTIME_DIFFUSERS, wait_seconds=90, poll_seconds=30, clock=clock, sleep=clock.sleep
    )
    assert result.status is RuntimeTransitionStatus.ACTION_REQUIRED
    assert "without StableNew ownership" in result.blockers[0] or "external" in result.blockers[0]
    assert "waited 90 s" in result.blockers[-1]
    assert comfy.stops == 0
