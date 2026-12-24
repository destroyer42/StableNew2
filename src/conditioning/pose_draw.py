"""The app's own OpenPose pictures: 6 body poses x head angles, drawn from COCO-18 keypoints (REFPACK-POSE-SET).

Ported from ``tools/qualification/char_lib_cls1/poses.py`` (the renderer) and the ref-pack pilot's keypoint rule. Nothing is
downloaded and no GPU or preprocessor is used: a picture is a pure function of ``(body, head angle, size)``. At the default
768x1024 each of the 90 pictures is pinned by the SHA-256 of its decoded pixels (``pose_draw_pins.json``; PNG bytes can differ
between encoders, pixels cannot). Other sizes are deterministic but unpinned (see ``canvas_keypoints``): on a square or landscape
canvas the figure keeps its proportions and is centred; on a portrait canvas each axis is scaled to the canvas.

Head angles: ``yaw`` in degrees (positive turns the nose to image-right, as in the pilot) and ``pitch`` (positive looks up).
A pose id reads ``<body>_yaw<NN>`` (``m`` marks a negative yaw) plus ``_pitchu15`` / ``_pitchd15`` for a pitched head.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

DEFAULT_SIZE = (768, 1024)
BASE_SIZE = DEFAULT_SIZE
MIN_SIDE = 256
MAX_SIDE = 2048
KEYPOINT_COUNT = 18
LIMBS = (
    (1, 2), (1, 5), (2, 3), (3, 4), (5, 6), (6, 7), (1, 8), (8, 9), (9, 10),
    (1, 11), (11, 12), (12, 13), (1, 0), (0, 14), (14, 16), (0, 15), (15, 17),
)  # fmt: skip
COLORS = (
    (255, 0, 0), (255, 85, 0), (255, 170, 0), (255, 255, 0), (170, 255, 0), (85, 255, 0),
    (0, 255, 0), (0, 255, 85), (0, 255, 170), (0, 255, 255), (0, 170, 255), (0, 85, 255),
    (0, 0, 255), (85, 0, 255), (170, 0, 255), (255, 0, 255), (255, 0, 170), (255, 0, 85),
)  # fmt: skip
STICK_WIDTH = 7
JOINT_RADIUS = 7
LIMB_BRIGHTNESS = 0.6
_ELLIPSE_STEPS = 32
_HEAD_RADIUS = 42.0

#: Body pose id -> the words the picker shows.
BODIES: dict[str, str] = {
    "stand": "Stand relaxed",
    "apose": "A-pose",
    "wave": "Wave (one hand raised)",
    "walk": "Walking step",
    "seated": "Seated",
    "threeq": "Three-quarter body",
}
YAWS = (0, 15, -15, 30, -30, 45, -45, 60, -60, 90, -90)
#: ``(yaw, pitch)`` pairs, in picker order: eleven yaw-only angles then pitch +-15 at yaw 0 and 30 (15 in all; the design's "13" miscounted).
ANGLES: tuple[tuple[int, int], ...] = (
    (0, 0), (15, 0), (-15, 0), (30, 0), (-30, 0), (45, 0), (-45, 0), (60, 0), (-60, 0), (90, 0), (-90, 0),
    (0, 15), (0, -15), (30, 15), (30, -15),
)  # fmt: skip
PINS_FILE = Path(__file__).with_name("pose_draw_pins.json")


class PoseDrawError(ValueError):
    """A body, angle or size that is not part of the set (or a drawing that no longer matches its pin)."""


def angle_id(yaw: int, pitch: int = 0) -> str:
    text = f"yaw{'m' if yaw < 0 else ''}{abs(yaw):02d}"
    if pitch:
        text += f"_pitch{'u' if pitch > 0 else 'd'}{abs(pitch)}"
    return text


def angle_words(yaw: int, pitch: int = 0) -> str:
    words = (
        "head straight"
        if yaw == 0
        else f"head turned {abs(yaw)} degrees {'right' if yaw > 0 else 'left'}"
    )
    if pitch:
        words += f", looking {'up' if pitch > 0 else 'down'} {abs(pitch)} degrees"
    return words


def pose_id(body: str, yaw: int = 0, pitch: int = 0) -> str:
    return f"{body}_{angle_id(yaw, pitch)}"


def all_ids() -> tuple[tuple[str, int, int], ...]:
    return tuple((body, yaw, pitch) for body in BODIES for yaw, pitch in ANGLES)


def check_size(size: Sequence[int]) -> tuple[int, int]:
    try:
        width, height = int(size[0]), int(size[1])
    except (TypeError, ValueError, IndexError) as exc:
        raise PoseDrawError("size must be (width, height)") from exc
    if not (MIN_SIDE <= width <= MAX_SIDE and MIN_SIDE <= height <= MAX_SIDE):
        raise PoseDrawError(f"each side must be {MIN_SIDE}-{MAX_SIDE} pixels, not {width}x{height}")
    return width, height


def keypoints(body: str, yaw: int = 0, pitch: int = 0) -> list[list[float]]:
    """COCO-18 keypoints on the 768x1024 base canvas (person's right is image-left).

    Head points sit on a sphere of radius 42 px turned by ``yaw``; the far eye and ear stay just behind the nose line so all 18
    points exist for the renderer. ``pitch`` lifts (up) or lowers the face points, the ears by less.
    """

    if body not in BODIES:
        raise PoseDrawError(f"unknown body pose {body!r}")
    cx, hy, radius = 384.0, 205.0, _HEAD_RADIUS
    neck, sho, hip, legs = 292.0, 306.0, 580.0, ((760.0, 940.0), (760.0, 940.0))
    half_sho, half_hip, knee_dx, ankle_dx = 66.0, 40.0, 42.0, 44.0
    if body == "stand":
        arms = [[cx - 78, 430.0], [cx - 74, 545.0], [cx + 78, 430.0], [cx + 74, 545.0]]
    elif body == "apose":
        arms = [[cx - 112, 420.0], [cx - 160, 535.0], [cx + 112, 420.0], [cx + 160, 535.0]]
    elif body == "wave":
        arms = [[cx - 120, 380.0], [cx - 100, 250.0], [cx + 78, 430.0], [cx + 74, 545.0]]
    elif body == "walk":
        arms = [[cx - 70, 430.0], [cx - 50, 540.0], [cx + 92, 424.0], [cx + 112, 530.0]]
    elif body == "seated":
        hy, neck, sho, hip = 269.0, 356.0, 370.0, 636.0
        arms = [[cx - 80, 480.0], [cx - 40, 580.0], [cx + 80, 480.0], [cx + 40, 580.0]]
        knee_dx, ankle_dx, legs = 88.0, 48.0, ((716.0, 916.0), (716.0, 916.0))
    else:  # threeq: the body turned about 45 degrees, shoulders and hips foreshortened
        half_sho, half_hip, knee_dx, ankle_dx = 44.0, 26.0, 28.0, 30.0
        arms = [[cx - 52, 432.0], [cx - 42, 546.0], [cx + 60, 428.0], [cx + 74, 540.0]]
    rknee, rank = legs[0]
    lknee, lank = legs[1]
    if body == "walk":
        rknee, rank, lknee, lank = 752.0, 930.0, 748.0, 912.0
        rkx, rax, lkx, lax = cx - 30, cx - 66, cx + 58, cx + 104
    else:
        rkx, rax, lkx, lax = cx - knee_dx, cx - ankle_dx, cx + knee_dx, cx + ankle_dx
    lift = math.sin(math.radians(pitch)) * radius

    def head(azimuth: float, drop: float, weight: float) -> list[float]:
        return [cx + radius * math.sin(math.radians(azimuth)), hy + drop - lift * weight]

    t = float(yaw)
    nose, reye, leye = head(t, 14, 1.0), head(t - 28, -2, 1.0), head(t + 28, -2, 1.0)
    rear, lear = head(t - 90, 10, 0.4), head(t + 90, 10, 0.4)
    relb, rwri, lelb, lwri = arms
    return [
        nose, [cx, neck], [cx - half_sho, sho], relb, rwri, [cx + half_sho, sho], lelb, lwri,
        [cx - half_hip, hip], [rkx, rknee], [rax, rank], [cx + half_hip, hip], [lkx, lknee], [lax, lank],
        reye, leye, rear, lear,
    ]  # fmt: skip


def canvas_keypoints(
    body: str, yaw: int = 0, pitch: int = 0, size: Sequence[int] = DEFAULT_SIZE
) -> list[list[float]]:
    """``keypoints`` placed on a ``size`` canvas: where ``draw`` puts them.

    Square and landscape: one scale for both axes (the height decides), centred left to right, so the figure is not stretched
    and keeps the base canvas's margins. Portrait (height above width): each axis fills the canvas, as it always has.
    """

    width, height = check_size(size)
    sx, sy = width / BASE_SIZE[0], height / BASE_SIZE[1]
    dx = 0.0
    if width >= height:
        sx, dx = sy, (width - BASE_SIZE[0] * sy) / 2
    return [
        [min(x * sx + dx, width - 0.001), min(y * sy, height - 0.001)]
        for x, y in keypoints(body, yaw, pitch)
    ]


def _limb_polygon(
    a: tuple[float, float], b: tuple[float, float], half_width: float
) -> list[tuple[float, float]]:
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


def render_keypoints(
    points: Sequence[Sequence[float]], size: Sequence[int], stroke_scale: float = 1.0
) -> Image.Image:
    """An RGB OpenPose body map: limbs at 60% brightness, full-colour joints, on black (same drawing as the qualification tool)."""

    width, height = check_size(size) if stroke_scale != 1.0 else (int(size[0]), int(size[1]))
    if len(points) != KEYPOINT_COUNT:
        raise PoseDrawError(f"a pose needs {KEYPOINT_COUNT} keypoints, this one has {len(points)}")
    pts = []
    for index, point in enumerate(points):
        x, y = float(point[0]), float(point[1])
        if not (0 <= x < width and 0 <= y < height):
            raise PoseDrawError(
                f"keypoint {index} ({x:g}, {y:g}) is outside the {width}x{height} canvas"
            )
        pts.append((x, y))
    stick, joint = STICK_WIDTH * stroke_scale, JOINT_RADIUS * stroke_scale
    image = Image.new("RGB", (width, height), (0, 0, 0))
    draw = ImageDraw.Draw(image)
    for index, (start, end) in enumerate(LIMBS):
        color = tuple(round(channel * LIMB_BRIGHTNESS) for channel in COLORS[index])
        draw.polygon(_limb_polygon(pts[start], pts[end], stick / 2), fill=color)
    for index, (x, y) in enumerate(pts):
        draw.ellipse(
            (x - joint / 2, y - joint / 2, x + joint / 2, y + joint / 2), fill=COLORS[index]
        )
    return image


def pixels_sha256(image: Image.Image) -> str:
    """SHA-256 of the decoded RGB pixels (independent of the PNG encoder)."""

    rgb = image.convert("RGB")
    digest = hashlib.sha256()
    digest.update(f"{rgb.width}x{rgb.height}:".encode("ascii"))
    digest.update(rgb.tobytes())
    return digest.hexdigest()


def load_pins() -> dict[str, str]:
    return dict(json.loads(PINS_FILE.read_text(encoding="utf-8"))["pixels_sha256"])


def draw(
    body: str, yaw: int = 0, pitch: int = 0, size: Sequence[int] = DEFAULT_SIZE
) -> Image.Image:
    """One picture. At 768x1024 its pixels must equal the pin, or ``PoseDrawError``."""

    width, height = check_size(size)
    points = canvas_keypoints(body, yaw, pitch, (width, height))
    default = (width, height) == DEFAULT_SIZE
    stroke = min(width / BASE_SIZE[0], height / BASE_SIZE[1])
    image = render_keypoints(points, (width, height), 1.0 if default else stroke)
    if default:
        pin = load_pins().get(pose_id(body, yaw, pitch))
        if pin is not None and pixels_sha256(image) != pin:
            raise PoseDrawError(
                f"{pose_id(body, yaw, pitch)}: the drawn pixels differ from the pinned ones"
            )
    return image


def library_name(body: str, yaw: int, pitch: int, size: Sequence[int]) -> str:
    """The picture's library identity: names the pose and angle, and the size when it is not the default."""

    width, height = check_size(size)
    tail = "" if (width, height) == DEFAULT_SIZE else f"_{width}x{height}"
    return f"{APP_MADE_FOLDER}/refpack_{pose_id(body, yaw, pitch)}{tail}.png"


APP_MADE_FOLDER = "app_made"
APP_MADE_SOURCE = "app_made"


@dataclass(frozen=True, slots=True)
class PoseSelection:
    bodies: tuple[str, ...]
    angles: tuple[tuple[int, int], ...]
    size: tuple[int, int] = DEFAULT_SIZE

    def items(self) -> tuple[tuple[str, int, int], ...]:
        return tuple((b, y, p) for b in self.bodies for y, p in self.angles)


def selection(
    bodies: Iterable[str] | None = None,
    angles: Iterable[Sequence[int]] | None = None,
    size: Sequence[int] = DEFAULT_SIZE,
) -> PoseSelection:
    """A checked, ordered, de-duplicated choice; ``None`` means everything. Raises ``PoseDrawError`` on anything else."""

    chosen_b = tuple(dict.fromkeys(BODIES if bodies is None else bodies))
    for body in chosen_b:
        if body not in BODIES:
            raise PoseDrawError(f"unknown body pose {body!r}")
    raw = ANGLES if angles is None else tuple((int(a[0]), int(a[1])) for a in angles)
    chosen_a = tuple(dict.fromkeys(raw))
    for angle in chosen_a:
        if angle not in ANGLES:
            raise PoseDrawError(f"head angle yaw {angle[0]} pitch {angle[1]} is not in the set")
    if not chosen_b or not chosen_a:
        raise PoseDrawError("choose at least one body pose and one head angle")
    # Canonical order (the set's own), so a phone and the PC asking for the same things make the same set.
    order_b = [b for b in BODIES if b in chosen_b]
    order_a = [a for a in ANGLES if a in chosen_a]
    return PoseSelection(tuple(order_b), tuple(order_a), check_size(size))


__all__ = [
    "ANGLES",
    "APP_MADE_FOLDER",
    "APP_MADE_SOURCE",
    "BODIES",
    "DEFAULT_SIZE",
    "PoseDrawError",
    "PoseSelection",
    "all_ids",
    "angle_id",
    "angle_words",
    "canvas_keypoints",
    "draw",
    "keypoints",
    "library_name",
    "load_pins",
    "pixels_sha256",
    "pose_id",
    "render_keypoints",
    "selection",
]
