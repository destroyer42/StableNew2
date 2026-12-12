"""The redraw arm's paste-back: only the head area of the edited still goes into the hand-off frame (CPU only).

The edit comes back at its own size, possibly moved by a few pixels and toned a little differently. It is scaled to the
frame, shifted to match a ring around the head, colour matched by that ring, and pasted through a soft ellipse, so clothes,
setting and motion carry on from exactly the hand-off's pixels. If the ring cannot be matched the head moved: a smaller
ellipse is tried, then nothing is pasted.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

ALIGNED_FULL = "full"
ALIGNED_INNER = "inner"
NOT_APPLIED = "not_applied"


def radius_map(height: int, width: int, head: Sequence[float]) -> np.ndarray:
    """Each pixel's distance from the head centre in units of the head ellipse (1.0 on its edge)."""

    cx, cy, rx, ry = (float(v) for v in head)
    y, x = np.mgrid[0:height, 0:width]
    return np.sqrt(((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2)


def best_shift(
    base: np.ndarray,
    edited: np.ndarray,
    ring: np.ndarray,
    *,
    max_shift: int,
    max_colour_offset: float,
) -> tuple[float, tuple[int, int], np.ndarray]:
    """``(ring difference, (dx, dy), colour offset)`` of the shift whose ring matches the hand-off best."""

    height, width = ring.shape
    ys, xs = np.nonzero(ring)
    if not len(ys):
        raise ValueError("the ring around the head area is empty")
    wanted = base[ys, xs]
    best: tuple[float, int, int, np.ndarray] | None = None
    for dy in range(-max_shift, max_shift + 1):
        for dx in range(-max_shift, max_shift + 1):
            seen = edited[np.clip(ys + dy, 0, height - 1), np.clip(xs + dx, 0, width - 1)]
            offset = np.clip(
                wanted.mean(axis=0) - seen.mean(axis=0), -max_colour_offset, max_colour_offset
            )
            difference = float(np.abs(seen + offset - wanted).mean())
            # ties go to the smaller movement
            if best is None or (difference, abs(dx) + abs(dy)) < (
                best[0],
                abs(best[1]) + abs(best[2]),
            ):
                best = (difference, dx, dy, offset)
    assert best is not None
    return best[0], (best[1], best[2]), best[3]


def _shifted(picture: np.ndarray, shift: tuple[int, int]) -> np.ndarray:
    height, width = picture.shape[:2]
    rows = np.clip(np.arange(height) + shift[1], 0, height - 1)
    columns = np.clip(np.arange(width) + shift[0], 0, width - 1)
    return picture[rows][:, columns]


def paste_head(
    handoff: Image.Image,
    edited: Image.Image,
    head: Sequence[float],
    paste: Mapping[str, Any],
) -> tuple[Image.Image, dict[str, Any]]:
    """The hand-off frame with the edited head area pasted in, and what was done."""

    base = np.asarray(handoff.convert("RGB"), dtype=np.float64)
    height, width = base.shape[:2]
    scaled = np.asarray(
        edited.convert("RGB").resize((width, height), Image.LANCZOS), dtype=np.float64
    )
    tried: list[float] = []
    for aligned, scale in ((ALIGNED_FULL, 1.0), (ALIGNED_INNER, float(paste["inner_scale"]))):
        area = [head[0], head[1], head[2] * scale, head[3] * scale]
        radius = radius_map(height, width, area)
        ring = (radius >= float(paste["ring_inner"])) & (radius <= float(paste["ring_outer"]))
        difference, shift, offset = best_shift(
            base,
            scaled,
            ring,
            max_shift=int(paste["max_shift"]),
            max_colour_offset=float(paste["max_colour_offset"]),
        )
        tried.append(round(difference, 2))
        if difference > float(paste["max_ring_difference"]):
            continue
        inner, outer = float(paste["feather_inner"]), float(paste["feather_outer"])
        alpha = np.clip((outer - radius) / (outer - inner), 0.0, 1.0)[..., None]
        toned = np.clip(_shifted(scaled, shift) + offset, 0.0, 255.0)
        out = np.rint(base * (1.0 - alpha) + toned * alpha).astype(np.uint8)
        changed = float(np.abs(out.astype(np.float64) - base)[radius <= inner].mean())
        return Image.fromarray(out, "RGB"), {
            "aligned": aligned,
            "shift": list(shift),
            "ring_difference": tried,
            "colour_offset": [round(float(v), 1) for v in offset],
            "mean_change_inside": round(changed, 2),
        }
    return Image.fromarray(base.astype(np.uint8), "RGB"), {
        "aligned": NOT_APPLIED,
        "ring_difference": tried,
        "mean_change_inside": 0.0,
    }


def redraw_frame(
    handoff_path: Path,
    edited_path: Path,
    target: Path,
    head: Sequence[float],
    paste: Mapping[str, Any],
) -> dict[str, Any]:
    with Image.open(handoff_path) as handoff, Image.open(edited_path) as edited:
        picture, record = paste_head(handoff, edited, head, paste)
    target.parent.mkdir(parents=True, exist_ok=True)
    picture.save(target, format="PNG")
    return record
