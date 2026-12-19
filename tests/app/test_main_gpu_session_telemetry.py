from __future__ import annotations

from types import SimpleNamespace

import src.main as main_module
from src.gui import live_update_dialog, review_gateway_dialog, site_connection_dialog


class _LoopRoot:
    def __init__(self, events: list[str]) -> None:
        self._events = events
        self._idle: list = []
        self._later: list = []

    def after(self, _delay_ms: int, callback) -> str:
        self._later.append(callback)
        return "timer"

    def after_idle(self, callback) -> None:
        self._idle.append(callback)

    def after_cancel(self, _ident) -> None:
        return None

    def bind(self, *_args, **_kwargs) -> None:
        return None

    def mainloop(self) -> None:
        self._events.append("mainloop")
        # AUDIT-23B: the recorder starts from the startup scheduler once the window is idle, not before the loop.
        for callback in self._idle:
            callback()
        for _ in range(
            20
        ):  # other timers re-arm themselves forever; the scheduler needs only a few rounds
            if not self._later:
                break
            self._later.pop(0)()


class _FakeWindow:
    header_zone = object()

    def set_graceful_exit_handler(self, _handler) -> None:
        return None

    def schedule_auto_exit(self, _seconds: float) -> None:
        return None


class _FakeSingleInstanceLock:
    def acquire(self) -> bool:
        return True

    def release(self) -> None:
        return None

    def is_acquired(self) -> bool:
        return False


def test_main_starts_the_gpu_session_recorder_from_the_startup_scheduler_and_stops_it_after(
    monkeypatch,
) -> None:
    events: list[str] = []
    root = _LoopRoot(events)

    monkeypatch.setattr(main_module, "tk", SimpleNamespace(Tk=lambda: root))
    monkeypatch.setattr(main_module, "messagebox", None)
    monkeypatch.setattr(main_module, "setup_logging", lambda *args, **kwargs: None)
    monkeypatch.setattr(main_module, "SingleInstanceLock", _FakeSingleInstanceLock)
    monkeypatch.setattr(main_module, "_register_emergency_cleanup", lambda _window: None)
    monkeypatch.setattr(main_module, "_async_bootstrap_webui", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        main_module,
        "graceful_exit",
        lambda *args, **kwargs: events.append(f"exit:{kwargs['reason']}"),
    )
    monkeypatch.setattr(
        site_connection_dialog,
        "install_site_connection_control",
        lambda _root, _controller, _header, **_kw: None,
    )
    monkeypatch.setattr(
        review_gateway_dialog,
        "install_review_gateway_control",
        lambda _root, _controller, _header, **_kw: None,
    )
    monkeypatch.setattr(
        live_update_dialog,
        "install_live_update_control",
        lambda _root, _controller, _window: None,
    )
    monkeypatch.setattr(
        main_module, "build_v2_app", lambda **_kwargs: (root, object(), object(), _FakeWindow())
    )
    monkeypatch.setattr(
        main_module, "start_gpu_session_telemetry_in_background", lambda: events.append("start")
    )
    main_module.main()

    assert events == ["mainloop", "start", "exit:mainloop-exit"]
