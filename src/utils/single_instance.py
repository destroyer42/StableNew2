"""Simple localhost socket lock to enforce single StableNew V2 instance.

This module provides a TCP-based single-instance lock mechanism that:
1. Prevents multiple StableNew GUI instances from running simultaneously
2. Allows orphaned processes to detect if the GUI is still running

The lock is acquired when StableNew GUI starts and released on proper shutdown.
Orphaned background processes can use is_gui_running() to check if they should
continue operating or terminate gracefully.

The port alone cannot refuse a second instance on Windows (``SO_REUSEADDR`` lets a second ``bind`` succeed), so
``acquire`` first takes the OS-level lock in ``src/utils/instance_guard.py``, which the OS releases when the process dies.
"""

from __future__ import annotations

import socket
import threading

from src.utils.instance_guard import (
    DEFAULT_PORT,
    OsInstanceLock,
    guard_enabled,
    os_lock_name,
)


class SingleInstanceLock:
    """A lightweight TCP lock enforcing single-instance execution."""

    def __init__(
        self, host: str = "127.0.0.1", port: int = DEFAULT_PORT, *, os_lock: bool | None = None
    ) -> None:
        self._host = host
        self._port = port
        #: ``None`` follows ``guard_enabled()``: on, unless ``STABLENEW_SKIP_INSTANCE_GUARD=1``.
        self._use_os_lock = os_lock
        self._os_lock: OsInstanceLock | None = None
        self._socket: socket.socket | None = None
        self._accept_thread: threading.Thread | None = None
        self._stop_accepting = threading.Event()

    @staticmethod
    def is_gui_running(host: str = "127.0.0.1", port: int = DEFAULT_PORT) -> bool:
        """Check if StableNew GUI is currently running by attempting to connect.

        Returns:
            True if GUI is running (port is bound), False otherwise
        """
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(1.0)  # 1 second timeout to prevent hanging
        try:
            # If we can connect, the GUI is running and holding the lock
            sock.connect((host, port))
            sock.close()
            return True
        except (TimeoutError, ConnectionRefusedError, OSError):
            # Port is not bound or connection refused/timed out = GUI is not running
            return False
        finally:
            try:
                sock.close()
            except Exception:
                pass

    def _accept_loop(self) -> None:
        """Background thread that accepts and immediately closes connections.

        This allows is_gui_running() checks to succeed by accepting connections
        from the backlog.
        """
        if self._socket is None:
            return

        self._socket.settimeout(1.0)  # Non-blocking accept with timeout

        while not self._stop_accepting.is_set():
            try:
                client_sock, _addr = self._socket.accept()
                # Immediately close the connection - we just need to drain the backlog
                try:
                    client_sock.close()
                except Exception:
                    pass
            except TimeoutError:
                # Timeout is normal - just check stop flag and continue
                continue
            except Exception:
                # Socket closed or other error - exit loop
                break

    def acquire(self) -> bool:
        """Take the OS lock, then bind the port; return False if another instance owns either."""

        if self._socket is not None:
            return True
        os_lock: OsInstanceLock | None = None
        use_os_lock = guard_enabled() if self._use_os_lock is None else self._use_os_lock
        if use_os_lock:
            os_lock = OsInstanceLock(os_lock_name(self._port))
            if not os_lock.acquire():
                return False
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((self._host, self._port))
            sock.listen(5)  # Larger backlog to handle multiple check attempts
        except OSError:
            sock.close()
            if os_lock is not None:
                os_lock.release()
            return False
        self._socket = sock
        self._os_lock = os_lock

        # Start accept loop thread to handle is_gui_running() checks
        # PR-THREAD-001: Use ThreadRegistry for accept loop
        # PR-SHUTDOWN-003: Made daemon=True to prevent blocking shutdown
        # This thread is not critical - it only services is_gui_running() checks
        self._stop_accepting.clear()
        from src.utils.thread_registry import get_thread_registry

        registry = get_thread_registry()
        self._accept_thread = registry.spawn(
            target=self._accept_loop,
            name="SingleInstanceLock-Accept",
            daemon=True,  # Don't block shutdown waiting for this thread
            purpose="Accept socket connections for single instance lock",
            suppress_daemon_warning=True,  # Intentional daemon - self-unregisters on exit
        )

        return True

    def is_acquired(self) -> bool:
        """Check if this instance currently holds the lock.

        Returns:
            True if the lock is currently held by this instance, False otherwise
        """
        return self._socket is not None

    def release(self) -> None:
        """Release the lock so another instance can start."""

        # Stop accept thread first
        self._stop_accepting.set()

        # Close socket BEFORE joining thread to force accept() to fail immediately
        # This prevents the thread from waiting up to 1 second in socket.accept()
        if self._socket is not None:
            try:
                self._socket.close()
            except Exception:
                pass
            self._socket = None

        # Now wait for thread - should exit quickly since socket is closed
        if self._accept_thread and self._accept_thread.is_alive():
            # Since we closed the socket first, thread should exit almost immediately
            # But still use a reasonable timeout in case of unexpected delays
            self._accept_thread.join(timeout=2.0)

            # If still alive after join timeout, it's a daemon so Python will clean it up
            # No need to log warning - daemon threads are expected to be orphaned

        self._accept_thread = None
        os_lock, self._os_lock = self._os_lock, None
        if os_lock is not None:
            os_lock.release()
