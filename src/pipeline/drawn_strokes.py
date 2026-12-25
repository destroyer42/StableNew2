"""PHONE-PICTURE-TOOLS: a drawing made over a picture on the phone, checked and turned into an edit mask.

A drawing is strokes, never pixels: ``{"v": 1, "strokes": [{"tool", "size", "points": [[x, y], ...]}]}``. A point is a
fraction of the UPRIGHT picture's width and height; ``size`` is the stroke's thickness as a fraction of its shorter side.
A pixel belongs to a stroke when its centre is within half the thickness of the line through the points, so the mask is
exact at the picture's own size. ``static/core/kit/draw.js`` draws the same rule on the phone and keeps the same limits.
"""

from __future__ import annotations

import io
import json
import math
from collections.abc import Mapping, Sequence
from typing import Any

MAX_STROKES = 60
MAX_POINTS = 4000
MAX_BYTES = 24 * 1024
MAX_THICKNESS = 0.25
BRUSH = "brush"
ERASE = "erase"
MASK_TOOLS = frozenset({BRUSH, ERASE})


def _fraction(value: Any, high: float = 1.0) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= high


def checked_drawing(value: Any) -> dict[str, Any]:
    """``value`` as a drawing within the limits, or ``ValueError``."""

    if not isinstance(value, Mapping) or set(value) != {"v", "strokes"} or value["v"] != 1:
        raise ValueError("This is not a drawing.")
    strokes = value["strokes"]
    if not isinstance(strokes, list) or not 1 <= len(strokes) <= MAX_STROKES:
        raise ValueError("A drawing has 1 to 60 strokes.")
    points = 0
    for stroke in strokes:
        if (
            not isinstance(stroke, Mapping)
            or set(stroke) != {"tool", "size", "points"}
            or stroke["tool"] not in MASK_TOOLS
            or not _fraction(stroke["size"], MAX_THICKNESS)
            or stroke["size"] == 0
            or not isinstance(stroke["points"], list)
            or not stroke["points"]
        ):
            raise ValueError("A stroke of this drawing is not valid.")
        points += len(stroke["points"])
        for point in stroke["points"]:
            if not isinstance(point, list) or len(point) != 2 or not all(map(_fraction, point)):
                raise ValueError("A point of this drawing is not on the picture.")
    if points > MAX_POINTS or len(json.dumps(value, separators=(",", ":"))) > MAX_BYTES:
        raise ValueError("This drawing is too long.")
    return {"v": 1, "strokes": [dict(stroke) for stroke in strokes]}


def _covered(points: Sequence[Sequence[float]], radius: float, width: int, height: int) -> Any:
    """Which pixels are within ``radius`` of the line through ``points`` (in pixels), as a boolean array.

    Around one straight piece that area is convex, so each row of it is one run: the widest reach of its two round ends
    and of the band between them. Runs are added as +1 and -1 and summed along the rows, whatever the piece's size.
    """

    import numpy as np

    edges = np.zeros((height, width + 1), dtype=np.int32)
    pieces = list(zip(points, points[1:], strict=False)) or [(points[0], points[0])]
    for (ax, ay), (bx, by) in pieces:
        first = max(math.ceil(min(ay, by) - radius - 0.5), 0)
        last = min(math.floor(max(ay, by) + radius - 0.5), height - 1)
        if first > last:
            continue
        rows = np.arange(first, last + 1)
        middle = rows + 0.5
        left = np.full(rows.shape, np.inf)
        right = np.full(rows.shape, -np.inf)
        for x, y in ((ax, ay), (bx, by)):
            reach = np.sqrt(np.maximum(radius**2 - (middle - y) ** 2, 0))
            inside = np.abs(middle - y) <= radius
            left = np.where(inside, np.minimum(left, x - reach), left)
            right = np.where(inside, np.maximum(right, x + reach), right)
        length = math.hypot(bx - ax, by - ay)
        if length:
            nx, ny = -(by - ay) / length * radius, (bx - ax) / length * radius
            corners = [
                (ax + nx, ay + ny),
                (bx + nx, by + ny),
                (bx - nx, by - ny),
                (ax - nx, ay - ny),
            ]
            for (px, py), (qx, qy) in zip(corners, corners[1:] + corners[:1], strict=True):
                if py == qy:
                    continue  # level with the rows: its ends are on the two edges beside it
                across = px + (middle - py) / (qy - py) * (qx - px)
                inside = (middle >= min(py, qy)) & (middle <= max(py, qy))
                left = np.where(inside, np.minimum(left, across), left)
                right = np.where(inside, np.maximum(right, across), right)
        some = left <= right
        start = np.clip(np.ceil(left[some] - 0.5), 0, width).astype(np.int64)
        end = np.clip(np.floor(right[some] - 0.5) + 1, 0, width).astype(np.int64)
        kept = start < end
        edges[rows[some][kept], start[kept]] += 1  # one run per row: no index repeats
        edges[rows[some][kept], end[kept]] -= 1
    return np.cumsum(edges[:, :-1], axis=1) > 0


def draw_mask(
    drawing: Mapping[str, Any], size: tuple[int, int], *, keep_painted: bool = False
) -> bytes:
    """The edit mask as a grayscale PNG of ``size``: white changes, black stays. ``ValueError`` when nothing is painted.

    ``keep_painted`` turns it round, as the mask editor's "Keep the painted part" does.
    """

    import numpy as np
    from PIL import Image

    width, height = size
    mask = np.zeros((height, width), dtype=np.uint8)
    for stroke in checked_drawing(drawing)["strokes"]:
        points = [(x * width, y * height) for x, y in stroke["points"]]
        covered = _covered(points, stroke["size"] * min(size) / 2, width, height)
        mask[covered] = 0 if stroke["tool"] == ERASE else 255
    if not mask.any():
        raise ValueError(f"Paint over the part to {'keep' if keep_painted else 'change'} first.")
    if keep_painted:
        mask = 255 - mask
    out = io.BytesIO()
    Image.fromarray(mask).save(out, format="PNG")
    return out.getvalue()


__all__ = [
    "BRUSH",
    "ERASE",
    "MAX_BYTES",
    "MAX_POINTS",
    "MAX_STROKES",
    "checked_drawing",
    "draw_mask",
]
