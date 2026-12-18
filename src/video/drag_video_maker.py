"""VIDEO-10A: a rough "drag" video and its mask from a picture, a cut-out and a path.

This is the input StableNewTimeToMove (comfy_nodes/stablenew/stablenew_time_to_move.py) follows, in the style of the
Time-to-Move paper's cut-and-drag (Singer et al., arXiv 2511.08633): the cut-out region of the picture is lifted, the
hole it leaves is filled by nearest-neighbour propagation, and the region is pasted back along ``path``, one position
per frame.  Frame 0 is the picture itself.  The mask of frame ``i`` is where the moved region sits in that frame.

Pure numpy and deterministic: the same inputs make the same frames.  Frames are ``(H, W, 3)`` uint8 arrays; masks are
``(H, W)`` bool arrays.  Nothing here reads the model or ComfyUI.  Only :func:`write_clip` (mp4 files) and the
command line need ``cv2`` and PIL, imported when they run.
"""

from __future__ import annotations

import argparse
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

Point = tuple[float, float]


class DragRefused(ValueError):
    """The request cannot make a drag video; the message says why."""


@dataclass(frozen=True)
class DragClip:
    frames: list[np.ndarray]
    masks: list[np.ndarray]
    offsets: list[tuple[int, int]]


def _smooth(t: float) -> float:
    return t * t * (3.0 - 2.0 * t)


def sample_path(points: Sequence[Point], frame_count: int, *, ease: bool = True) -> list[Point]:
    """``frame_count`` positions along the polyline ``points``, by arc length; first and last are the end points.

    ``ease`` starts and stops gently (smoothstep over the whole path); off, the speed is constant.
    """

    if frame_count < 2:
        raise DragRefused(f"drag: need at least 2 frames; got {frame_count}")
    if len(points) < 2:
        raise DragRefused("drag: the path needs at least 2 points")
    pts = [(float(x), float(y)) for x, y in points]
    lengths = [math.dist(a, b) for a, b in zip(pts, pts[1:], strict=False)]
    total = sum(lengths)
    if total == 0:
        return [pts[0]] * frame_count
    cumulative = [0.0]
    for length in lengths:
        cumulative.append(cumulative[-1] + length)
    out: list[Point] = []
    for i in range(frame_count):
        t = i / (frame_count - 1)
        target = (_smooth(t) if ease else t) * total
        seg = next(
            (k for k in range(len(lengths)) if target <= cumulative[k + 1]), len(lengths) - 1
        )
        f = 0.0 if lengths[seg] == 0 else min(1.0, (target - cumulative[seg]) / lengths[seg])
        (ax, ay), (bx, by) = pts[seg], pts[seg + 1]
        out.append((ax + (bx - ax) * f, ay + (by - ay) * f))
    return out


def fill_hole(picture: np.ndarray, hole: np.ndarray) -> np.ndarray:
    """``picture`` with the ``hole`` pixels copied from their nearest known neighbour (grown one ring at a time)."""

    out = picture.copy()
    known = ~hole
    if not known.any():
        raise DragRefused(
            "drag: the cut-out covers the whole picture; nothing is left to fill the hole from"
        )
    while not known.all():
        grown = known.copy()
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            src = np.roll(known, (dy, dx), axis=(0, 1))
            src_px = np.roll(out, (dy, dx), axis=(0, 1))
            # np.roll wraps; blank the wrapped edge so a pixel is never filled from the far side.
            if dy:
                src[0 if dy > 0 else -1, :] = False
            if dx:
                src[:, 0 if dx > 0 else -1] = False
            take = src & ~grown
            out[take] = src_px[take]
            grown |= take
        known = grown
    return out


def _shift(array: np.ndarray, dy: int, dx: int, fill: int | bool = 0) -> np.ndarray:
    """``array`` moved by ``(dy, dx)``; what leaves the frame is dropped, what enters is ``fill``."""

    out = np.full_like(array, fill)
    h, w = array.shape[:2]
    ys, yd = (slice(0, h - dy), slice(dy, h)) if dy >= 0 else (slice(-dy, h), slice(0, h + dy))
    xs, xd = (slice(0, w - dx), slice(dx, w)) if dx >= 0 else (slice(-dx, w), slice(0, w + dx))
    if abs(dy) < h and abs(dx) < w:
        out[yd, xd] = array[ys, xs]
    return out


