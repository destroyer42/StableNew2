"""COMFY-WARM-LIES: a warm claim also needs the serving process behind the launcher to be the one that ran the job."""

from __future__ import annotations

import logging
import subprocess
import threading
from typing import Any

import pytest

from src.services.runtime_warm_hold import RuntimeWarmHold
from src.video.comfy_process_manager import ComfyProcessConfig, ComfyProcessManager

KEY = ("wan22_i2v_a14b_4step_full_picture_v1", "1.3.0")


def _slot() -> RuntimeWarmHold:
    return RuntimeWarmHold(
        clock=lambda: 1000.0,
        spawn=lambda **kwargs: None,
        shutdown_requested=lambda: False,
        add_shutdown_listener=lambda listener: None,
        interpreter_running=lambda: True,
    )


def _hold(slot: RuntimeWarmHold, identity: str | None) -> list[int]:
    releases: list[int] = []
    slot.hold(
        runtime="comfy",
        key=KEY,
        pid=55992,
        seconds=120,
        release=lambda: releases.append(1) or {"released": True},
        identity=identity,
    )
    return releases


def test_same_launcher_and_same_server_is_warm() -> None:
    slot = _slot()
    _hold(slot, "700:111")
    claim = slot.claim(
        runtime="comfy", key=KEY, current_pid=lambda: 55992, current_identity=lambda: "700:111"
    )
    assert claim.warm


def test_same_launcher_but_replaced_server_is_cold_with_reason_and_stays_running() -> None:
    slot = _slot()
    releases = _hold(slot, "700:111")
    claim = slot.claim(
        runtime="comfy", key=KEY, current_pid=lambda: 55992, current_identity=lambda: "812:222"
    )
    assert not claim.warm
    assert claim.status == "cold"
    assert "serving process changed" in (claim.reason or "")
    assert claim.to_dict()["reason"] == claim.reason
    assert releases == []  # the server is alive and serving: it is judged cold, not stopped


def test_a_server_that_no_longer_answers_is_cold() -> None:
    slot = _slot()
    _hold(slot, "700:111")
    claim = slot.claim(
        runtime="comfy", key=KEY, current_pid=lambda: 55992, current_identity=lambda: None
    )
    assert claim.status == "cold"
    assert "no longer answers" in (claim.reason or "")


def test_an_unobservable_server_keeps_the_pid_only_judgement() -> None:
    slot = _slot()
    _hold(slot, "700:111")

    def unreadable() -> str | None:
        raise OSError("psutil failed")

    assert slot.claim(
        runtime="comfy", key=KEY, current_pid=lambda: 55992, current_identity=unreadable
    ).warm


def test_a_hold_without_a_recorded_identity_is_unchanged() -> None:
    slot = _slot()
    _hold(slot, None)
    assert slot.claim(
        runtime="comfy", key=KEY, current_pid=lambda: 55992, current_identity=lambda: "9:9"
    ).warm


# -- exit logging ----------------------------------------------------------------------------------------------


class _Process:
    def __init__(self) -> None:
        self.pid = 4242
        self.code: int | None = None
        self.done = threading.Event()

    def poll(self) -> int | None:
        return self.code

    def wait(self, timeout: float | None = None) -> int:
        if not self.done.wait(timeout):
            raise subprocess.TimeoutExpired("comfy", timeout or 0)
        return int(self.code or 0)

    def exit(self, code: int) -> None:
        self.code = code
        self.done.set()


class _Managed:
    contained = True

    def __init__(self, command: Any, **kwargs: Any) -> None:
        self.process = _Process()
        self.pid = self.process.pid

    def start(self) -> _Process:
        return self.process

    def stop(self, *, grace_seconds: float = 5.0) -> None:
        self.process.exit(0)

    def is_running(self) -> bool:
        return self.process.poll() is None

    def stdout_tail(self) -> list[str]:
        return []

    def stderr_tail(self) -> list[str]:
        return []


def _manager() -> ComfyProcessManager:
    manager = ComfyProcessManager(
        ComfyProcessConfig(command=("python", "main.py")), process_factory=_Managed
    )
    manager.available_ram_gb = lambda: 23.5  # type: ignore[method-assign]
    manager._observe_tree = lambda pid: None  # type: ignore[method-assign]
    manager._exit_poll_seconds = 0.01
    return manager


def _wait_for(caplog: pytest.LogCaptureFixture, text: str) -> str:
    for _ in range(300):
        for record in caplog.records:
            if text in record.getMessage():
                return record.getMessage()
        threading.Event().wait(0.01)
    raise AssertionError(f"no log line with {text!r}: {[r.getMessage() for r in caplog.records]}")


def test_an_unexpected_exit_is_logged_with_code_uptime_ram_and_who(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    manager = _manager()
    process = manager.start()
    process.exit(3221225477)
    line = _wait_for(caplog, "ComfyUI process exited")
    assert "pid=4242" in line and "exit_code=3221225477" in line
    assert "available_ram_gb=23.5" in line and "uptime_s=" in line
    assert "unexpected" in line
    assert [r for r in caplog.records if "process exited" in r.getMessage()][
        0
    ].levelno == logging.WARNING


def test_our_own_stop_is_logged_as_requested_by_stablenew(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    manager = _manager()
    manager.start()
    manager.stop(reason="release after job")
    line = _wait_for(caplog, "ComfyUI process exited")
    assert "requested_by=StableNew (release after job)" in line


class _NeverExits(_Process):
    def exit(self, code: int) -> None:  # a fake that ignores every stop request
        return None


class _ManagedNeverExits(_Managed):
    def __init__(self, command: Any, **kwargs: Any) -> None:
        super().__init__(command, **kwargs)
        self.process = _NeverExits()


def _watchers() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name.startswith("ComfyExitWatch-")]


def test_a_watcher_over_a_process_that_never_exits_ends_on_stop_event() -> None:
    from src.utils.thread_registry import get_thread_registry

    manager = ComfyProcessManager(
        ComfyProcessConfig(command=("python", "main.py")), process_factory=_ManagedNeverExits
    )
    manager._observe_tree = lambda pid: None  # type: ignore[method-assign]
    manager._exit_poll_seconds = 0.01
    others = set(_watchers())  # earlier tests' watchers have their own stop events
    manager.start()
    watchers = [t for t in _watchers() if t not in others]
    try:
        assert watchers and not any(t.daemon for t in watchers)
        manager._exit_watch_stop.set()  # what the registry's shutdown listener does
        for thread in watchers:
            thread.join(timeout=5)
        assert not any(t.is_alive() for t in watchers)
    finally:
        get_thread_registry().shutdown_all(timeout=1.0)


def test_a_non_daemon_watcher_over_a_never_exiting_process_does_not_hold_interpreter_exit() -> None:
    import subprocess
    import sys
    import textwrap

    code = textwrap.dedent(
        """
        import sys
        sys.path.insert(0, ".")
        from tests.services.test_runtime_warm_hold_identity import _ManagedNeverExits
        from src.video.comfy_process_manager import ComfyProcessConfig, ComfyProcessManager
        m = ComfyProcessManager(ComfyProcessConfig(command=("python", "main.py")), process_factory=_ManagedNeverExits)
        m._observe_tree = lambda pid: None
        m.start()
        """
    )
    # A held exit raises TimeoutExpired.
    child = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert child.returncode == 0, child.stderr
