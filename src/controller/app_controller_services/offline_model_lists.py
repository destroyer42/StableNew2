"""Keep the pickers complete while Forge is not running: show the last lists, and say where they came from."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.api.webui_process_manager import get_global_webui_process_manager
from src.api.webui_resource_service import WebUIResourceService, normalize_resource_map
from src.state.workspace_paths import workspace_paths

#: True for a managed Forge with autostart: the queue worker launches it before claiming an image job
#: (``WebUIRuntimeHandoff``, armed in ``main.py``).
NOTE_STARTS_ITSELF = "Forge is not running. It starts by itself when a job needs it."
NOTE_START_BY_HAND = (
    "Forge is not running and will not start by itself. Only pictures that run on Forge need it."
)


def build_service(client: Any) -> WebUIResourceService:
    """The application's resource service, keeping its last lists in the state folder."""

    if client is None:
        return WebUIResourceService()
    saved: Path = workspace_paths.state_dir(create=False) / "webui_model_lists_v1.json"
    return WebUIResourceService(client=client, saved_lists_path=saved)


def forge_note(controller: Any) -> str:
    """The one line a picker shows when its model list did not come from a running backend, else ``""``."""

    service = getattr(controller, "resource_service", None)
    if getattr(service, "models_from_saved_copy", False) is not True:
        return ""
    manager = (
        getattr(controller, "webui_process_manager", None) or get_global_webui_process_manager()
    )
    if getattr(manager, "autostart_enabled", False) is True:
        return NOTE_STARTS_ITSELF
    return NOTE_START_BY_HAND


def publish_saved_model_lists(controller: Any) -> None:
    """At start-up, hand every picker the saved lists, so none is empty if Forge never gets as far as ready."""

    offline = getattr(getattr(controller, "resource_service", None), "offline_resources", None)
    if not callable(offline):
        return

    def publish(found: dict[str, list[Any]]) -> None:
        # A live answer that arrived first wins.
        if not any(found.values()) or controller.state.resources.get("models"):
            return
        resources = normalize_resource_map(found)
        controller.state.resources = resources
        controller._emit_webui_resources_updated(resources)

    controller._background_tasks.submit(
        "webui:saved-lists",
        offline,
        on_result=publish,
        name="SavedModelLists",
        purpose="Show the saved model lists before Forge answers",
    )


__all__ = [
    "NOTE_START_BY_HAND",
    "NOTE_STARTS_ITSELF",
    "forge_note",
    "publish_saved_model_lists",
    "build_service",
]
