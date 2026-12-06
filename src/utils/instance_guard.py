"""OS-level single-instance guard (APP-SINGLE).

``SingleInstanceLock`` (``src/utils/single_instance.py``) takes this lock before it binds its port. The lock is the
authority for "another StableNew is already running": the operating system drops it when the owning process dies for any
reason, so there is no stale PID file to clean up.

* Windows: a named kernel mutex, ``Local\\StableNew.SingleInstance.<port>``. Existing means held; nothing is waited on.
  ``scripts/launch_stablenew.ps1`` opens the same name for its pre-check.
* Elsewhere: an ``flock`` on ``<tempdir>/StableNew.SingleInstance.<port>.lock``.

The TCP port alone cannot do this job. On Windows a second ``bind`` with ``SO_REUSEADDR`` to a port another process is
listening on succeeds, so two instances both reported that they held port 47631.

Set ``STABLENEW_SKIP_INSTANCE_GUARD=1`` to skip the lock (tests and tools that start the app in-process). It is on by
default.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_PORT = 47631
SKIP_GUARD_ENV = "STABLENEW_SKIP_INSTANCE_GUARD"
#: The main window's title (``MainWindowV2``); used to bring a running instance forward.
MAIN_WINDOW_TITLE = "StableNew"
_ERROR_ACCESS_DENIED = 5
_ERROR_ALREADY_EXISTS = 183
_SW_RESTORE = 9


def os_lock_name(port: int = DEFAULT_PORT) -> str:
    """The name of the lock for the instance that owns ``port``; the launcher script spells it the same way."""

    return f"StableNew.SingleInstance.{int(port)}"


def guard_enabled() -> bool:
    return os.environ.get(SKIP_GUARD_ENV, "").strip().lower() not in {"1", "true", "yes", "on"}


class OsInstanceLock:
    """Holding this object is the lock. A second ``acquire`` of the same name fails, in this process too."""

    def __init__(self, name: str) -> None:
        self._name = name
        self._handle: int | None = None
        self._file: Any = None

    def acquire(self) -> bool:
        if self._handle is not None or self._file is not None:
            return True
        try:
            return self._acquire_windows() if sys.platform == "win32" else self._acquire_posix()
        except (OSError, ImportError, AttributeError, ValueError, ctypes.ArgumentError):
            # The guard must not stop an app it cannot reason about; the port lock still applies.
            log.warning("StableNew's single-instance guard could not be checked", exc_info=True)
            return True

    def _acquire_windows(self) -> bool:
        if sys.platform != "win32":
            return True
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        ctypes.set_last_error(0)
        handle = kernel32.CreateMutexW(None, False, "Local\\" + self._name)
        error = ctypes.get_last_error()
        if not handle:
            # Created by something we may not open: it is held.
            return error != _ERROR_ACCESS_DENIED
        if error == _ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return False
        self._handle = int(handle)
        return True

    def _acquire_posix(self) -> bool:
        if sys.platform == "win32":
            return True
        import fcntl

        path = Path(tempfile.gettempdir()) / f"{self._name}.lock"
        stream = open(path, "a+b")  # noqa: SIM115 - kept open for as long as the lock is held
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            stream.close()
            return False
        self._file = stream
        return True

    def release(self) -> None:
        handle, self._handle = self._handle, None
        if handle is not None and sys.platform == "win32":
            try:
                from ctypes import wintypes

                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
                kernel32.CloseHandle(handle)
            except (OSError, ImportError, AttributeError, ctypes.ArgumentError):
                log.debug("Could not close the single-instance mutex", exc_info=True)
        stream, self._file = self._file, None
        if stream is not None:
            try:
                stream.close()  # closing drops the flock
            except OSError:
                log.debug("Could not close the single-instance lock file", exc_info=True)


def focus_running_instance() -> bool:
    """Best effort, Windows only: bring another StableNew main window forward. ``True`` if one was found."""

    if sys.platform != "win32":
        return False
    try:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        own_pid = os.getpid()
        found: list[int] = []

        def visit(hwnd: int, _lparam: int) -> bool:
            title = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, title, 256)
            if title.value != MAIN_WINDOW_TITLE:
                return True
            klass = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, klass, 64)
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if klass.value == "TkTopLevel" and pid.value != own_pid:
                found.append(int(hwnd))
                return False
            return True

        callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(visit)
        user32.EnumWindows(callback, 0)
        if not found:
            return False
        hwnd = found[0]
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, _SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return True
    except (OSError, ImportError, AttributeError, ValueError, ctypes.ArgumentError):
        log.debug("Could not bring the running StableNew window forward", exc_info=True)
        return False
