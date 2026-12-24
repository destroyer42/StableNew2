from __future__ import annotations

import sys
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import Mock

import src.main as main_module
from src.config.app_config import get_jsonl_log_config
from src.gui import live_update_dialog, review_gateway_dialog, site_connection_dialog
from src.gui.startup_scheduler import StartupScheduler
from src.utils import start_outside_job


class _FakeRoot:
    def __init__(self) -> None:
        self.after_calls: list[tuple[int, object]] = []
        self.bound: dict[str, Callable[[object], object]] = {}

    def after(self, delay_ms: int, callback) -> None:
        self.after_calls.append((int(delay_ms), callback))

    def after_idle(self, callback) -> None:
        self.after_calls.append((0, callback))

    def after_cancel(self, _ident) -> None:
        return None

    def bind(self, sequence, callback, **_kwargs) -> None:
        self.bound[sequence] = callback

    def mainloop(self) -> None:
        return None


class _FakeWindow:
    def __init__(self) -> None:
        self.exit_handler = None
        self.header_zone = object()

    def set_graceful_exit_handler(self, handler) -> None:
        self.exit_handler = handler

    def schedule_auto_exit(self, _seconds: float) -> None:
        return None


class _FakeSingleInstanceLock:
    def __init__(self) -> None:
        self._acquired = False

    def acquire(self) -> bool:
        self._acquired = True
        return True

    def release(self) -> None:
        self._acquired = False

    def is_acquired(self) -> bool:
        return self._acquired


def test_main_bootstraps_live_app_in_threaded_mode(monkeypatch) -> None:
    fake_root = _FakeRoot()
    fake_window = _FakeWindow()
    fake_controller = object()
    captured: dict[str, object] = {}
    emergency_callbacks = []
    install_site_control = Mock()
    install_gateway_control = Mock()

    monkeypatch.setattr(main_module, "tk", SimpleNamespace(Tk=lambda: fake_root))
    monkeypatch.setattr(main_module, "messagebox", None)
    monkeypatch.setattr(main_module, "setup_logging", lambda *args, **kwargs: None)
    monkeypatch.setattr(main_module, "SingleInstanceLock", _FakeSingleInstanceLock)
    monkeypatch.setattr(main_module, "_register_emergency_cleanup", lambda _window: None)
    monkeypatch.setattr(main_module, "_async_bootstrap_webui", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(main_module, "graceful_exit", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        main_module.atexit,
        "register",
        lambda callback, **kw: emergency_callbacks.append((callback, kw)),
    )
    monkeypatch.setattr(
        site_connection_dialog, "install_site_connection_control", install_site_control
    )
    monkeypatch.setattr(
        review_gateway_dialog, "install_review_gateway_control", install_gateway_control
    )
    install_live_update = Mock()
    monkeypatch.setattr(live_update_dialog, "install_live_update_control", install_live_update)

    def _fake_build_v2_app(**kwargs):
        captured.update(kwargs)
        return fake_root, object(), fake_controller, fake_window

    monkeypatch.setattr(main_module, "build_v2_app", _fake_build_v2_app)
    monkeypatch.delenv("STABLENEW_AUTO_EXIT_SECONDS", raising=False)

    monkeypatch.setattr(start_outside_job, "_route_logged", False)
    steps: dict[str, object] = {}
    monkeypatch.setattr(
        StartupScheduler, "add", lambda _self, name, step: steps.update({name: step})
    )

    main_module.main()

    # START-ROUTE-LOG: in the file log although the controller, which also attaches it, was never built.
    log_text = get_jsonl_log_config().path.read_text(encoding="utf-8")
    assert log_text.count("Start route: ") == 1
    assert captured["threaded"] is True
    assert captured["root"] is fake_root
    lock_cleanup, comfy_cleanup, persistence_cleanup = emergency_callbacks
    assert lock_cleanup[0].__self__.__class__ is _FakeSingleInstanceLock
    assert comfy_cleanup == (main_module._emergency_comfy_cleanup, {})
    assert persistence_cleanup[0].__name__ == "shutdown_persistence_worker"
    assert persistence_cleanup[1] == {"timeout": None}
    if sys.platform == "win32":
        install_site_control.assert_called_once_with(
            fake_root, fake_controller, fake_window.header_zone, deferred=True
        )
        # SITE-OFF-DEFAULT: the app start neither schedules nor starts the Site; the gateway keeps its place.
        site = install_site_control.return_value
        assert list(steps) == ["gateway-publish", "gpu-telemetry"]
        assert steps["gateway-publish"] is install_gateway_control.return_value.start
        site.start_default.assert_not_called()
        site.open.assert_not_called()
        site.shutdown.assert_called_once_with()
        fake_root.bound["<<OpenOperatorSite>>"](None)
        site.open.assert_called_once_with()
        install_gateway_control.assert_called_once_with(
            fake_root, fake_controller, fake_window.header_zone, deferred=True
        )
        install_gateway_control.return_value.shutdown.assert_called_once_with()
        install_live_update.assert_called_once_with(fake_root, fake_controller, fake_window)
        install_live_update.return_value.shutdown.assert_called_once_with()
    else:
        install_site_control.assert_not_called()
        install_gateway_control.assert_not_called()
        install_live_update.assert_not_called()
