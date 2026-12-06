"""The four OpenPose maps of the CL-S1 screen, drawn from the plan's keypoints (no GPU, no preprocessor, no network).

The owner's OpenPose library holds one usable 768x1024 skeleton (the others are a mis-sized duplicate set and a hands-and-feet
normal map), so the harness draws one map per case from COCO-18 keypoints in the plan, in the standard OpenPose colours, on a
768x1024 black canvas (the screen's image size, so the CN-UX geometry advisories find nothing to say). The decoded pixels are
pinned by SHA-256 (``pixels_sha256``): PNG bytes can differ between encoders, the pixels cannot.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

#: COCO-18 order: nose, neck, R shoulder, R elbow, R wrist, L shoulder, L elbow, L wrist, R hip, R knee, R ankle, L hip,
#: L knee, L ankle, R eye, L eye, R ear, L ear.
KEYPOINT_COUNT = 18
LIMBS = (
    (1, 2),
    (1, 5),
    (2, 3),
    (3, 4),
    (5, 6),
    (6, 7),
    (1, 8),
    (8, 9),
    (9, 10),
    (1, 11),
    (11, 12),
    (12, 13),
    (1, 0),
    (0, 14),
    (14, 16),
    (0, 15),
    (15, 17),
)
COLORS = (
    (255, 0, 0),
    (255, 85, 0),
    (255, 170, 0),
    (255, 255, 0),
    (170, 255, 0),
    (85, 255, 0),
    (0, 255, 0),
    (0, 255, 85),
    (0, 255, 170),
    (0, 255, 255),
    (0, 170, 255),
    (0, 85, 255),
    (0, 0, 255),
    (85, 0, 255),
    (170, 0, 255),
    (255, 0, 255),
    (255, 0, 170),
    (255, 0, 85),
)
STICK_WIDTH = 7
JOINT_RADIUS = 7
LIMB_BRIGHTNESS = 0.6
_ELLIPSE_STEPS = 32


class PoseSpecError(ValueError):
    """A pose in the plan is malformed (wrong count, a point outside the canvas)."""


def _check(keypoints: Sequence[Sequence[float]], size: Sequence[int]) -> list[tuple[float, float]]:
    if len(keypoints) != KEYPOINT_COUNT:
        raise PoseSpecError(
            f"a pose needs {KEYPOINT_COUNT} keypoints, this one has {len(keypoints)}"
        )
    width, height = int(size[0]), int(size[1])
    points = []
    for index, point in enumerate(keypoints):
        if len(point) != 2:
            raise PoseSpecError(f"keypoint {index} is not an (x, y) pair")
        x, y = float(point[0]), float(point[1])
        if not (0 <= x < width and 0 <= y < height):
            raise PoseSpecError(
                f"keypoint {index} ({x:g}, {y:g}) is outside the {width}x{height} canvas"
            )
        points.append((x, y))
    return points


def _limb_polygon(
    a: tuple[float, float], b: tuple[float, float], half_width: float
) -> list[tuple[float, float]]:
    """The tapered ellipse OpenPose draws between two joints (major axis the limb, minor axis the stick width)."""

    cx, cy = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    major = math.hypot(a[0] - b[0], a[1] - b[1]) / 2
    angle = math.atan2(b[1] - a[1], b[0] - a[0])
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    polygon = []
    for step in range(_ELLIPSE_STEPS):
        theta = 2 * math.pi * step / _ELLIPSE_STEPS
        ex, ey = major * math.cos(theta), half_width * math.sin(theta)
        polygon.append((cx + ex * cos_a - ey * sin_a, cy + ex * sin_a + ey * cos_a))
    return polygon


def render_pose(keypoints: Sequence[Sequence[float]], size: Sequence[int]) -> Image.Image:
    """An RGB OpenPose body map: coloured limbs at 60% brightness, full-colour joints, on black."""

    points = _check(keypoints, size)
    image = Image.new("RGB", (int(size[0]), int(size[1])), (0, 0, 0))
    draw = ImageDraw.Draw(image)
    for index, (start, end) in enumerate(LIMBS):
        color = tuple(round(channel * LIMB_BRIGHTNESS) for channel in COLORS[index])
        draw.polygon(_limb_polygon(points[start], points[end], STICK_WIDTH / 2), fill=color)
    for index, (x, y) in enumerate(points):
        draw.ellipse(
            (
                x - JOINT_RADIUS / 2,
                y - JOINT_RADIUS / 2,
                x + JOINT_RADIUS / 2,
                y + JOINT_RADIUS / 2,
            ),
            fill=COLORS[index],
        )
    return image


def pixels_sha256(image: Image.Image) -> str:
    """SHA-256 of the decoded RGB pixels (independent of the PNG encoder)."""

    rgb = image.convert("RGB")
    digest = hashlib.sha256()
    digest.update(f"{rgb.width}x{rgb.height}:".encode("ascii"))
    digest.update(rgb.tobytes())
    return digest.hexdigest()


def write_pose_library(
    poses: Mapping[str, Mapping[str, Any]], size: Sequence[int], library: Path
) -> dict[str, str]:
    """Draw every pose into ``library`` (the harness's own OpenPose folder), refusing any whose pixels differ from the plan.

    Returns ``pose id -> file name``.
    """

    library.mkdir(parents=True, exist_ok=True)
    problems: list[str] = []
    written: dict[str, str] = {}
    for pose_id, spec in poses.items():
        image = render_pose(spec["keypoints"], size)
        digest = pixels_sha256(image)
        if digest != spec["pixels_sha256"]:
            problems.append(
                f"{pose_id}: the drawn pixels are {digest[:12]}..., the plan names {spec['pixels_sha256'][:12]}..."
            )
            continue
        target = library / spec["file"]
        image.save(target, format="PNG")
        written[pose_id] = spec["file"]
    if problems:
        raise PoseSpecError("; ".join(problems))
    return written


def advisories(
    library: Path, files: Mapping[str, str], target: Sequence[int]
) -> dict[str, tuple[str, ...]]:
    """The CN-UX advisories (name/size mismatch, byte-identical twin, aspect mismatch, not pose-like) per pose file.

    An empty result means every map passes the geometry checks the Prompt tab and Preview apply.
    """

    from types import SimpleNamespace

    from src.conditioning.pose_advisories import library_advisories, read_file_facts

    entries, facts = [], {}
    for name in files.values():
        path = library / name
        entries.append(
            SimpleNamespace(identity=name, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        )
        found = read_file_facts(path)
        if found is not None:
            facts[name] = found
    found_all = library_advisories(
        entries, facts, target=(int(target[0]), int(target[1])), pose_expected=True
    )
    unreadable = {entry.identity for entry in entries} - set(facts)
    result = {name: tuple(a.code for a in items) for name, items in found_all.items()}
    for name in unreadable:
        result[name] = (*result.get(name, ()), "unreadable")
    return result


__all__ = [
    "LIMBS",
    "PoseSpecError",
    "advisories",
    "pixels_sha256",
    "render_pose",
    "write_pose_library",
]
