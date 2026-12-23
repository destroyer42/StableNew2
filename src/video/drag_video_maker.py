"""VIDEO-10A: a rough "drag" video and its mask from a picture, a cut-out and a path.

This is the input StableNewTimeToMove (comfy_nodes/stablenew/stablenew_time_to_move.py) follows, in the style of the
Time-to-Move paper's cut-and-drag (Singer et al., arXiv 2511.08633): the cut-out region of the picture is lifted, the
hole it leaves is filled by nearest-neighbour propagation, and the region is pasted back along ``path``, one position
per frame.  Frame 0 is the picture itself.  The mask of frame ``i`` is where the moved region sits in that frame.

A picture made elsewhere can stand in for the simple fill (``filled``): ``drag_background.py`` prepares one with the
app's masked edit.  It may differ from the picture in the hole and ``FILL_EDGE_PX`` around it, nowhere else.

Pure numpy and deterministic: the same inputs make the same frames.  Frames are ``(H, W, 3)`` uint8 arrays; masks are
``(H, W)`` bool arrays.  Nothing here reads the model or ComfyUI.  Only :func:`write_clip` (mp4 files) and the
command line need ``cv2`` and PIL, imported when they run.
"""

from __future__ import annotations

import argparse
import hashlib
import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

from src.utils.atomic_io import atomic_write_json

Point = tuple[float, float]

#: A filled picture may differ this far (pixels) around the hole: the blended edge of an inpaint.
FILL_EDGE_PX = 8
#: Further out a channel may differ by this much (of 255) ...
FILL_TOLERANCE = 8
#: ... in all but this share of the pixels.  The clip takes the picture's own pixels there in any case.
FILL_OUTLIER_SHARE = 0.001
#: In the hole at least this share must differ by more than ``FILL_TOLERANCE``; else the subject is still in it.
FILL_MIN_CHANGED_SHARE = 0.01

RECORD_NAME = "clip.json"
RECORD_SCHEMA = "stablenew.drag_clip.v1"
FILL_NEAREST = "nearest"
FILL_GIVEN = "given"


class DragRefused(ValueError):
    """The request cannot make a drag video; the message says why."""


@dataclass(frozen=True)
class DragClip:
    frames: list[np.ndarray]
    masks: list[np.ndarray]
    offsets: list[tuple[int, int]]
    #: How the place the region left was filled; ``None`` for a clip not made by :func:`make_drag_clip`.
    background: dict[str, Any] | None = None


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


def grow(mask: np.ndarray, pixels: int) -> np.ndarray:
    """``mask`` (bool ``(H, W)``) grown by ``pixels`` in every direction, square corners."""

    out: np.ndarray = mask.astype(bool)
    for _ in range(pixels):
        out = out | _shift(out, 1, 0, False) | _shift(out, -1, 0, False)
        out = out | _shift(out, 0, 1, False) | _shift(out, 0, -1, False)
    return out


def check_fill(
    picture: np.ndarray, hole: np.ndarray, filled: np.ndarray, *, edge_px: int = FILL_EDGE_PX
) -> dict[str, Any]:
    """The measured numbers of a filled picture that fits; :class:`DragRefused` says why one does not."""

    if filled.dtype != np.uint8 or filled.shape != picture.shape:
        raise DragRefused(
            f"drag: the filled picture must be the picture's size {picture.shape} uint8; "
            f"got {filled.shape} {filled.dtype}"
        )
    off = np.abs(filled.astype(np.int16) - picture.astype(np.int16)).max(axis=2)
    outside = off[~grow(hole, edge_px)]
    outside_share = float((outside > FILL_TOLERANCE).mean()) if outside.size else 0.0
    if outside_share > FILL_OUTLIER_SHARE:
        raise DragRefused(
            f"drag: the filled picture changed outside the hole: {outside_share:.2%} of the pixels more than "
            f"{edge_px} px away differ by more than {FILL_TOLERANCE}/255 (at most {FILL_OUTLIER_SHARE:.1%})"
        )
    hole_share = float((off[hole] > FILL_TOLERANCE).mean())
    if hole_share < FILL_MIN_CHANGED_SHARE:
        raise DragRefused(
            "drag: the filled picture is unchanged in the hole; the subject is still there"
        )
    return {
        "edge_px": edge_px,
        "tolerance": FILL_TOLERANCE,
        "changed_share_outside": round(outside_share, 6),
        "changed_share_in_hole": round(hole_share, 6),
    }


def make_drag_clip(
    picture: np.ndarray,
    cutout: np.ndarray,
    path: Sequence[Point],
    frame_count: int,
    *,
    ease: bool = True,
    filled: np.ndarray | None = None,
) -> DragClip:
    """The drag video: ``cutout`` (bool ``(H, W)``, the region to move) travels along ``path`` (pixel positions).

    The path's first point is where the region starts; later points are where its start position goes, so only the
    differences matter.  ``frame_count`` is usually 4n+1.

    ``filled`` is the picture without the region, made elsewhere: checked by :func:`check_fill` and used in the hole and
    its edge.  Without it the hole gets :func:`fill_hole`.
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
    record: dict[str, Any]
    if filled is None:
        background, record = fill_hole(picture, region), {"fill": FILL_NEAREST}
    else:
        measured = check_fill(picture, region, filled)
        background = np.where(grow(region, FILL_EDGE_PX)[:, :, None], filled, picture)
        pixels = hashlib.sha256(np.ascontiguousarray(filled).tobytes()).hexdigest()
        record = {"fill": FILL_GIVEN, "pixels_sha256": pixels, **measured}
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
    # The edge of a given fill is not the picture's; frame 0 stays the picture itself.
    frames[0] = picture.copy()
    return DragClip(frames, masks, offsets, record)


def with_fill_file(clip: DragClip, path: Path) -> DragClip:
    """``clip`` with the name and SHA-256 of the file its filled picture was read from in the record."""

    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    named = {**(clip.background or {}), "file": path.name, "file_sha256": digest}
    return replace(clip, background=named)


def write_clip(clip: DragClip, out_dir: Path, *, fps: int = 16) -> dict[str, Path]:
    """``drag.mp4``, ``mask.mp4`` (white on black) and ``clip.json`` (how the hole was filled) in ``out_dir``.

    Returns the three paths as ``drag``, ``mask`` and ``record``.
    """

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
    paths["record"] = out_dir / RECORD_NAME
    record = {
        "schema": RECORD_SCHEMA,
        "frames": len(clip.frames),
        "width": width,
        "height": height,
        "background": clip.background,
    }
    atomic_write_json(paths["record"], record, indent=1)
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
    parser.add_argument(
        "--filled",
        type=Path,
        help="the picture without the region, same size (default: a simple fill)",
    )
    args = parser.parse_args(argv)
    from PIL import Image

    picture = np.asarray(Image.open(args.picture).convert("RGB"))
    cutout = np.asarray(Image.open(args.cutout).convert("L")) > 127
    filled = None if args.filled is None else np.asarray(Image.open(args.filled).convert("RGB"))
    try:
        points = [tuple(float(v) for v in item.split(",")) for item in args.path.split(";")]
        clip = make_drag_clip(
            picture,
            cutout,
            points,  # type: ignore[arg-type]
            args.frames,
            ease=not args.no_ease,
            filled=filled,
        )
        if args.filled is not None:
            clip = with_fill_file(clip, args.filled)
    except (ValueError, DragRefused) as exc:
        print(f"drag: {exc}")
        return 2
    for name, path in write_clip(clip, args.out_dir, fps=args.fps).items():
        print(f"{name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
