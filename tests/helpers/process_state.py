"""Forget the process-wide runtime state an earlier test left behind."""

from __future__ import annotations

import sys


def reset_process_global_runtime_state() -> None:
    """Give a test a clean thread registry and watchdog slot, and no shared GUI work pool from an earlier test.

    The shared pool subscribes to the registry's shutdown once. Clearing the listeners without dropping the pool left
    it unsubscribed, so a worker it then started idled for 20 s and an application shutdown timed out waiting for it.
    """

    pool_module = sys.modules.get("src.utils.bounded_work_pool")
    if pool_module is not None and pool_module._pool is not None:
        pool_module._pool.stop()  # its idle workers leave now; the next test that needs a pool gets a new one
        pool_module._pool = None

    from src.services.watchdog_system_v2 import SystemWatchdogV2
    from src.utils.thread_registry import get_thread_registry

    registry = get_thread_registry()
    with registry._registry_lock:
        registry._threads.clear()
        registry._shutdown_requested = False
        registry._shutdown_listeners.clear()
    with SystemWatchdogV2._ACTIVE_LOCK:
        SystemWatchdogV2._ACTIVE_THREAD = None
