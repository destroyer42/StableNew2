"""Ephemeral media inspection state; host workspaces retain artifact/selection authority."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePath

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
VIDEO_SUFFIXES = {".mp4", ".webm", ".mov", ".mkv", ".gif", ".avi"}


@dataclass(frozen=True)
class ViewerNavigator:
    """The host's list as the detached viewer sees it. The host keeps selection authority.

    ``position`` returns ``(index, count)``, with index -1 when nothing is selected. ``select`` selects that entry
    in the host's own list, which then shows it through its inspector as a click would.
    """

    position: Callable[[], tuple[int, int]]
    select: Callable[[int], object]

    def can_prev(self) -> bool:
        return self.position()[0] > 0

    def can_next(self) -> bool:
        index, count = self.position()
        return index + 1 < count

    def prev(self) -> None:
        if self.can_prev():
            self.select(self.position()[0] - 1)

    def next(self) -> None:
        if self.can_next():
            self.select(self.position()[0] + 1)


@dataclass
class MediaInspectorState:
    default_shown: bool = True
    path: str = ""
    kind: str = "none"
    shown: bool = True
    eligible: bool = True
    active: bool = True
    detached: bool = False
    revision: int = 0
    zoom: float | None = None  # None = Fit; numeric values are decoded-preview pixels
    status: str = "none"

    def select(self, path: str, kind: str | None = None) -> bool:
        path = str(path or "")
        if path == self.path and (kind is None or kind == self.kind):
            return False
        self.revision += 1
        self.path = path
        suffix = PurePath(path).suffix.lower()
        self.kind = kind or (
            "image" if suffix in IMAGE_SUFFIXES else "video" if suffix in VIDEO_SUFFIXES else "none"
        )
        self.shown = self.default_shown
        if not self.detached:
            self.zoom = None  # a detached viewer keeps the operator's Fit/zoom choice from one item to the next
        self.status = "loading" if self.kind != "none" else "unsupported" if path else "none"
        return True

    @property
    def renderable(self) -> bool:
        return bool(
            self.path and self.shown and self.eligible and self.active and self.kind != "none"
        )

    def visibility(
        self, *, shown: bool | None = None, eligible: bool | None = None, active: bool | None = None
    ) -> None:
        for name, value in (("shown", shown), ("eligible", eligible), ("active", active)):
            if value is not None and getattr(self, name) != value:
                setattr(self, name, value)
                self.revision += 1

    def move(self, detached: bool) -> None:
        if self.detached != detached:
            self.detached = detached
            self.revision += 1

    def zoom_by(self, factor: float) -> None:
        self.zoom = min(8.0, max(0.125, (self.zoom or 1.0) * factor))
