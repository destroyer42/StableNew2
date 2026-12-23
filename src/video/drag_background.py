"""The background behind a dragged subject, made with the app's own masked edit.

``drag_video_maker.fill_hole`` smears the nearest pixels into the place the subject left, and a video model copies the
smear.  This module makes the two pictures a masked edit (``prepare_mask_edit``, Review's mask editor) needs for a real
fill, and turns the edit's result into the ``filled`` picture ``make_drag_clip`` takes:

1. :func:`edit_request`: source and mask at a size an SDXL model draws well.  The source is the *simple fill*, not the
   picture, so nothing of the cut-out is there to be drawn again; the mask is the hole grown over the subject's fringe.
2. The masked edit runs through the queue like any other (this module starts nothing).
3. :func:`filled_from_edit`: the result back at the picture's size, blended into the picture at the hole's edge.

numpy and PIL only.  Nothing here reads a model, a backend or the queue.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from PIL import Image

from src.video.drag_video_maker import (
    FILL_EDGE_PX,
    DragRefused,
    check_fill,
    fill_hole,
    grow,
)

#: The area the edit is drawn at (SDXL's own size is about a megapixel) and the step of its sides.
EDIT_PIXELS = 720 * 1248
EDIT_STEP = 8
#: What the masked edit is asked for: the hole drawn anew, with the whole picture as context.
EDIT_DENOISE = 1.0
EDIT_MASK_BLUR = 4
EDIT_ONLY_MASKED = False
#: Pixels of the edit around its mask that its blur may touch.
EDIT_EDGE_PX = 3 * EDIT_MASK_BLUR + 8


@dataclass(frozen=True)
class EditRequest:
    """``source`` is ``(H, W, 3)`` uint8 and ``mask`` ``(H, W)`` bool (true = draw), both at the edit's size."""

    source: np.ndarray
    mask: np.ndarray


def edit_size(width: int, height: int) -> tuple[int, int]:
    """``(width, height)`` of the edit: the picture's shape at ``EDIT_PIXELS``, sides in whole ``EDIT_STEP``."""

    scale = math.sqrt(EDIT_PIXELS / (width * height))
    return (
        max(1, round(width * scale / EDIT_STEP)) * EDIT_STEP,
        max(1, round(height * scale / EDIT_STEP)) * EDIT_STEP,
    )


def edit_request(picture: np.ndarray, hole: np.ndarray) -> EditRequest:
    """The source and mask of the masked edit that fills ``hole`` (bool, the picture's size)."""

    if hole.shape != picture.shape[:2]:
        raise DragRefused(
            f"drag: the cut-out {hole.shape} must be the picture's size {picture.shape[:2]}"
        )
    region = hole.astype(bool)
    if not region.any():
        raise DragRefused("drag: the cut-out is empty")
    drawn = grow(region, FILL_EDGE_PX)
    size = edit_size(picture.shape[1], picture.shape[0])
    source = Image.fromarray(fill_hole(picture, drawn)).resize(size, Image.Resampling.LANCZOS)
    mask = Image.fromarray((drawn * 255).astype(np.uint8)).resize(size, Image.Resampling.NEAREST)
    return EditRequest(np.asarray(source).copy(), np.asarray(mask) > 127)


def _weight(hole: np.ndarray) -> np.ndarray:
    """1 in the hole and the half of its edge next to it, then falling to 0 just past ``FILL_EDGE_PX``."""

    half = FILL_EDGE_PX // 2
    weight = np.zeros(hole.shape, dtype=np.float32)
    for step in range(FILL_EDGE_PX, half, -1):
        weight[grow(hole, step)] = (FILL_EDGE_PX + 1 - step) / (half + 1)
    weight[grow(hole, half)] = 1.0
    return weight


def filled_from_edit(picture: np.ndarray, hole: np.ndarray, edited: np.ndarray) -> np.ndarray:
    """The ``filled`` picture for ``make_drag_clip`` from the masked edit's result.

    ``edited`` is checked against the request first (its size, and unchanged away from the mask), so a picture of
    something else is refused, not blended in.  Further than ``FILL_EDGE_PX`` from the hole the result is ``picture``.
    """

    request = edit_request(picture, hole)
    check_fill(request.source, request.mask, edited, edge_px=EDIT_EDGE_PX)
    height, width = picture.shape[:2]
    small = Image.fromarray(edited).resize((width, height), Image.Resampling.LANCZOS)
    weight = _weight(hole.astype(bool))[:, :, None]
    mixed = np.asarray(small, dtype=np.float32) * weight + picture * (1.0 - weight)
    filled: np.ndarray = np.where(weight > 0, np.rint(mixed), picture).astype(np.uint8)
    return filled


__all__ = [
    "EDIT_DENOISE",
    "EDIT_EDGE_PX",
    "EDIT_MASK_BLUR",
    "EDIT_ONLY_MASKED",
    "EditRequest",
    "edit_request",
    "edit_size",
    "filled_from_edit",
]
