# Subsystem: Controller
# Role: What the memory first aid may do to a runtime: unload it or restart it, only when StableNew owns it (OOM-FIRST-AID).

"""The only place where the memory first aid touches a runtime.

Every action goes through the runtime's existing owner (the two process managers, the in-app SVD cache) and is refused
for a runtime StableNew did not start. Nothing here decides when to act; ``memory_first_aid`` does.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from src.controller.engine_failure_brake import COMFY, FORGE
from src.queue.memory_failure_snapshot import free_card_mib

logger = logging.getLogger(__name__)

SVD, DIFFUSERS = "svd_native", "diffusers_image"
_STOP_REASON = "out of memory"

#: What an unload or a restart of a runtime can raise. ``ConnectionError`` and timeouts are ``OSError``s.
CARE_ERRORS: tuple[type[Exception], ...] = (
    AttributeError,
    ImportError,
    LookupError,
    MemoryError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
)


def _comfy_managers() -> tuple[Any, Any]:
    """``(the manager with a live process, the last one that started a process)``."""

    from src.video.comfy_process_manager import (
        get_global_comfy_process_manager,
        get_last_comfy_process_manager,
    )

    return get_global_comfy_process_manager(), get_last_comfy_process_manager()


class EngineCare:
    """Unload, restart and measure. ``False`` always means: not done, and nothing of anybody else's was touched."""

    def __init__(self, webui_manager: Callable[[], Any]) -> None:
        self._webui_manager = webui_manager

    def unload(self, engine: str) -> bool:
        """Free the models the owned ``engine`` holds. Blocks on the engine's answer; call it from a helper thread."""

        if engine == FORGE:
            return self._unload_forge()
        if engine == COMFY:
            return self._unload_comfy()
        if engine == SVD:
            from src.video.svd_service import SVDService

            SVDService().clear_model_cache()
            return True
        return (
            engine == DIFFUSERS
        )  # its process ends with each job, so its memory is already given back

    def restart(self, engine: str) -> bool:
        """Restart the owned ``engine``. The in-app SVD cannot be restarted; Diffusers starts anew for each job."""

        if engine == FORGE:
            manager = self._owned_forge()
            return manager is not None and bool(
                manager.restart_webui(wait_ready=True, max_attempts=1)
            )
        return self._restart_comfy() if engine == COMFY else engine == DIFFUSERS

    @staticmethod
    def free_mib() -> int | None:
        """Free memory on the graphics card, or ``None`` when it cannot be read."""

        return free_card_mib()

    # -- Forge -------------------------------------------------------------------------------------------------------

    def _owned_forge(self) -> Any | None:
        manager = self._webui_manager()
        return manager if manager is not None and manager.owns_process else None

    def _unload_forge(self) -> bool:
        manager = self._owned_forge()
        if manager is None:
            return False
        from src.controller.ports.default_runtime_ports import DefaultImageRuntimePorts

        client = DefaultImageRuntimePorts().create_client(base_url=manager.endpoint)
        evidence: dict[str, dict[str, Any]] = {}
        client.free_vram(unload_model=True, operation_evidence=evidence)
        # The call also reports its own local clean-up as success, so only Forge's answer counts.
        return evidence.get("unload_checkpoint", {}).get("outcome") == "acknowledged"

    # -- ComfyUI -----------------------------------------------------------------------------------------------------

    @staticmethod
    def _already_stopped(last: Any) -> bool:
        """StableNew stops its own ComfyUI after most failed jobs. An answering endpoint is then somebody else's."""

        from src.video.comfy_healthcheck import probe_comfy_endpoint

        return (
            last is not None
            and not last.is_running()
            and probe_comfy_endpoint(last.configured_base_url) == "free"
        )

    def _unload_comfy(self) -> bool:
        manager, last = _comfy_managers()
        if manager is None or not manager.owns_process or not manager.is_running():
            return self._already_stopped(last)
        from src.video.comfy_api_client import ComfyApiClient

        ComfyApiClient(base_url=manager.configured_base_url).free_memory()
        return True

    def _restart_comfy(self) -> bool:
        manager, last = _comfy_managers()
        if manager is None or not manager.owns_process or not manager.is_running():
            return self._already_stopped(last)  # the next job starts a new process
        from src.services.runtime_warm_hold import end_runtime_warm_hold

        end_runtime_warm_hold(_STOP_REASON)
        if not manager.config.autostart_enabled:
            return bool(manager.restart(wait_ready=True))
        # Only stopped: the next job starts it with the launch flags that job needs.
        return bool(manager.stop(reason=_STOP_REASON))


__all__ = ["CARE_ERRORS", "DIFFUSERS", "SVD", "EngineCare"]
