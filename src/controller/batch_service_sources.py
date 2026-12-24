"""What the batch operations service reads live from the running app: queue holds and app state."""

from __future__ import annotations

from typing import Any


class LiveHold:
    """Membership test answered by the live ``JobQueue`` at the moment a row is projected (never cached).

    ``source`` selects which hold is asked about, so a GPU quarantine is never presented as a WebUI outage.
    """

    def __init__(self, queue: Any, source: str = "webui") -> None:
        self._queue = queue
        self._source = source

    def __contains__(self, job_id: object) -> bool:
        if self._source == "gpu":
            ask = getattr(self._queue, "is_job_held_by_gpu_loss", None)
            return bool(ask(str(job_id))) if callable(ask) else False
        ask = getattr(self._queue, "is_job_held_by_webui", None) or self._queue.is_job_held
        return bool(ask(str(job_id)))


def app_state_of(controller: Any) -> Any:
    """The app state holding the backend's resource lists, read when needed (it can be rebound)."""

    pipeline = getattr(controller, "pipeline_controller", None)
    for source, name in (
        (controller, "app_state"),
        (pipeline, "_app_state"),
        (controller, "_app_state"),
    ):
        if (app_state := getattr(source, name, None)) is not None:
            return app_state
    return None
