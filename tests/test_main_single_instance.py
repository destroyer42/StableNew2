import socket
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

import src.main as main_module
from src.utils.instance_guard import OsInstanceLock, guard_enabled, os_lock_name
from src.utils.single_instance import SingleInstanceLock


@pytest.fixture
def unique_lock_port(monkeypatch):
    """Use a high, likely-unused port to avoid colliding with a real instance."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    _, port = sock.getsockname()
    sock.close()
    monkeypatch.setattr(main_module, "_INSTANCE_PORT", port)
    return port


def test_single_instance_lock_allows_first_and_blocks_second(unique_lock_port):
    first = main_module._acquire_single_instance_lock()
    try:
        assert first is not None
        # With the port still held, a second call should fail
        second = main_module._acquire_single_instance_lock()
        assert second is None
    finally:
        if first is not None:
            first.close()


# --- APP-SINGLE: the OS-level lock is the authority, and main() refuses before anything starts ---------------------------

_REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def test_a_second_instance_on_the_same_port_is_refused_and_the_lock_is_released_on_release(
    free_port, monkeypatch
) -> None:
    monkeypatch.delenv("STABLENEW_SKIP_INSTANCE_GUARD", raising=False)
    first = SingleInstanceLock(port=free_port)
    second = SingleInstanceLock(port=free_port)
    try:
        assert first.acquire()
        # On Windows the port alone lets a second bind through (SO_REUSEADDR): the OS lock must refuse it.
        assert not second.acquire()
        assert not second.is_acquired()
        first.release()
        assert second.acquire()
    finally:
        first.release()
        second.release()


def test_the_guard_can_be_skipped_for_tests_but_is_on_by_default(free_port, monkeypatch) -> None:
    monkeypatch.delenv("STABLENEW_SKIP_INSTANCE_GUARD", raising=False)
    assert guard_enabled()
    monkeypatch.setenv("STABLENEW_SKIP_INSTANCE_GUARD", "1")
    assert not guard_enabled()
    held = OsInstanceLock(os_lock_name(free_port))
    assert held.acquire()
    try:
        # Skipped: only the port decides, so the held OS lock is not looked at.
        skipped = SingleInstanceLock(port=free_port)
        assert skipped.acquire()
        skipped.release()
    finally:
        held.release()


_HOLD_THE_LOCK = (
    "import sys\n"
    "from src.utils.instance_guard import OsInstanceLock\n"
    "lock = OsInstanceLock(sys.argv[1])\n"
    "print('held' if lock.acquire() else 'refused', flush=True)\n"
    "sys.stdin.readline()\n"
)


def test_the_os_lock_is_released_when_the_holding_process_exits(tmp_path) -> None:
    name = f"StableNew.test.{uuid.uuid4().hex}"
    child = subprocess.Popen(
        [sys.executable, "-c", _HOLD_THE_LOCK, name],
        cwd=_REPO,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout.readline().strip() == "held"
        mine = OsInstanceLock(name)
        assert not mine.acquire()  # held by the other process
        child.stdin.write("\n")
        child.stdin.flush()
        child.wait(timeout=30)
        assert mine.acquire()  # the OS dropped it with the process; no stale file to clear
        assert not OsInstanceLock(name).acquire()  # and now this process holds it
        mine.release()
    finally:
        if child.poll() is None:
            child.stdin.close()
            child.wait(timeout=30)


def _patch_main_for_refusal(monkeypatch, *, lock_free: bool) -> SimpleNamespace:
    calls = SimpleNamespace(refused=0, lookups=0, built=0)

    class _Lock:
        def acquire(self) -> bool:
            return lock_free

        def release(self) -> None:
            return None

    def _build(*_args, **_kwargs):
        calls.built += 1
        raise RuntimeError("stop after the guard in this test")

    monkeypatch.setattr(main_module, "setup_logging", lambda *a, **k: None)
    monkeypatch.setattr(main_module, "SingleInstanceLock", _Lock)
    monkeypatch.setattr(main_module, "build_v2_app", _build)
    monkeypatch.setattr(
        main_module,
        "_install_image_family_lookups",
        lambda: setattr(calls, "lookups", calls.lookups + 1),
    )
    monkeypatch.setattr(
        main_module, "_refuse_second_instance", lambda: setattr(calls, "refused", calls.refused + 1)
    )
    return calls


def test_main_refuses_a_second_start_before_any_runtime_is_built(monkeypatch) -> None:
    calls = _patch_main_for_refusal(monkeypatch, lock_free=False)

    main_module.main()  # returns: a clean exit, not an exception

    assert (calls.refused, calls.lookups, calls.built) == (1, 0, 0)


def test_main_starts_when_the_lock_is_free(monkeypatch) -> None:
    calls = _patch_main_for_refusal(monkeypatch, lock_free=True)
    monkeypatch.setattr(main_module, "tk", SimpleNamespace(Tk=lambda: object()))
    monkeypatch.setattr(main_module.atexit, "register", lambda *a, **k: None)

    with pytest.raises(RuntimeError, match="stop after the guard"):
        main_module.main()

    assert (calls.refused, calls.built) == (0, 1)


def test_the_refusal_is_logged_shown_and_brings_the_running_window_forward(
    monkeypatch, caplog
) -> None:
    shown: list[str] = []
    focused: list[bool] = []

    class _Owner:
        def withdraw(self) -> None:
            return None

        def destroy(self) -> None:
            return None

    monkeypatch.setattr(main_module, "tk", SimpleNamespace(Tk=_Owner))
    monkeypatch.setattr(
        main_module,
        "messagebox",
        SimpleNamespace(showinfo=lambda title, text, **kw: shown.append(text)),
    )
    monkeypatch.setattr(main_module, "focus_running_instance", lambda: focused.append(True) or True)

    with caplog.at_level("WARNING"):
        main_module._refuse_second_instance()

    assert focused == [True]
    assert shown and "already running" in shown[0]
    assert "already running" in caplog.text
