"""Records a WebUI generation request before it leaves and when it has answered (see ``src/utils/dispatch_marks``)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from src.utils.dispatch_marks import note_output, note_sent, same_endpoint
from src.utils.process_container_v2 import NullProcessContainer


def webui_dies_with_the_app(base_url: str) -> bool:
    """True only for a live, contained process StableNew launched that serves exactly this address."""
    from src.api.webui_process_manager import active_owned_webui_process_manager

    manager = active_owned_webui_process_manager()
    if manager is None or not same_endpoint(manager.endpoint, base_url):
        return False
    container = getattr(manager, "_process_container", None)
    return container is not None and not isinstance(container, NullProcessContainer)


def tracked_request(client: Any, method: str, endpoint: str) -> Callable[..., Any]:
    """``client._perform_request`` for one call; a generation POST is put on record around it."""
    from src.api.client import _is_generation_post

    def send(**kwargs: Any) -> Any:
        generation = _is_generation_post(method=method, endpoint=endpoint)
        if generation:
            note_sent(lambda: webui_dies_with_the_app(client.base_url))
        response = client._perform_request(method, endpoint, **kwargs)
        if generation and response is not None:
            note_output()
        return response

    return send