def make_drag_clip(
    picture: np.ndarray,
    cutout: np.ndarray,
    path: Sequence[Point],
    frame_count: int,
    *,
    ease: bool = True,
) -> DragClip:
    """The drag video: ``cutout`` (bool ``(H, W)``, the region to move) travels along ``path`` (pixel positions).

    The path's first point is where the region starts; later points are where its start position goes, so only the
    differences matter.  ``frame_count`` is usually 4n+1.
    """

    if picture.ndim != 3 or picture.shape[2] != 3 or picture.dtype != np.uint8:
        raise DragRefused(
            f"drag: the picture must be (H, W, 3) uint8; got {picture.shape} {picture.dtype}"
        )
    if cutout.shape != picture.shape[:2]:
        raise DragRefused(
            f"drag: the cut-out {cutout.shape} must be the picture's size {picture.shape[:2]}"
        )
    region = cutout.astype(bool)
    if not region.any():
        raise DragRefused("drag: the cut-out is empty")
    positions = sample_path(path, frame_count, ease=ease)
    background = fill_hole(picture, region)
    frames: list[np.ndarray] = []
    masks: list[np.ndarray] = []
    offsets: list[tuple[int, int]] = []
    x0, y0 = positions[0]
    for x, y in positions:
        dx, dy = round(x - x0), round(y - y0)
        moved = _shift(region, dy, dx, fill=False)
        frame = background.copy()
        frame[moved] = _shift(picture, dy, dx)[moved]
        frames.append(frame)
        masks.append(moved)
        offsets.append((dx, dy))
    return DragClip(frames, masks, offsets)


def write_clip(clip: DragClip, out_dir: Path, *, fps: int = 16) -> dict[str, Path]:
    """``drag.mp4`` and ``mask.mp4`` (white on black) in ``out_dir``; returns the two paths."""

    import cv2

    out_dir.mkdir(parents=True, exist_ok=True)
    height, width = clip.frames[0].shape[:2]
    paths = {"drag": out_dir / "drag.mp4", "mask": out_dir / "mask.mp4"}
    for name, frames in (
        ("drag", [f[:, :, ::-1] for f in clip.frames]),
        (
            "mask",
            [np.repeat((m * 255).astype(np.uint8)[:, :, None], 3, axis=2) for m in clip.masks],
        ),
    ):
        writer = cv2.VideoWriter(
            str(paths[name]), cv2.VideoWriter.fourcc(*"mp4v"), fps, (width, height)
        )
        if not writer.isOpened():
            raise DragRefused(f"drag: cannot write {paths[name]}")
        try:
            for frame in frames:
                writer.write(np.ascontiguousarray(frame))
        finally:
            writer.release()
    return paths


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Make a rough drag video and mask (VIDEO-10A).")
    parser.add_argument("picture", type=Path, help="the start picture")
    parser.add_argument(
        "cutout", type=Path, help="a picture of the same size; white = the region to move"
    )
    parser.add_argument(
        "path", help="pixel positions 'x,y;x,y;...' (the region moves by their differences)"
    )
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--frames", type=int, default=81)
    parser.add_argument("--fps", type=int, default=16)
    parser.add_argument("--no-ease", action="store_true")
    args = parser.parse_args(argv)
    from PIL import Image

    picture = np.asarray(Image.open(args.picture).convert("RGB"))
    cutout = np.asarray(Image.open(args.cutout).convert("L")) > 127
    try:
        points = [tuple(float(v) for v in item.split(",")) for item in args.path.split(";")]
        clip = make_drag_clip(picture, cutout, points, args.frames, ease=not args.no_ease)  # type: ignore[arg-type]
    except (ValueError, DragRefused) as exc:
        print(f"drag: {exc}")
        return 2
    for name, path in write_clip(clip, args.out_dir, fps=args.fps).items():
        print(f"{name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
