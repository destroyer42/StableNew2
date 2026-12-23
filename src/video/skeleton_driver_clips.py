"""Driver clips drawn in code: keyframed body movements as stick-figure videos (SKELETON-DRIVER-TRIAL).

A movement is a set of keyframed tracks on a small jointed figure (fixed bone lengths, feet planted by leg solving, body
turned in depth and seen straight on). Each frame becomes COCO-18 keypoints, drawn by the app's one pose renderer
(``reference_map.pose.render_pose``) and written as H.264 at quantizer 0. No person, face or background is in the clip, no detector,
model or GPU is used, and the same movement and size give the same keypoints, pixels and, with the same FFmpeg, file.

Axes: x to the picture's right, y down, z towards the viewer. The person faces the viewer, so their right is picture-left.
Positive yaw turns the nose to picture-right, as in ``pose_draw``.
"""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

import numpy as np

from src.conditioning.reference_map.pose import KEYPOINTS, PosePerson, render_pose
from src.utils.atomic_io import atomic_publish_bytes

SCHEMA: Final = "stablenew.skeleton-driver-clip.v1"
FRAMES: Final = 121
FPS: Final = 24
BASE_SIZE: Final = (768, 1024)
MIN_SIDE: Final = 256
MAX_SIDE: Final = 2048
POINT_NAMES: Final = (
    "nose", "neck", "right_shoulder", "right_elbow", "right_wrist", "left_shoulder", "left_elbow", "left_wrist",
    "right_hip", "right_knee", "right_ankle", "left_hip", "left_knee", "left_ankle",
    "right_eye", "left_eye", "right_ear", "left_ear",
)  # fmt: skip
#: Where each COCO-18 point sits in the renderer's 133-point person; the neck (None) is derived from the shoulders there.
_WHOLEBODY_INDEX: Final = (0, None, 6, 8, 10, 5, 7, 9, 12, 14, 16, 11, 13, 15, 2, 1, 4, 3)

_CENTRE_X, _GROUND_Y = 384.0, 940.0
_HIP_Y, _HALF_HIP = 580.0, 40.0
_SHOULDER_RISE, _HALF_SHOULDER = 274.0, 66.0
_HEAD_RISE, _HEAD_RADIUS = 375.0, 42.0
_HALF_STANCE = 44.0
_THIGH = _SHIN = 180.5
_UPPER_ARM, _FOREARM = 124.0, 115.0
_ENCODE_TIMEOUT_SECONDS = 120
#: The format every driver form (and a phone) accepts; the RGB flavour of H.264 is refused as a driver.
PIXEL_FORMAT: Final = "yuv420p"

Track = tuple[tuple[int, float], ...]
Point = tuple[float, float, float]

#: Every joint setting and its value when standing at rest. Angles in degrees, distances in base-canvas pixels.
#: ``*_arm`` / ``*_forearm``: angle out to the side from hanging down; ``*_forward``: how far it points at the viewer.
REST: Final[Mapping[str, float]] = {
    "x": 0.0, "yaw": 0.0, "drop": 0.0, "back": 0.0, "lean": 0.0,
    "r_arm": 9.0, "r_arm_forward": 0.0, "r_forearm": 3.0, "r_forearm_forward": 8.0,
    "l_arm": 9.0, "l_arm_forward": 0.0, "l_forearm": 3.0, "l_forearm_forward": 8.0,
    "r_foot_x": 0.0, "r_foot_yaw": 0.0, "r_lift": 0.0,
    "l_foot_x": 0.0, "l_foot_yaw": 0.0, "l_lift": 0.0,
}  # fmt: skip


class SkeletonClipError(ValueError):
    """The movement, size or keypoints cannot be drawn, or the clip could not be written."""


@dataclass(frozen=True, slots=True)
class Movement:
    movement_id: str
    label: str
    tracks: Mapping[str, Track] = field(default_factory=dict)


