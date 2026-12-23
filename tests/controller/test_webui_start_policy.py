"""Forge is left off at start when the next queued job does not need it (STARTUP-WEBUI-SKIP)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest

from src import main
from src.api.webui_model_lists import MAX_AGE_SECONDS, SavedModelLists
from src.controller import webui_start_policy as policy
from src.controller.app_controller import AppController
from src.controller.app_controller_services.dispatch_hold_status import format_dispatch_hold
from src.controller.webui_outage_coordinator import WebUIOutageCoordinator
from src.queue.job_queue import JobQueue
from tests.queue.test_comfy_forge_coldstart_handoff import comfy, forge, svd


@pytest.fixture
def lists(tmp_path: Path) -> SavedModelLists:
    saved = SavedModelLists(tmp_path / "lists.json", tmp_path)
    for key in policy.REQUIRED_SAVED_LISTS:
        saved.save(key, ["one"])
    return saved


def _queue(*jobs: Any) -> JobQueue:
    queue = JobQueue()
    for job in jobs:
        queue.submit(job)
    return queue


def _decide(queue: Any, lists: Any, /, **changes: Any) -> policy.StartDecision:
    options: dict[str, Any] = {
        "autostart_enabled": True,
        "handoff_armed": True,
        "queue": queue,
        "saved_lists": lists,
        "endpoint_present": lambda: False,
    }
    return policy.decide_webui_start(**{**options, **changes})


@pytest.mark.parametrize(
    ("jobs", "start"),
    [
        ([], False),
        ([comfy("C1")], False),
        ([svd("S1"), forge("F1")], False),
        ([forge("F1"), comfy("C1")], True),
    ],
)
def test_the_next_job_decides(jobs: list[Any], start: bool, lists: SavedModelLists) -> None:
    assert _decide(_queue(*jobs), lists).start is start


def test_the_startup_hold_does_not_hide_the_next_job(lists: SavedModelLists) -> None:
    queue = _queue(forge("F1"), comfy("C1"))
    queue.hold_webui_dispatch(reason="startup_unverified")
    assert _decide(queue, lists).reason == "next_job_needs_webui"


@pytest.mark.parametrize(("extra", "start"), [([], False), ([forge("F1")], True)])
def test_a_paused_queue_needs_forge_if_any_waiting_job_does(
    extra: list[Any], start: bool, lists: SavedModelLists
) -> None:
    queue = _queue(comfy("C1"), *extra)
    queue.pause()
    assert _decide(queue, lists).start is start


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"autostart_enabled": False}, "autostart_disabled"),
        ({"handoff_armed": False}, "no_launch_on_demand"),
        ({"endpoint_present": lambda: True}, "endpoint_in_use"),
        ({"queue": None}, "undecided"),
        ({"saved_lists": None}, "undecided"),
    ],
)
def test_todays_start_is_kept_when_it_cannot_be_left_out(
    changes: dict[str, Any], reason: str, lists: SavedModelLists
) -> None:
    assert _decide(_queue(), lists, **changes) == policy.StartDecision(True, reason)


def test_missing_or_old_saved_lists_start_forge(
    tmp_path: Path, lists: SavedModelLists, monkeypatch: pytest.MonkeyPatch
) -> None:
    nothing = SavedModelLists(tmp_path / "none.json", tmp_path)
    assert _decide(_queue(), nothing).reason == "saved_lists_missing_or_old"

    import time

    later = time.time() + MAX_AGE_SECONDS + 60
    monkeypatch.setattr("src.api.webui_model_lists.time.time", lambda: later)
    assert _decide(_queue(), lists).reason == "saved_lists_missing_or_old"
    for key in policy.REQUIRED_SAVED_LISTS:  # the same answer again makes the lists recent
        lists.save(key, ["one"])
    assert _decide(_queue(), lists).start is False


@pytest.mark.parametrize(("start", "launches"), [(True, 1), (False, 0)])
def test_the_application_start_follows_the_decision(
    start: bool, launches: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = mock.Mock()
    waited = mock.Mock()
    announced: list[Any] = []
    controller = mock.Mock()
    window = SimpleNamespace(app_controller=controller)
    config = {
        "process_config": SimpleNamespace(autostart_enabled=True, startup_timeout_seconds=1.0),
        "webui_base_url": "http://127.0.0.1:1",
    }
    monkeypatch.setattr(main, "_load_webui_config", lambda: config)
    monkeypatch.setattr(main, "arm_runtime_handoff", lambda _service: True)
    monkeypatch.setattr(
        main, "decide_webui_start", lambda **_kw: policy.StartDecision(start, "test")
    )
    monkeypatch.setattr(main, "active_owned_webui_process_manager", lambda: None)
    monkeypatch.setattr(main, "WebUIProcessManager", lambda _config: manager)
    monkeypatch.setattr(main, "wait_for_managed_startup", waited)
    monkeypatch.setattr(main, "_update_window_webui_manager", lambda _w, m: announced.append(m))
    monkeypatch.setattr(
        "src.utils.thread_registry.get_thread_registry",
        lambda: SimpleNamespace(spawn=lambda *, target, **_kw: target()),
    )

    main._async_bootstrap_webui(SimpleNamespace(after=lambda _ms, fn: fn()), None, window)

    assert announced == [manager]  # the Launch button and the handoff have a manager either way
    assert manager.start.call_count == waited.call_count == launches
    assert controller.on_webui_not_needed_at_start.call_count == 1 - launches
    assert controller._api_client.set_startup_probe_grace.call_count == launches


def test_the_controller_passes_the_news_on() -> None:
    app = mock.Mock()
    AppController.on_webui_not_needed_at_start(app)
    app.job_service.webui_outage.note_start_not_needed.assert_called_once_with()
    app._application_runtime_coordinator.on_webui_not_needed.assert_called_once_with()


def test_the_projection_says_off_only_while_it_is_true() -> None:
    process = SimpleNamespace(is_running=lambda: False, owns_process=False)
    coordinator = WebUIOutageCoordinator(_queue(), manager_getter=lambda: process)
    coordinator.enable_startup_gate()
    assert coordinator.snapshot()["start_not_needed"] is False

    coordinator.note_start_not_needed()
    shown = coordinator.snapshot()
    assert shown["start_not_needed"] is True
    assert "Forge is off because the next job does not need it" in shown["message"]

    process.is_running = lambda: True  # Launch was pressed
    assert coordinator.snapshot()["start_not_needed"] is False


def test_a_forge_job_behind_the_startup_hold_is_not_called_an_outage() -> None:
    summary = {"held_webui": 1, "eligible": 2, "hold": {"reason": "startup_unverified"}}
    assert "waiting for Forge" in format_dispatch_hold(summary)
    assert "outage" not in format_dispatch_hold(summary)
    assert "WebUI outage" in format_dispatch_hold({**summary, "hold": {"reason": "webui_x"}})
