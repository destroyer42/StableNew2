"""JOIN-CAM: the camera movement on each side of a clip join, and how to carry it into the next clip.

A motion-driven clip starts from one carried frame, so it cannot know the camera was moving, and the picture stops dead
at the join. :func:`measure` reads the background's movement from a run of frames, :func:`plan_treatment` turns the two
sides of a join into plain recordable data, and :func:`apply_treatment` moves and enlarges the new clip's frames to
match. The first frame is never changed. Deterministic for fixed frames; nothing here reads or writes a file.
Frames are 8-bit arrays, grey or BGR, all of one size. OpenCV is an optional extra (``svd``), so only reading and
moving frames loads it; planning needs NumPy alone. ``join_camera_step`` runs it on a finished segment
(measured results: ``tools/qualification/join_camera/README.md``).

Movement is the background's movement *in the picture*: ``pan`` is positive when the content moves right, ``tilt`` when
it moves down, ``zoom`` when it grows, ``roll`` when it turns clockwise. All are per second, so clips at different frame
rates compare.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any, Final

import numpy as np

PLAN_SCHEMA: Final = "stablenew.join_camera.v1"
#: What a plan says to do. Only ``carry_on`` changes a frame.
CARRY_ON: Final = "carry_on"
NOT_NEEDED: Final = "not_needed"
CANNOT_TELL: Final = "cannot_tell"
CANNOT_CARRY: Final = "cannot_carry"

#: No feature is taken from the middle of the picture, between these fractions of its width, at any height: a person
#: (a close-up's head included, which reaches the top edge) usually fills it. The two side strips are the background.
PERSON_ZONE: Final = (0.2, 0.8)
#: No patch of this many pixels square gives more than this many features, so one finely textured thing (hair, a
#: cape, a flame) cannot outvote the plain background around it.
CELL: Final = 48
PER_CELL: Final = 6
#: Fewer agreeing background points than this and a frame pair says nothing.
MIN_INLIERS: Final = 25
#: A run of frames is trusted when this share of its frame pairs gave a fit, this share of the tracked points agreed
#: in the typical pair, and the pairs tell one story: their typical distance from the run's speed is at most
#: ``MAX_SPREAD_SHARE`` of that speed (or the jump floor, when the camera is nearly still). Agreement is set low
#: because a moving camera in a deep scene moves near and far things differently.
MIN_FITTED_SHARE: Final = 0.6
MIN_AGREEMENT: Final = 0.25
MAX_SPREAD_SHARE: Final = 0.75
#: The span the speed at the join is read from.
JOIN_SECONDS: Final = 0.5
#: A change of background speed below this (pixels per second, at 480 pixels wide) is left alone: a chosen value,
#: not one a viewing has set.
JUMP_FLOOR: Final = 8.0
REFERENCE_WIDTH: Final = 480.0
#: How long the carried movement takes to stop.
EASE_SECONDS: Final = 1.0
MIN_EASE_SECONDS: Final = 0.5
#: The most a frame is enlarged to hide the edges the movement uncovers: a tenth, which loses 17% of the picture.
MAX_SCALE: Final = 1.10


@dataclass(frozen=True)
class Step:
    """The background's movement from one frame to the next, at the picture's centre."""

    dx: float
    dy: float
    log_scale: float
    roll: float
    inliers: int
    agreement: float


@dataclass(frozen=True)
class Movement:
    """The background's movement per second over a run of frames, and how far it can be trusted."""

    pan: float
    tilt: float
    zoom: float
    roll: float
    #: Share of frame pairs that gave a fit, and the typical share of tracked points agreeing with it.
    fitted: float
    agreement: float
    #: The typical distance of one frame pair's speed from the window's, in pixels per second.
    spread: float
    #: The frames' size, which the speeds are in pixels of.
    width: int
    height: int

    @property
    def velocity(self) -> tuple[float, float, float, float]:
        return (self.pan, self.tilt, self.zoom, self.roll)

    @property
    def trusted(self) -> bool:
        whole = speed(self.velocity, self.width, self.height)
        allowed = max(JUMP_FLOOR * self.width / REFERENCE_WIDTH, MAX_SPREAD_SHARE * whole)
        return (
            self.fitted >= MIN_FITTED_SHARE
            and self.agreement >= MIN_AGREEMENT
            and self.spread <= allowed
        )


