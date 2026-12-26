"""Uni3C's guide video: the start picture, turned into points by an installed depth model and seen by a moving camera.

Camera coordinates are x right, y down, z forward; the first camera is the origin. Parts no point reaches stay black, which
is what Uni3C's point-cloud renders show for unseen areas. The depth model is Depth Anything V2 small, read from disk; it
runs on the CPU and nothing is downloaded.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path

import numpy as np
from PIL import Image

#: The depth and point-render steps are the app's (UNI3C-MORE-MOVES); this adds the orbit and low-angle paths.
from src.video.camera_guide import (
    DOLLY,
    TRUCK,
    depth_from_disparity,
    eased_share,
    pivot_of,
    render,
)
from src.video.camera_guide import (
    estimate_disparity as app_disparity,
)

#: Camera travel over the clip in degrees (orbit, low angle); dolly and truck travel are the app's.
ORBIT_DEGREES, LOW_DEGREES = 30.0, 22.0
DEPTH_MODEL = Path("D:/StableNew-Assets/a1111-models/StableNewAux/depth-anything-v2-small-hf")


def estimate_disparity(picture: Image.Image, model_dir: Path = DEPTH_MODEL) -> np.ndarray:
    """The app's depth step, with this harness's model folder."""

    return app_disparity(picture, model_dir)


def _look_at(centre: np.ndarray, target: np.ndarray) -> np.ndarray:
    forward = (target - centre) / np.linalg.norm(target - centre)
    right = np.cross((0.0, 1.0, 0.0), forward)
    right /= np.linalg.norm(right)
    return np.column_stack([right, np.cross(forward, right), forward])


def camera_path(move: str, count: int, pivot: float) -> list[tuple[np.ndarray, np.ndarray]]:
    """``(rotation, centre)`` of each frame (rotation is camera to world), easing in and out from the first camera."""

    target = np.array([0.0, 0.0, pivot])
    path = []
    for index in range(count):
        share = eased_share(index, count)
        rotation = np.eye(3)
        if move in ("dolly_in", "dolly_out"):
            sign = 1.0 if move == "dolly_in" else -1.0
            centre = np.array([0.0, 0.0, sign * DOLLY * pivot * share])
        elif move in ("truck_left", "truck_right"):
            sign = -1.0 if move == "truck_left" else 1.0
            centre = np.array([sign * TRUCK * pivot * share, 0.0, 0.0])
        elif move == "orbit_left":
            angle = math.radians(ORBIT_DEGREES * share)
            centre = target + pivot * np.array([-math.sin(angle), 0.0, -math.cos(angle)])
            rotation = _look_at(centre, target)
        elif move == "low_angle":
            angle = math.radians(LOW_DEGREES * share)
            centre = target + pivot * np.array([0.0, math.sin(angle), -math.cos(angle)])
            rotation = _look_at(centre, target)
        else:
            raise ValueError(f"no camera path for {move!r}")
        path.append((rotation, centre))
    return path


def write_guide_frames(
    picture: Image.Image,
    move: str,
    count: int,
    folder: Path,
    *,
    estimate: Callable[[Image.Image], np.ndarray] = estimate_disparity,
) -> list[Path]:
    """``count`` PNG frames of the move in ``folder``; the first is the picture itself."""

    colours = np.asarray(picture.convert("RGB"))
    depth = depth_from_disparity(estimate(picture))
    folder.mkdir(parents=True, exist_ok=True)
    frames = []
    for index, (rotation, centre) in enumerate(camera_path(move, count, pivot_of(depth))):
        shown = colours if index == 0 else render(colours, depth, rotation, centre)
        target = folder / f"{index:05d}.png"
        Image.fromarray(shown).save(target, compress_level=1)
        frames.append(target)
    return frames