def _lift(*windows: tuple[int, int]) -> Track:
    keys: list[tuple[int, float]] = []
    for start, end in windows:
        keys += [(start, 0.0), ((start + end) // 2, 22.0), (end, 0.0)]
    return tuple(keys)


def _wave_track() -> Track:
    swings = tuple((38 + 8 * n, 152.0 if n % 2 else 202.0) for n in range(7))
    return ((6, 3.0), (32, 175.0), *swings, (116, 3.0))


MOVEMENTS: Final[Mapping[str, Movement]] = {
    m.movement_id: m
    for m in (
        Movement(
            "pace_left",
            "One pace to the picture's left",
            {
                "x": ((18, 0.0), (72, -110.0)),
                "drop": ((18, 0.0), (45, 12.0), (72, 0.0)),
                "r_foot_x": ((18, 0.0), (42, -110.0)),
                "r_lift": _lift((18, 42)),
                "l_foot_x": ((48, 0.0), (72, -110.0)),
                "l_lift": _lift((48, 72)),
                "r_arm": ((18, 9.0), (45, 16.0), (72, 9.0)),
                "l_arm": ((18, 9.0), (45, 16.0), (72, 9.0)),
            },
        ),
        Movement(
            "turn_around",
            "Turn around to face away",
            {
                "yaw": ((20, 0.0), (92, 180.0)),
                "drop": ((20, 0.0), (32, 3.0), (80, 3.0), (92, 0.0)),
                "l_foot_yaw": ((20, 0.0), (32, 45.0), (50, 45.0), (62, 135.0), (80, 135.0), (92, 180.0)),
                "l_lift": _lift((20, 32), (50, 62), (80, 92)),
                "r_foot_yaw": ((34, 0.0), (46, 90.0), (65, 90.0), (77, 180.0)),
                "r_lift": _lift((34, 46), (65, 77)),
            },
        ),
        Movement(
            "sit_down",
            "Sit down",
            {
                "drop": ((24, 0.0), (78, 165.0)),
                "back": ((24, 0.0), (78, -165.0)),
                "lean": ((24, 0.0), (54, 32.0), (84, 4.0)),
                "r_arm_forward": ((30, 0.0), (84, 28.0)),
                "l_arm_forward": ((30, 0.0), (84, 28.0)),
                "r_forearm_forward": ((30, 8.0), (84, 72.0)),
                "l_forearm_forward": ((30, 8.0), (84, 72.0)),
            },
        ),
        Movement(
            "wave",
            "Wave with one hand",
            {
                "r_arm": ((6, 9.0), (32, 45.0), (88, 45.0), (116, 9.0)),
                # The hand comes up in front of the body, so it also stays inside a narrow picture.
                "r_forearm_forward": ((6, 8.0), (19, 65.0), (32, 8.0), (88, 8.0), (102, 65.0), (116, 8.0)),
                "r_forearm": _wave_track(),
            },
        ),
    )
}  # fmt: skip


def last_key(movement: Movement) -> int:
    """The frame the movement has ended by, at its own speed."""

    return max(track[-1][0] for track in movement.tracks.values())


def _value(track: Track, frame: float) -> float:
    """The track at ``frame``: eased between keys, held before the first and after the last."""

    if frame <= track[0][0]:
        return track[0][1]
    for (start, a), (end, b) in zip(track, track[1:], strict=False):
        if frame <= end:
            t = (frame - start) / (end - start)
            return a + (b - a) * t * t * (3.0 - 2.0 * t)
    return track[-1][1]


def _turned(x: float, z: float, yaw: float) -> tuple[float, float]:
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    return x * c + z * s, z * c - x * s


def _knee(hip: Point, ankle: Point, yaw: float) -> Point:
    """The knee between hip and ankle at the fixed thigh and shin lengths, bent the way the body faces."""

    h, a = np.array(hip), np.array(ankle)
    reach = float(np.linalg.norm(a - h))
    if not 1.0 < reach <= _THIGH + _SHIN:
        raise SkeletonClipError(f"a leg cannot span {reach:.1f} px between hip and foot")
    along = (a - h) / reach
    facing = np.array([math.sin(math.radians(yaw)), 0.0, math.cos(math.radians(yaw))])
    bend = facing - along * float(facing @ along)
    bend /= float(np.linalg.norm(bend))
    half = reach / 2.0  # thigh and shin are equally long
    knee = h + along * half + bend * math.sqrt(max(0.0, _THIGH**2 - half**2))
    return float(knee[0]), float(knee[1]), float(knee[2])


def joints(settings: Mapping[str, float]) -> tuple[list[Point], list[bool]]:
    """The 18 joints in depth and whether the viewer sees each, on the base canvas."""

    unknown = set(settings) - set(REST)
    if unknown:
        raise SkeletonClipError(f"unknown joint settings: {', '.join(sorted(unknown))}")
    p = {**REST, **settings}
    yaw, root_x, hip_y = p["yaw"], _CENTRE_X + p["x"], _HIP_Y + p["drop"]
    lean = math.radians(p["lean"])

    def place(x: float, rise: float, z: float) -> Point:
        """A point of the upper body: ``rise`` above the hips, leaned forward about them, then turned with the body."""

        px, pz = _turned(x, p["back"] + rise * math.sin(lean) + z, yaw)
        return root_x + px, hip_y - rise * math.cos(lean), pz

    def limb(start: Point, side: int, out: float, forward: float, length: float) -> Point:
        o, f = math.radians(out), math.radians(forward)
        dx, dz = _turned(side * math.sin(o) * math.cos(f), math.sin(f), yaw)
        return (
            start[0] + length * dx,
            start[1] + length * math.cos(o) * math.cos(f),
            start[2] + length * dz,
        )

    def head(azimuth: float, drop: float) -> Point:
        a = math.radians(azimuth)
        return place(_HEAD_RADIUS * math.sin(a), _HEAD_RISE - drop, _HEAD_RADIUS * math.cos(a))

    parts: dict[str, Point] = {}
    for name, key, side in (("right", "r", -1), ("left", "l", 1)):
        shoulder = place(side * _HALF_SHOULDER, _SHOULDER_RISE, 0.0)
        elbow = limb(shoulder, side, p[f"{key}_arm"], p[f"{key}_arm_forward"], _UPPER_ARM)
        wrist = limb(elbow, side, p[f"{key}_forearm"], p[f"{key}_forearm_forward"], _FOREARM)
        hip = place(side * _HALF_HIP, 0.0, 0.0)
        fx, fz = _turned(side * _HALF_STANCE, 0.0, p[f"{key}_foot_yaw"])
        ankle = (_CENTRE_X + p[f"{key}_foot_x"] + fx, _GROUND_Y - p[f"{key}_lift"], fz)
        parts |= {
            f"{name}_shoulder": shoulder, f"{name}_elbow": elbow, f"{name}_wrist": wrist,
            f"{name}_hip": hip, f"{name}_knee": _knee(hip, ankle, yaw), f"{name}_ankle": ankle,
            f"{name}_eye": head(side * 28.0, -2.0), f"{name}_ear": head(side * 90.0, 10.0),
        }  # fmt: skip
    parts["nose"] = head(0.0, 14.0)
    a, b = parts["right_shoulder"], parts["left_shoulder"]
    parts["neck"] = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2)
    # The face disappears as the head turns away; an ear stays visible a little past side-on.
    hidden = {
        name
        for name, azimuth, limit in (
            ("nose", 0.0, -0.1), ("right_eye", -28.0, -0.1), ("left_eye", 28.0, -0.1),
            ("right_ear", -90.0, -0.4), ("left_ear", 90.0, -0.4),
        )
        if math.cos(math.radians(yaw + azimuth)) < limit
    }  # fmt: skip
    return [parts[name] for name in POINT_NAMES], [name not in hidden for name in POINT_NAMES]


def check_size(size: Sequence[int]) -> tuple[int, int]:
    width, height = int(size[0]), int(size[1])
    if not all(MIN_SIDE <= side <= MAX_SIDE and side % 2 == 0 for side in (width, height)):
        raise SkeletonClipError(
            f"each side must be an even number from {MIN_SIDE} to {MAX_SIDE}, not {width}x{height}"
        )
    return width, height


def movement_keypoints(
    movement: Movement,
    size: Sequence[int] = BASE_SIZE,
    frames: int = FRAMES,
    *,
    speed: float = 1.0,
) -> list[list[list[float]]]:
    """``frames`` poses of 18 ``[x, y, score]`` points; the figure keeps its proportions, centred, at any size.

    ``speed`` above 1 plays the movement quicker, so all of it fits a shorter clip."""

    width, height = check_size(size)
    scale = min(width / BASE_SIZE[0], height / BASE_SIZE[1])
    dx, dy = (width - BASE_SIZE[0] * scale) / 2, (height - BASE_SIZE[1] * scale) / 2
    poses = []
    for frame in range(frames):
        points, shown = joints(
            {k: _value(track, frame * speed) for k, track in movement.tracks.items()}
        )
        poses.append(
            [
                [round(x * scale + dx, 2), round(y * scale + dy, 2), 1.0 if seen else 0.0]
                for (x, y, _z), seen in zip(points, shown, strict=True)
            ]
        )
    return poses


def pose_person(pose: Sequence[Sequence[float]]) -> PosePerson:
    """The 18 points as the person the app's pose code works with."""

    if len(pose) != len(POINT_NAMES):
        raise SkeletonClipError(f"a pose needs {len(POINT_NAMES)} points, this one has {len(pose)}")
    points, scores = np.zeros((KEYPOINTS, 2)), np.zeros(KEYPOINTS)
    for index, (x, y, score) in zip(_WHOLEBODY_INDEX, pose, strict=True):
        if index is not None:
            points[index], scores[index] = (x, y), score
    return PosePerson(points, scores)


def render_frame(pose: Sequence[Sequence[float]], size: Sequence[int]) -> np.ndarray:
    """One RGB frame through the app's pose renderer; a point with a low score is left out."""

    return render_pose([pose_person(pose)], int(size[0]), int(size[1]))[0]


def _encode_command(
    ffmpeg: str | Path, size: tuple[int, int], fps: int, destination: Path
) -> list[str]:
    """Raw RGB frames on stdin to one MP4: one thread and no metadata, so the bytes repeat."""

    return [
        str(ffmpeg), "-v", "error", "-hide_banner",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-video_size", f"{size[0]}x{size[1]}", "-framerate", str(fps), "-i", "pipe:0",
        "-an", "-map_metadata", "-1", "-c:v", "libx264", "-qp", "0", "-preset", "medium", "-threads", "1",
        "-pix_fmt", PIXEL_FORMAT, "-fflags", "+bitexact", "-flags:v", "+bitexact", "-y", "-f", "mp4", str(destination),
    ]  # fmt: skip


def write_clip(
    poses: Sequence[Sequence[Sequence[float]]],
    size: Sequence[int],
    destination: Path,
    *,
    ffmpeg: str | Path,
    clip_id: str,
    label: str,
    source: str,
    fps: int = FPS,
) -> dict[str, Any]:
    """Write ``destination`` (mp4) and its keypoint record beside it (.json); returns the record.

    An existing clip or record is never replaced.
    """

    width, height = check_size(size)
    destination = Path(destination)
    record_path = destination.with_suffix(".json")
    if not poses:
        raise SkeletonClipError("a clip needs at least one pose")
    for path in (destination, record_path):
        if path.exists():
            raise SkeletonClipError(f"{path.name} already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    frames = [render_frame(pose, (width, height)).tobytes() for pose in poses]
    pixels = hashlib.sha256()
    for frame in frames:
        pixels.update(frame)
    with tempfile.TemporaryDirectory(prefix="stablenew-skeleton-") as directory:
        partial = Path(directory) / "clip.mp4"
        done = subprocess.run(
            _encode_command(ffmpeg, (width, height), fps, partial),
            input=b"".join(frames),
            capture_output=True,
            timeout=_ENCODE_TIMEOUT_SECONDS,
            check=False,
        )
        if done.returncode or not partial.is_file():
            detail = done.stderr.decode("utf-8", errors="replace").strip()[-400:]
            raise SkeletonClipError(f"FFmpeg could not write the clip: {detail}")
        data = partial.read_bytes()
    record = {
        "schema": SCHEMA,
        "clip_id": clip_id,
        "label": label,
        "source": source,
        "width": width,
        "height": height,
        "fps": fps,
        "frames": len(poses),
        "points": list(POINT_NAMES),
        "pixels_sha256": pixels.hexdigest(),
        "clip_sha256": hashlib.sha256(data).hexdigest(),
        "poses": [[list(point) for point in pose] for pose in poses],
    }
    atomic_publish_bytes(destination, data)
    text = json.dumps(record, separators=(",", ":")) + "\n"
    atomic_publish_bytes(record_path, text.encode("utf-8"))
    return record


def write_movement(
    movement_id: str, folder: Path, *, ffmpeg: str | Path, size: Sequence[int] = BASE_SIZE
) -> dict[str, Any]:
    """One of ``MOVEMENTS`` as ``<movement_id>_<width>x<height>.mp4`` plus its keypoint record."""

    movement = MOVEMENTS.get(movement_id)
    if movement is None:
        raise SkeletonClipError(f"unknown movement {movement_id!r}")
    width, height = check_size(size)
    return write_clip(
        movement_keypoints(movement, (width, height)),
        (width, height),
        Path(folder) / f"{movement_id}_{width}x{height}.mp4",
        ffmpeg=ffmpeg,
        clip_id=movement_id,
        label=movement.label,
        source="keyframes",
    )


__all__ = [
    "BASE_SIZE",
    "FPS",
    "FRAMES",
    "MOVEMENTS",
    "POINT_NAMES",
    "REST",
    "SCHEMA",
    "Movement",
    "SkeletonClipError",
    "check_size",
    "joints",
    "last_key",
    "movement_keypoints",
    "pose_person",
    "render_frame",
    "write_clip",
    "write_movement",
]