def _grey(frame: np.ndarray) -> np.ndarray:
    import cv2

    return frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)


def background_mask(height: int, width: int) -> np.ndarray:
    """255 where a feature may be taken: the two sides outside :data:`PERSON_ZONE`."""

    left, right = PERSON_ZONE
    mask = np.full((height, width), 255, np.uint8)
    mask[:, int(left * width) : int(right * width)] = 0
    return mask


def _features(grey: np.ndarray) -> np.ndarray:
    """The strongest corners at the sides of the picture, spread over it; shaped as optical flow wants them."""

    import cv2

    found = cv2.goodFeaturesToTrack(grey, 3000, 0.005, 5, mask=background_mask(*grey.shape))
    kept: list[np.ndarray] = []
    used: dict[tuple[int, int], int] = {}
    for point in [] if found is None else found.reshape(-1, 2):
        cell = (int(point[0]) // CELL, int(point[1]) // CELL)
        if used.get(cell, 0) < PER_CELL:
            used[cell] = used.get(cell, 0) + 1
            kept.append(point)
    return np.array(kept, np.float32).reshape(-1, 1, 2)


def measure_step(first: np.ndarray, second: np.ndarray) -> Step | None:
    """The background's movement from ``first`` to ``second``, or ``None`` when it cannot be read.

    Corners at the sides of the picture are followed forwards and back again; a shift, turn and enlargement is fitted to
    those that come home, and the points that disagree (the person, mostly) are voted out.
    """

    import cv2

    a, b = _grey(first), _grey(second)
    height, width = a.shape
    corners = _features(a)
    if len(corners) < MIN_INLIERS:
        return None
    forward, found, _ = cv2.calcOpticalFlowPyrLK(
        a, b, corners, corners.copy(), winSize=(21, 21), maxLevel=3
    )
    back, found_back, _ = cv2.calcOpticalFlowPyrLK(
        b, a, forward, forward.copy(), winSize=(21, 21), maxLevel=3
    )
    drift = np.linalg.norm((back - corners).reshape(-1, 2), axis=1)
    good = (found.ravel() == 1) & (found_back.ravel() == 1) & (drift < 0.5)
    if int(good.sum()) < MIN_INLIERS:
        return None
    start, end = corners.reshape(-1, 2)[good], forward.reshape(-1, 2)[good]
    matrix, inlier = cv2.estimateAffinePartial2D(
        start, end, method=cv2.RANSAC, ransacReprojThreshold=1.0, maxIters=4000, confidence=0.999
    )
    if matrix is None or int(inlier.sum()) < MIN_INLIERS:
        return None
    centre = np.array([(width - 1) / 2.0, (height - 1) / 2.0])
    moved = matrix[:, :2] @ centre + matrix[:, 2] - centre
    return Step(
        dx=float(moved[0]),
        dy=float(moved[1]),
        log_scale=math.log(math.hypot(matrix[0, 0], matrix[1, 0])),
        roll=math.atan2(matrix[1, 0], matrix[0, 0]),
        inliers=int(inlier.sum()),
        agreement=float(inlier.sum()) / len(start),
    )


def speed(velocity: Sequence[float], width: int, height: int) -> float:
    """One number for a movement (``pan, tilt, zoom, roll``): the root mean square speed of the picture's points, in
    pixels per second."""

    pan, tilt, zoom, roll = velocity
    radius_squared = (width * width + height * height) / 12.0
    return math.sqrt(pan * pan + tilt * tilt + (zoom * zoom + roll * roll) * radius_squared)


def measure(frames: Sequence[np.ndarray], fps: float) -> Movement | None:
    """The background's movement over ``frames`` (the median of its frame pairs), or ``None`` when no pair gave a fit."""

    if len(frames) < 2 or fps <= 0:
        return None
    steps = [measure_step(a, b) for a, b in zip(frames, frames[1:], strict=False)]
    fits = [s for s in steps if s is not None]
    if not fits:
        return None
    values = np.array([[s.dx, s.dy, s.log_scale, s.roll] for s in fits]) * fps
    pan, tilt, zoom, roll = (float(v) for v in np.median(values, axis=0))
    height, width = frames[0].shape[:2]
    off = [speed(row - (pan, tilt, zoom, roll), width, height) for row in values]
    return Movement(
        pan=pan,
        tilt=tilt,
        zoom=zoom,
        roll=roll,
        fitted=len(fits) / len(steps),
        agreement=float(np.median([s.agreement for s in fits])),
        spread=float(np.median(off)),
        width=width,
        height=height,
    )


def measure_join(
    parent: Sequence[np.ndarray], parent_fps: float, clip: Sequence[np.ndarray], clip_fps: float
) -> tuple[Movement | None, Movement | None]:
    """The movement over the last :data:`JOIN_SECONDS` of ``parent`` (its cut, ending at the hand-off) and over the
    first of ``clip`` (the new clip's shown frames)."""

    last = round(JOIN_SECONDS * parent_fps) + 1
    first = round(JOIN_SECONDS * clip_fps) + 1
    return measure(parent[-last:], parent_fps), measure(clip[:first], clip_fps)


def _cover(width: int, height: int, scale: float, roll: float, dx: float, dy: float) -> float:
    """How much more a moved frame must be enlarged, about its centre, for no edge to show."""

    half = np.array([(width - 1) / 2.0, (height - 1) / 2.0])
    corners = half * np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]])
    cosine, sine = math.cos(roll), math.sin(roll)
    turn_back = np.array([[cosine, sine], [-sine, cosine]])
    # A corner q of the enlarged frame shows the point turn_back @ (q / extra - (dx, dy)) / scale of the clip's
    # frame, which must lie within ``half``: a linear limit on 1 / extra for each corner and axis.
    slope = corners @ turn_back.T
    limit = scale * half + np.sign(slope) * (turn_back @ (dx, dy))
    moving = np.abs(slope) > 1e-9
    shrink = min(1.0, float(np.min(limit[moving] / np.abs(slope[moving]))))
    return 1.0 / max(shrink, 0.25)


