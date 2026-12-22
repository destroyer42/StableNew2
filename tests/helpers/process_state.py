"""Forget the process-wide runtime state an earlier test left behind."""

from __future__ import annotations

import sys

#: What application startup installs for the whole process (``src.main._install_image_family_lookups``).
_STARTUP_IMAGE_LOOKUPS = (
    ("src.image_backends.forge_model_files", "install_forge_model_files"),
    ("src.image_backends.forge_flux1_profile", "install_variant_lookup"),
    ("src.image_backends.comfy_qwen_image_profile", "install_qwen_structure_lookup"),
)


def reset_startup_image_lookups() -> None:
    """Uninstall the lookups a test that ran application startup left behind.

    They read the machine's real model folders, so a later test's FLUX.1 job was refused wherever those lack the files.
    """

    for module_name, installer in _STARTUP_IMAGE_LOOKUPS:
        module = sys.modules.get(module_name)
        if module is not None:
            getattr(module, installer)(None)


def reset_process_global_runtime_state() -> None:
    """Give a test a clean thread registry and watchdog slot, and no GUI work pool or startup lookups from an earlier one.

    The shared pool subscribes to the registry's shutdown once. Clearing the listeners without dropping the pool left
    it unsubscribed, so a worker it then started idled for 20 s and an application shutdown timed out waiting for it.
    """

    reset_startup_image_lookups()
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
