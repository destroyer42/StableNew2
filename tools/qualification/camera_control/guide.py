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

NEAR, FAR = 1.0, 2.0
VERTICAL_FOV_DEGREES = 50.0
#: Camera travel over the clip, as a share of the distance to the subject (dolly, truck) or in degrees (orbit, low angle).
DOLLY, TRUCK = 0.35, 0.25
ORBIT_DEGREES, LOW_DEGREES = 30.0, 22.0
DEPTH_MODEL = Path("D:/StableNew-Assets/a1111-models/StableNewAux/depth-anything-v2-small-hf")


def estimate_disparity(picture: Image.Image, model_dir: Path = DEPTH_MODEL) -> np.ndarray:
    """Relative inverse depth (larger is nearer), the picture's size. CPU only."""

    import torch
    from transformers import AutoImageProcessor, AutoModelForDepthEstimation

    processor = AutoImageProcessor.from_pretrained(model_dir, local_files_only=True)
    model = AutoModelForDepthEstimation.from_pretrained(model_dir, local_files_only=True).eval()
    inputs = processor(images=picture.convert("RGB"), return_tensors="pt")
    with torch.no_grad():
        predicted = model(**inputs).predicted_depth
    sized = torch.nn.functional.interpolate(
        predicted.unsqueeze(1), size=picture.size[::-1], mode="bicubic", align_corners=False
    )
    return sized.squeeze().numpy().astype(np.float32)


def depth_from_disparity(disparity: np.ndarray) -> np.ndarray:
    """Depth between :data:`NEAR` and :data:`FAR` from a relative disparity (outliers clipped)."""

    low, high = np.percentile(disparity, (1, 99))
    share = np.clip((disparity - low) / max(float(high - low), 1e-6), 0.0, 1.0)
    return 1.0 / (1.0 / FAR + share * (1.0 / NEAR - 1.0 / FAR))


def pivot_of(depth: np.ndarray) -> float:
    """The distance to what is in the middle of the picture."""

    height, width = depth.shape
    return float(
        np.median(depth[height * 3 // 10 : height * 7 // 10, width * 3 // 10 : width * 7 // 10])
    )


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
        t = index / max(count - 1, 1)
        share = t * t * (3 - 2 * t)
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


def render(
    colours: np.ndarray, depth: np.ndarray, rotation: np.ndarray, centre: np.ndarray
) -> np.ndarray:
    """The picture's points seen from a camera; nearer points cover farther ones, holes are black."""

    height, width = depth.shape
    focal = height / (2.0 * math.tan(math.radians(VERTICAL_FOV_DEGREES) / 2.0))
    u, v = np.meshgrid(np.arange(width), np.arange(height))
    points = np.stack(
        [(u - (width - 1) / 2) / focal * depth, (v - (height - 1) / 2) / focal * depth, depth],
        axis=-1,
    ).reshape(-1, 3)
    seen = (points - centre) @ rotation
    front = seen[:, 2] > 0.05
    seen, source = seen[front], colours.reshape(-1, 3)[front]
    x = seen[:, 0] / seen[:, 2] * focal + (width - 1) / 2
    y = seen[:, 1] / seen[:, 2] * focal + (height - 1) / 2
    # each point covers a 2x2 block, so a slightly enlarged view has no pin holes
    base_x, base_y = np.rint(x).astype(int), np.rint(y).astype(int)
    offsets = ((0, 0), (0, 1), (1, 0), (1, 1))
    px = np.concatenate([base_x + dx for dx, _ in offsets])
    py = np.concatenate([base_y + dy for _, dy in offsets])
    exact = np.repeat([1, 0, 0, 0], len(base_x))
    # written far to near, and at one depth a point's own pixel after its neighbours' blocks
    order = np.lexsort((exact, -np.tile(seen[:, 2], len(offsets))))
    px, py, source = px[order], py[order], np.tile(source, (len(offsets), 1))[order]
    inside = (px >= 0) & (px < width) & (py >= 0) & (py < height)
    out = np.zeros_like(colours)
    out[py[inside], px[inside]] = source[inside]
    return out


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