def _path(
    velocity: Sequence[float], ease: float, fps: float, width: int, height: int, count: int
) -> list[tuple[float, float, float, float]]:
    """``(dx, dy, scale, roll)`` of each frame: the movement running on and slowing evenly to a stop over ``ease``
    seconds, then held. The first frame is never moved, and the enlargement never goes back."""

    pan, tilt, zoom, roll = velocity
    path, extra = [], 1.0
    for index in range(count):
        t = min(index / fps, ease)
        gone = t - t * t / (2.0 * ease)
        dx, dy, scale, turn = pan * gone, tilt * gone, math.exp(zoom * gone), roll * gone
        extra = max(extra, _cover(width, height, scale, turn, dx, dy))
        path.append((dx * extra, dy * extra, scale * extra, turn))
    return path


def plan_treatment(before: Movement | None, after: Movement | None, fps: float) -> dict[str, Any]:
    """What to do with the new clip (``fps`` frames a second), as plain data to be recorded with the join.

    The share of the movement carried on, and how long it takes to stop, are the ones that leave the smallest jump at
    the join without enlarging the picture past :data:`MAX_SCALE`. The jump counts the enlargement the movement forces,
    which is a zoom the camera before the join did not make. A treatment that would not take at least
    :data:`JUMP_FLOOR` off the jump is not worth the picture it costs.
    """

    plan: dict[str, Any] = {
        "schema": PLAN_SCHEMA,
        "action": CANNOT_TELL,
        "reason": "The camera could not be read as one steady movement on both sides of the join.",
        "fps": float(fps),
        "before": None if before is None else asdict(before),
        "after": None if after is None else asdict(after),
    }
    if before is None or after is None or not (before.trusted and after.trusted) or fps <= 0:
        return plan
    width, height = before.width, before.height
    plan.update(width=width, height=height)
    change = [b - a for b, a in zip(before.velocity, after.velocity, strict=True)]
    jump = speed(change, width, height)
    plan["jump"] = round(jump, 2)
    floor = JUMP_FLOOR * width / REFERENCE_WIDTH
    if jump < floor:
        plan.update(action=NOT_NEEDED, reason="The camera moves about the same on both sides.")
        return plan
    best: tuple[float, float, float, float] | None = None
    steps = round((EASE_SECONDS - MIN_EASE_SECONDS) / 0.05)
    for share in (number / 40.0 for number in range(1, 41)):
        velocity = [value * share for value in change]
        for step in range(steps + 1):
            ease = EASE_SECONDS - 0.05 * step
            path = _path(velocity, ease, fps, width, height, math.ceil(ease * fps) + 1)
            if path[-1][2] <= MAX_SCALE:
                break
        else:
            continue
        dx, dy, scale, turn = path[1]
        shown = (dx * fps, dy * fps, math.log(scale) * fps, turn * fps)
        left = speed([c - s for c, s in zip(change, shown, strict=True)], width, height)
        if best is None or left < best[0]:
            best = (left, share, ease, path[-1][2])
    if best is None or jump - best[0] < floor:
        plan.update(
            action=CANNOT_CARRY,
            reason="Carrying this movement on would not take a visible amount off the jump.",
        )
        return plan
    left, share, ease, scale = best
    plan.update(
        action=CARRY_ON,
        reason="The camera movement runs on into the new clip and slows to a stop.",
        velocity=[round(value * share, 6) for value in change],
        share=share,
        ease_seconds=round(ease, 3),
        end_scale=round(scale, 4),
        jump_left=round(left, 2),
    )
    return plan


