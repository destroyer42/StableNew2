"""CONT-EDIT: which frame a continuation starts from (``docs/work_packages/CONT-EDIT_continue_sheet_design.md``).

By default the sharpest of the last :data:`HANDOFF_WINDOW` frames; or the last; or the frame that was on screen at a
presentation time. A take's cut ends at the chosen frame, so the frames after it are not in the joined video.
Deterministic for fixed files; nothing here writes anything.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

import numpy as np
from PIL import Image

from src.pipeline.policy_warnings import with_provenance_metadata

#: How many of the last frames "sharpest" looks at (OD-E2).
HANDOFF_WINDOW: Final = 8
PICK_SHARPEST: Final = "sharpest"
PICK_LAST: Final = "last"
PICK_AT: Final = "at"
PICKS: Final = (PICK_SHARPEST, PICK_LAST, PICK_AT)
#: What a Continue uses when nothing is chosen (OD-E1).
DEFAULT_PICK: Final = PICK_SHARPEST
#: The provenance record of a continuation's hand-off frame.
HANDOFF_FIELD: Final = "continue_handoff"
HANDOFF_SCHEMA: Final = "stablenew.continue_handoff.v1"
LOOPED_REASON: Final = (
    "This clip was looped, so the time on screen cannot be placed on its frames. "
    "Choose Sharpest near end or Last frame."
)
UNREAD_REASON: Final = "This clip's frames could not be read on this PC."


class HandoffError(ValueError):
    """The frame asked for cannot be chosen; the message says why."""


@dataclass(frozen=True)
class Handoff:
    """The chosen hand-off: how it was picked and, when the frames could be read, which one."""

    pick: str
    #: 0-based in the parent's cut; ``None`` when the frames could not be read (the cut's last frame is then used).
    index: int | None = None
    frame_count: int = 0
    window: int = HANDOFF_WINDOW

    def describe(self) -> str:
        """ "frame 79 of 81 (sharpest of the last 8; 2 later frames left out)"."""

        if self.index is None:
            why = " (its frames could not be read to choose a sharper one)"
            return f"the clip's last frame{why if self.pick == PICK_SHARPEST else ''}"
        later = self.frame_count - 1 - self.index
        how = {
            PICK_SHARPEST: f"sharpest of the last {min(self.window, self.frame_count)}",
            PICK_LAST: "the last frame",
            PICK_AT: "the frame you were viewing",
        }[self.pick]
        if later:
            how += f"; {later} later frame{'' if later == 1 else 's'} left out"
        return f"frame {self.index + 1} of {self.frame_count} ({how})"

    def record(self) -> dict[str, Any] | None:
        if self.index is None:
            return None
        return {
            "schema": HANDOFF_SCHEMA,
            "pick": self.pick,
            "index": self.index,
            "frame_count": self.frame_count,
            "window": self.window,
        }


def sharpness(path: str) -> float:
    """The variance of the 4-neighbour Laplacian of the frame's 8-bit luminance: higher is sharper."""

    with Image.open(path) as image:
        luma = np.asarray(image.convert("L"), dtype=np.float64)
    if luma.shape[0] < 3 or luma.shape[1] < 3:
        return 0.0
    laplacian = (
        luma[:-2, 1:-1] + luma[2:, 1:-1] + luma[1:-1, :-2] + luma[1:-1, 2:] - 4.0 * luma[1:-1, 1:-1]
    )
    return float(laplacian.var())


def sharpest_index(
    paths: Sequence[str],
    window: int = HANDOFF_WINDOW,
    *,
    measure: Callable[[str], float] | None = None,
) -> int:
    """The index of the sharpest of the last ``window`` frames; a tie goes to the later one."""

    if not paths:
        raise HandoffError(UNREAD_REASON)
    found, best = len(paths) - 1, -1.0
    for index in range(max(len(paths) - window, 0), len(paths)):
        value = (measure or sharpness)(paths[index])
        if value >= best:
            found, best = index, value
    return found


def frame_at_time(seconds: float, fps: float, count: int, *, trim_start: float = 0.0) -> int:
    """The generated frame on screen ``seconds`` into the published video, within ``count`` frames.

    A smoothed video's in-between maps to the generated frame before it. ``trim_start`` is what was cut off the start.
    """

    position = math.floor((max(float(seconds), 0.0) + trim_start) * fps + 0.01)
    return min(max(position, 0), count - 1)


def choose(
    frames: Sequence[str],
    pick: str,
    *,
    fps: float = 0.0,
    at_seconds: float | None = None,
    trim_start: float = 0.0,
    looped: bool = False,
) -> Handoff:
    """The hand-off among ``frames`` (the parent's cut, in order; empty when they could not be read).

    Raises :class:`HandoffError` only for ``at``: the other picks fall back to the cut's last frame, and say so.
    """

    if pick not in PICKS:
        raise HandoffError(f"Unknown hand-off choice {pick!r}.")
    count = len(frames)
    if pick == PICK_AT:
        if looped:
            raise HandoffError(LOOPED_REASON)
        if at_seconds is None or not math.isfinite(at_seconds):
            raise HandoffError("Say which moment of the clip to continue from.")
        if not count or fps <= 0:
            raise HandoffError(UNREAD_REASON)
        return Handoff(pick, frame_at_time(at_seconds, fps, count, trim_start=trim_start), count)
    if not count:
        return Handoff(pick)
    if pick == PICK_LAST:
        return Handoff(pick, count - 1, count)
    try:
        return Handoff(pick, sharpest_index(frames), count)
    except (OSError, ValueError):
        return Handoff(pick)


def with_handoff(record: Any, handoff: Mapping[str, Any] | None) -> Any:
    """``record`` re-frozen with the hand-off in its provenance; the same record when there is none."""

    if not handoff:
        return record
    return with_provenance_metadata(record, {**record.extra_metadata, HANDOFF_FIELD: dict(handoff)})


__all__ = [
    "DEFAULT_PICK",
    "HANDOFF_FIELD",
    "HANDOFF_SCHEMA",
    "HANDOFF_WINDOW",
    "LOOPED_REASON",
    "PICKS",
    "PICK_AT",
    "PICK_LAST",
    "PICK_SHARPEST",
    "UNREAD_REASON",
    "Handoff",
    "HandoffError",
    "choose",
    "frame_at_time",
    "sharpest_index",
    "sharpness",
    "with_handoff",
]
