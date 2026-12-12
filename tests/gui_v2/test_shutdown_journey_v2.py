from __future__ import annotations

import tkinter as tk

import pytest

from src.app_factory import build_v2_app
from tests.helpers.process_state import reset_process_global_runtime_state


@pytest.mark.gui
def test_shutdown_journey_calls_controller_once_per_close() -> None:
    real_shutdowns = []
    try:
        for _ in range(3):
            root = tk.Tk()
            root.withdraw()
            _, _, controller, window = build_v2_app(root=root)
            calls: list[str | None] = []

            def stub(reason: str | None = None, *, _calls=calls) -> None:
                _calls.append(reason)

            real_shutdowns.append(controller.shutdown_app)
            controller.shutdown_app = stub
            window.on_app_close()
            try:
                root.update()
            except tk.TclError:
                pass
            window.on_app_close()
            assert calls == ["window-close"]
    finally:
        # The stub keeps each app running; without a real shutdown its watchdog thread outlives the test.
        # After the loop, not inside it: a real shutdown closes the process-wide thread registry.
        for index, real_shutdown in enumerate(real_shutdowns):
            if index:
                # The previous shutdown closed the thread registry, and this one has to register a thread in it.
                reset_process_global_runtime_state()
            real_shutdown("test-teardown")