def transforms(plan: dict[str, Any], count: int) -> list[np.ndarray]:
    """The 2x3 matrix that moves and enlarges each of ``count`` frames; identities unless the plan carries on."""

    identity = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    if plan.get("schema") != PLAN_SCHEMA:
        raise ValueError(f"Not a {PLAN_SCHEMA} plan.")
    if plan["action"] != CARRY_ON:
        return [identity.copy() for _ in range(count)]
    width, height = plan["width"], plan["height"]
    centre = np.array([(width - 1) / 2.0, (height - 1) / 2.0])
    found = []
    for dx, dy, scale, roll in _path(
        plan["velocity"], plan["ease_seconds"], plan["fps"], width, height, count
    ):
        linear = scale * np.array(
            [[math.cos(roll), -math.sin(roll)], [math.sin(roll), math.cos(roll)]]
        )
        found.append(np.column_stack([linear, centre + (dx, dy) - linear @ centre]))
    return found


def apply_treatment(frames: Sequence[np.ndarray], plan: dict[str, Any]) -> list[np.ndarray]:
    """The new clip's shown frames under ``plan``; a frame the plan does not move is returned as it is."""

    found = []
    for frame, matrix in zip(frames, transforms(plan, len(frames)), strict=True):
        if np.allclose(matrix, ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)), rtol=0.0, atol=1e-9):
            found.append(frame)
            continue
        if frame.shape[:2] != (plan["height"], plan["width"]):
            raise ValueError("The frames are not the size the plan was made for.")
        import cv2

        size = (plan["width"], plan["height"])
        found.append(
            cv2.warpAffine(
                frame, matrix, size, flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REPLICATE
            )
        )
    return found


__all__ = [
    "CANNOT_CARRY",
    "CANNOT_TELL",
    "CARRY_ON",
    "NOT_NEEDED",
    "PLAN_SCHEMA",
    "Movement",
    "Step",
    "apply_treatment",
    "measure",
    "measure_join",
    "measure_step",
    "plan_treatment",
    "speed",
    "transforms",
]
