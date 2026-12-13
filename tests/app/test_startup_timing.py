"""The two startup timing lines, and that main() asks for them."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import src.main as main_module
from src.utils.startup_timing import log_startup_timings


class _Root:
    def __init__(self) -> None:
        self.bound: dict[str, object] = {}
        self.idle: list[object] = []

    def bind(self, sequence: str, callback, add: str | None = None) -> None:
        assert add == "+"
        self.bound[sequence] = callback

    def after_idle(self, callback) -> None:
        self.idle.append(callback)


def test_both_timing_lines_are_written_once(caplog) -> None:
    root = _Root()
    log_startup_timings(root)
    on_map = root.bound["<Map>"]

    with caplog.at_level(logging.INFO, logger="src.utils.startup_timing"):
        on_map(SimpleNamespace(widget=object()))  # a child's <Map> is not the window
        assert caplog.messages == []
        on_map(SimpleNamespace(widget=root))
        on_map(SimpleNamespace(widget=root))  # restored from minimised
        for callback in root.idle:
            callback()

    shown, idle = caplog.messages
    assert shown.startswith("Startup timing: window shown after ")
    assert idle.startswith("Startup timing: first idle after ")
    assert 0 <= int(shown.split()[-2]) <= int(idle.split()[-2])


def test_main_asks_for_the_startup_timings(monkeypatch) -> None:
    root = object()
    asked: list[object] = []

    class _Stop(Exception):
        pass

    def _stop(timed_root) -> None:
        asked.append(timed_root)
        raise _Stop

    class _Lock:
        def acquire(self) -> bool:
            return True

        def release(self) -> None:
            return None

    monkeypatch.setattr(main_module, "setup_logging", lambda *a, **k: None)
    monkeypatch.setattr(main_module, "SingleInstanceLock", _Lock)
    monkeypatch.setattr(main_module, "_install_image_family_lookups", lambda: None)
    monkeypatch.setattr(main_module.atexit, "register", lambda *a, **k: None)
    monkeypatch.setattr(main_module, "tk", SimpleNamespace(Tk=lambda: root))
    monkeypatch.setattr(main_module, "build_v2_app", lambda **_k: (root, None, None, None))
    monkeypatch.setattr(main_module, "log_startup_timings", _stop)

    try:
        main_module.main()
    except _Stop:
        pass

    assert asked == [root]
