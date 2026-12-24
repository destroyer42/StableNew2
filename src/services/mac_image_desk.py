"""The owner's controls for one picture on the Mac: the setting ``mac_image``. Off by default.

Off builds nothing, writes nothing and contacts nothing. It has the video pilot's controls, for its own
setting, settings file and approval. The two are never on together.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.queue.serial_attempt import IMAGE_TARGET, AttemptConflict
from src.services.mac_image_consent import MacImagePreview
from src.services.mac_image_route import MacImageRoute
from src.services.mac_image_ssh import (
    MacImageSettings,
    MacImageSsh,
    check_image,
    parse_image_approval,
)
from src.services.mac_pilot_desk import IMAGE_SETTING, SETTING, MacPilotDesk
from src.services.serial_pilot import open_mac_jobs

if TYPE_CHECKING:
    from src.controller.job_service import JobService


class LazyRunner:
    """The canonical runner, made only when a Mac picture job needs it."""

    def __init__(self, create: Callable[[], Any]) -> None:
        self._create = create

    def __getattr__(self, name: str) -> Any:
        return getattr(self._create(), name)


class MacImageDesk(MacPilotDesk):
    """Every method may block on a file, the database or ssh: never call one on the Tk thread."""

    setting = IMAGE_SETTING
    other_setting = SETTING
    target = IMAGE_TARGET
    name = "Mac picture route"

    def __init__(
        self,
        service: JobService,
        config: Any,
        pipeline: Any,
        *,
        shown: Callable[[], list[NormalizedJobRecord]],
        connect: Callable[[MacImageSettings], MacImageSsh] = MacImageSsh,
        **route_options: Any,
    ) -> None:
        self.service = service
        self._config = config
        self._pipeline = pipeline
        self._shown = shown
        self._image_connect = connect
        self._options = route_options
        self._hold = ""

    def _build(self, values: dict[str, Any]) -> MacImageRoute:
        settings = MacImageSettings.load(values["settings_path"])
        approval = parse_image_approval(values["approval"], settings.ssh.comfy_port)
        if approval.checkpoint.file != settings.checkpoint_file:
            raise ValueError("The approved checkpoint differs from the Mac picture settings file")
        return MacImageRoute(
            self._pipeline,
            approval,
            lambda: self._image_connect(settings),
            enabled=True,
            **self._options,
        )

    def check(self, settings_path: str) -> str:
        """Read-only, and only when the owner asks. Works while the route is off (setup)."""
        if open_mac_jobs(self.service.job_queue):
            raise AttemptConflict("A Mac job is open. Use Check again for it instead.")
        settings = MacImageSettings.load(settings_path.strip())
        lines: list[str] = []
        good = check_image(settings, out=lines.append, forward=self._image_connect(settings))
        return "\n".join(["The Mac is ready." if good else "The Mac is NOT ready.", *lines])

    def _route(self) -> MacImageRoute:
        route = self.service.job_queue.serial_pilot
        if not isinstance(route, MacImageRoute) or route.enabled is not True:
            raise AttemptConflict(self._hold or "The Mac picture route is switched off")
        return route

    def preview(self) -> MacImagePreview:
        """The exact picture and consent text for the one job in the Preview panel. Sends nothing."""
        route = self._route()
        records = self._shown()
        if len(records) != 1:
            raise AttemptConflict(
                f"The Preview panel shows {len(records)} jobs. It must show exactly one: the picture "
                "for the Mac."
            )
        return route.preview(records[0])

    def queue(self, preview: MacImagePreview, *, confirmed: bool) -> list[str]:
        """Queue exactly what was confirmed. The queue's own worker sends it."""
        return self._route().queue_preview(self.service, preview, confirmed=confirmed)
