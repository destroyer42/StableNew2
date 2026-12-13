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


def _magnified(picture: Image.Image, scale: float, head: Sequence[float]) -> np.ndarray:
    """``picture`` magnified by ``scale`` about the head's centre, at the same size."""

    if scale == 1.0:
        return np.asarray(picture, dtype=np.float64)
    step, cx, cy = 1.0 / scale, float(head[0]), float(head[1])
    matrix = (step, 0.0, cx - step * cx, 0.0, step, cy - step * cy)
    moved = picture.transform(
        picture.size, Image.Transform.AFFINE, matrix, resample=Image.Resampling.BICUBIC
    )
    return np.asarray(moved, dtype=np.float64)


def _low_pass(picture: np.ndarray, sigma: float) -> np.ndarray:
    """A Gaussian blur of each channel, edges repeated."""

    reach = max(int(3 * sigma), 1)
    weights = np.exp(-0.5 * (np.arange(-reach, reach + 1) / sigma) ** 2)
    weights /= weights.sum()
    for axis in (0, 1):
        width = [(0, 0)] * picture.ndim
        width[axis] = (reach, reach)
        padded = np.pad(picture, width, mode="edge")
        length = picture.shape[axis]
        picture = sum(
            weight * np.take(padded, np.arange(start, start + length), axis=axis)
            for start, weight in enumerate(weights)
        )
    return picture


def paste_head(
    handoff: Image.Image,
    edited: Image.Image,
    head: Sequence[float],
    paste: Mapping[str, Any],
) -> tuple[Image.Image, dict[str, Any]]:
    """The hand-off frame with the edited head area pasted in, and what was done.

    Two optional settings, both off unless the plan asks (CONT-6 does, CONT-5 does not): ``scales`` also tries the edit
    slightly larger or smaller and keeps the size whose ring matches best; ``tone_sigma`` (a share of the head's width)
    gives the pasted area the hand-off's own broad colour and shading, keeping the edit's detail, instead of one offset.
    """

    base = np.asarray(handoff.convert("RGB"), dtype=np.float64)
    height, width = base.shape[:2]
    sized = edited.convert("RGB").resize((width, height), Image.LANCZOS)
    scales = [float(v) for v in paste.get("scales") or (1.0,)]
    tone_sigma = float(paste.get("tone_sigma") or 0.0) * float(head[2])
    versions = [(scale, _magnified(sized, scale, head)) for scale in scales]
    tried: list[float] = []
    for aligned, shrink in ((ALIGNED_FULL, 1.0), (ALIGNED_INNER, float(paste["inner_scale"]))):
        area = [head[0], head[1], head[2] * shrink, head[3] * shrink]
        radius = radius_map(height, width, area)
        ring = (radius >= float(paste["ring_inner"])) & (radius <= float(paste["ring_outer"]))
        fits = [
            (
                *best_shift(
                    base,
                    version,
                    ring,
                    max_shift=int(paste["max_shift"]),
                    max_colour_offset=float(paste["max_colour_offset"]),
                ),
                scale,
                version,
            )
            for scale, version in versions
        ]
        # ties go to the size nearest the edit's own
        difference, shift, offset, scale, version = min(
            fits, key=lambda fit: (fit[0], abs(fit[3] - 1.0))
        )
        tried.append(round(difference, 2))
        if difference > float(paste["max_ring_difference"]):
            continue
        inner, outer = float(paste["feather_inner"]), float(paste["feather_outer"])
        alpha = np.clip((outer - radius) / (outer - inner), 0.0, 1.0)[..., None]
        moved = _shifted(version, shift)
        if tone_sigma:
            moved = moved - _low_pass(moved, tone_sigma) + _low_pass(base, tone_sigma)
        else:
            moved = moved + offset
        out = np.rint(base * (1.0 - alpha) + np.clip(moved, 0.0, 255.0) * alpha).astype(np.uint8)
        changed = float(np.abs(out.astype(np.float64) - base)[radius <= inner].mean())
        record = {
            "aligned": aligned,
            "shift": list(shift),
            "ring_difference": tried,
            "colour_offset": [round(float(v), 1) for v in offset],
            "mean_change_inside": round(changed, 2),
        }
        if "scales" in paste:
            record["scale"] = scale
        if tone_sigma:
            record["tone_sigma_px"] = round(tone_sigma, 1)
        return Image.fromarray(out, "RGB"), record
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
