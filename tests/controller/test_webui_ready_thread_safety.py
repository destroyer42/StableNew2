"""Regression: the WebUI ready path runs on the WebUI-Bootstrap worker and must not touch Tk there."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

from src.controller.app_controller import AppController
from src.gui.log_trace_panel_v2 import LogTracePanelV2


def _run_in_thread(fn: Any) -> None:
    box: list[BaseException] = []

    def _target() -> None:
        try:
            fn()
        except BaseException as exc:  # pragma: no cover - surfaced below
            box.append(exc)

    t = threading.Thread(target=_target, name="WebUI-Bootstrap")
    t.start()
    t.join(5)
    assert not box, box


def _controller(calls: list[tuple[str, str]], queued: list[Any]) -> AppController:
    ctrl = object.__new__(AppController)
    ctrl._ui_thread_id = threading.get_ident()
    ctrl._is_shutting_down = False
    panel = SimpleNamespace(
        schedule_refresh_soon=lambda: calls.append(("refresh", threading.current_thread().name))
    )
    ctrl.main_window = SimpleNamespace(log_trace_panel_v2=panel, run_in_main_thread=queued.append)
    ctrl._runtime_projection_coordinator = SimpleNamespace(
        append_operator_log=lambda text: calls.append(("log", threading.current_thread().name))
    )
    return ctrl


def test_append_log_from_worker_defers_tk_refresh_to_ui_thread() -> None:
    calls: list[tuple[str, str]] = []
    queued: list[Any] = []
    ctrl = _controller(calls, queued)

    _run_in_thread(lambda: ctrl._append_log("[webui] hello"))

    assert ("refresh", "WebUI-Bootstrap") not in calls
    assert len(queued) == 1
    queued[0]()  # the Tk thread drains it
    assert ("refresh", threading.current_thread().name) in calls


def test_on_webui_ready_from_worker_runs_body_on_ui_thread() -> None:
    queued: list[Any] = []
    ctrl = _controller([], queued)
    ran: list[str] = []
    ctrl._on_webui_ready_on_ui_thread = lambda: ran.append(threading.current_thread().name)  # type: ignore[method-assign]

    _run_in_thread(ctrl.on_webui_ready)

    assert ran == []
    assert len(queued) == 1
    queued[0]()
    assert ran == [threading.current_thread().name]


def test_on_webui_ready_on_ui_thread_runs_inline() -> None:
    ctrl = _controller([], [])
    ran: list[int] = []
    ctrl._on_webui_ready_on_ui_thread = lambda: ran.append(1)  # type: ignore[method-assign]
    ctrl.on_webui_ready()
    assert ran == [1]


def test_trace_panel_schedule_refresh_soon_ignores_worker_threads() -> None:
    panel = object.__new__(LogTracePanelV2)
    panel._deferred_refresh_id = None
    afters: list[Any] = []
    panel.after = lambda *a, **k: afters.append(a) or "id"  # type: ignore[method-assign]

    _run_in_thread(panel.schedule_refresh_soon)
    assert afters == []
    assert panel._deferred_refresh_id is None

    panel.schedule_refresh_soon()  # main thread still schedules
    assert len(afters) == 1
