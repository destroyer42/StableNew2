"""Fit the driver's person over yours from detected points (VUX-10; VIDEO-UX 7.2).

Pure: people and faces come in as data, a suggested ``AlignmentIntent`` comes out.  Nothing here reads a file,
starts a process or imports the GUI.  The fit itself is ``motion_alignment.fit_anchors`` (least squares, uniform
scale and shift); a result outside the transform's limits is refused with its reason, never clamped, and the
mirrored fit is only ever offered, never chosen: mirroring reverses the direction of travel.

Coordinates: your picture's points are target-frame pixels (the prepared source image); the driver's are its own
display pixels, as the anchor fit expects.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from src.conditioning.reference_map import pose
from src.video.motion_alignment import (
    ORIGIN_DETECTED_DWPOSE,
    ORIGIN_DETECTED_FACES,
    AlignmentError,
    AlignmentIntent,
    AnchorPair,
    FitResult,
    FrameSize,
    Rect,
    baseline_scale,
    fit_anchors,
    resolve_alignment,
)

MIN_SCORE = 0.3
#: How many of the driver's first used frames are medianed to steady a noisy one.
DRIVER_FRAMES = 3
#: A mirrored fit is offered when its error is at most this share of the other one's ...
MIRROR_ERROR_RATIO = 0.6
#: ... and lower by at least this many percent of the picture's diagonal.
MIRROR_MIN_GAIN_PERCENT = 1.0
DWPOSE_DETECTOR = f"{pose.METHOD_ID}/{pose.METHOD_VERSION}"
FACE_DETECTOR = "opencv_yunet/yunet_2026may"

NO_DRIVER_PERSON = "Couldn't find a person in the driver; drag the box instead."
NO_SOURCE_PERSON = "Couldn't find a person in your picture; drag the box instead."
NO_SHARED_POINTS = (
    "Your picture and the driver show no body points in common; drag the box instead."
)
FACES_LABEL = "Fitted from faces (less exact)."

#: Anchor kind -> (COCO body joints, whether every one of them is needed).
_ANCHORS: tuple[tuple[str, tuple[int, ...], bool], ...] = (
    ("head", (0, 1, 2, 3, 4), False),  # nose, eyes and ears: whichever both sides show
    ("shoulder_center", (5, 6), True),
    ("left_shoulder", (5,), True),
    ("right_shoulder", (6,), True),
    ("hip_center", (11, 12), True),
    ("feet", (15, 16), True),  # ankle midpoint
)
_KIND_WORDS = {
    "head": "head",
    "shoulder_center": "shoulder centre",
    "left_shoulder": "left shoulder",
    "right_shoulder": "right shoulder",
    "hip_center": "hip centre",
    "feet": "feet",
}
_SWAPPED = {1: 2, 2: 1, 3: 4, 4: 3, 5: 6, 6: 5, 11: 12, 12: 11, 15: 16, 16: 15}
_BODY = 17
_REFUSALS = {
    "degenerate_anchors": "the matched points are too close together to fit a size.",
}


@dataclass(frozen=True, slots=True)
class AutoFit:
    """A suggestion (or the reason there is none).  Nothing changes until the caller applies ``intent``."""

    intent: AlignmentIntent | None
    message: str
    #: Residual error as a percentage of the picture's diagonal (``None`` without a fit or with one point).
    error_percent: float | None = None
    #: The fit with the other Mirror setting, only when it is clearly closer (or the only one that fits).
    alternative: AlignmentIntent | None = None
    alternative_error_percent: float | None = None
    warnings: tuple[str, ...] = ()
    #: Where the person in your picture is, in target pixels (display only).
    outline: Rect | None = None

    @property
    def hint(self) -> str:
        if self.alternative is None:
            return ""
        word = "mirrored" if self.alternative.mirror else "not mirrored"
        if self.intent is None or self.error_percent is None:
            return f"Only fits {word}."
        return (
            f"Closer if {word} (error {_percent(self.alternative_error_percent)} vs "
            f"{_percent(self.error_percent)})"
        )

    @property
    def hint_button(self) -> str:
        if self.alternative is None:
            return ""
        return "Use mirrored" if self.alternative.mirror else "Use unmirrored"

    @property
    def text(self) -> str:
        """The message with its warnings, one per line."""

        return "\n".join((self.message, *self.warnings))


def _percent(value: float | None) -> str:
    if value is None:
        return "?"
    return "under 1%" if value < 0.5 else f"{value:.0f}%"


# --- people ----------------------------------------------------------------------------------------------


def first_used_frames(source_indices: Sequence[int], count: int = DRIVER_FRAMES) -> dict[int, int]:
    """The first ``count`` distinct driver frames the clip uses, in order: ``{source frame: output frame}``.

    ``source_indices`` is the frame plan's, so the window start and the length mode (a lead-in holds the pose that
    actually starts) are already applied."""

    found: dict[int, int] = {}
    for output, source in enumerate(source_indices):
        if source not in found:
            found[source] = output
            if len(found) == count:
                break
    return found


def _confident(person: pose.PosePerson, joint: int) -> bool:
    return bool(person.scores[joint] >= MIN_SCORE and np.isfinite(person.points[joint]).all())


def usable_people(people: Sequence[pose.PosePerson]) -> tuple[pose.PosePerson, ...]:
    """The detections with at least one confident point this fit can use."""

    joints = sorted({j for _kind, group, _all in _ANCHORS for j in group})
    return tuple(p for p in people if any(_confident(p, j) for j in joints))


def _extent(person: pose.PosePerson) -> tuple[float, float, float, float] | None:
    if person.box is not None:
        return person.box
    shown = [person.points[j] for j in range(_BODY) if _confident(person, j)]
    if not shown:
        return None
    points = np.asarray(shown)
    low, high = points.min(axis=0), points.max(axis=0)
    return (float(low[0]), float(low[1]), float(high[0]), float(high[1]))


def prominence(person: pose.PosePerson) -> float:
    """Detection box area times detection score."""

    box = _extent(person)
    if box is None:
        return 0.0
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1]) * float(person.detection_score)


def primary_person(people: Sequence[pose.PosePerson]) -> pose.PosePerson | None:
    usable = usable_people(people)
    return max(usable, key=prominence) if usable else None


def median_person(persons: Sequence[pose.PosePerson]) -> pose.PosePerson:
    """One person from the same person in successive frames: the median per body joint."""

    first = persons[0]
    if len(persons) == 1:
        return first
    points, scores = first.points.copy(), first.scores.copy()
    for joint in range(_BODY):
        scores[joint] = statistics.median(float(p.scores[joint]) for p in persons)
        shown = [p.points[joint] for p in persons if _confident(p, joint)]
        if shown:
            points[joint] = np.median(np.asarray(shown), axis=0)
    return pose.PosePerson(points, scores, first.detection_score, first.box)


def outline_of(people: Sequence[pose.PosePerson], size: FrameSize) -> Rect | None:
    """The box around the most prominent person, trimmed to the picture (display only; never fitted)."""

    person = primary_person(people)
    box = None if person is None else _extent(person)
    if box is None:
        return None
    left, top = max(0.0, box[0]), max(0.0, box[1])
    right, bottom = min(float(size.width), box[2]), min(float(size.height), box[3])
    if right - left < 1 or bottom - top < 1:
        return None
    return Rect(left, top, right, bottom)


# --- the body-point fit ------------------------------------------------------------------------------------


def _mean(person: pose.PosePerson, joints: Sequence[int]) -> tuple[float, float]:
    x, y = np.mean(person.points[list(joints)], axis=0)
    return (float(x), float(y))


def _inside(point: tuple[float, float], size: FrameSize) -> bool:
    return 0.0 <= point[0] <= size.width and 0.0 <= point[1] <= size.height


def anchor_pairs(
    source: pose.PosePerson,
    driver: pose.PosePerson,
    *,
    source_size: FrameSize,
    driver_size: FrameSize,
    mirror: bool,
) -> tuple[AnchorPair, ...]:
    """The body points both sides show with a score of at least ``MIN_SCORE``.

    Under a mirror the driver's left and right are swapped (the fit itself flips x), so your left shoulder is
    matched with the shoulder that appears on the left once the driver is flipped."""

    pairs = []
    for kind, joints, need_all in _ANCHORS:
        partner = {j: _SWAPPED.get(j, j) if mirror else j for j in joints}
        shared = [j for j in joints if _confident(source, j) and _confident(driver, partner[j])]
        if not shared or (need_all and len(shared) < len(joints)):
            continue
        mine = _mean(source, shared)
        theirs = _mean(driver, [partner[j] for j in shared])
        if _inside(mine, source_size) and _inside(theirs, driver_size):
            pairs.append(AnchorPair(kind, mine, theirs))
    return tuple(pairs)


def _error_percent(result: FitResult, target: FrameSize) -> float | None:
    if result.intent is None or result.anchors_used < 2:
        return None
    return 100.0 * result.rms_error / math.hypot(target.width, target.height)


def _refusal(result: FitResult) -> str:
    issue = result.issues[0]
    return f"Couldn't fit: {_REFUSALS.get(issue.code, issue.message)} Drag the box instead."


@dataclass(frozen=True, slots=True)
class _Try:
    intent: AlignmentIntent | None
    error: float | None
    reason: str
    anchors: tuple[AnchorPair, ...]
    issues: tuple[str, ...] = ()


def _try_fit(
    source: pose.PosePerson,
    driver_person: pose.PosePerson,
    *,
    driver: FrameSize,
    target: FrameSize,
    mirror: bool,
) -> _Try:
    anchors = anchor_pairs(
        source, driver_person, source_size=target, driver_size=driver, mirror=mirror
    )
    if not anchors:
        return _Try(None, None, NO_SHARED_POINTS, ())
    result = fit_anchors(anchors, driver=driver, target=target, mirror=mirror)
    if result.intent is None:
        return _Try(None, None, _refusal(result), anchors)
    intent = replace(
        result.intent,
        origin=ORIGIN_DETECTED_DWPOSE,
        fit={
            **(result.intent.fit or {}),
            "detector": DWPOSE_DETECTOR,
            "anchor_kinds": [a.kind for a in anchors],
        },
    )
    try:  # a shift inside the limits can still leave no overlap: refuse that too
        resolve_alignment(intent, driver=driver, target=target)
    except AlignmentError as exc:
        return _Try(None, None, f"Couldn't fit: {exc.message} Drag the box instead.", anchors)
    return _Try(
        intent,
        _error_percent(result, target),
        "",
        anchors,
        tuple(issue.code for issue in result.issues),
    )


def _crowd_warning(count: int) -> tuple[str, ...]:
    if count < 2:
        return ()
    return (f"The driver shows {count} people; the most prominent one was used.",)


def fit_people(
    source_people: Sequence[pose.PosePerson],
    driver_frames: Sequence[Sequence[pose.PosePerson]],
    *,
    driver: FrameSize,
    target: FrameSize,
    mirror: bool = False,
) -> AutoFit:
    """Fit the driver's most prominent person (medianed over its first frames) over yours.

    ``mirror`` is the operator's current setting; the fit keeps it and only offers the other one."""

    outline = outline_of(source_people, target)
    source = primary_person(source_people)
    chosen = [p for p in (primary_person(frame) for frame in driver_frames) if p is not None]
    if not chosen:
        return AutoFit(None, NO_DRIVER_PERSON, outline=outline)
    warnings = _crowd_warning(max(len(usable_people(frame)) for frame in driver_frames))
    if source is None:
        return AutoFit(None, NO_SOURCE_PERSON, warnings=warnings)
    person = median_person(chosen)
    kept = _try_fit(source, person, driver=driver, target=target, mirror=mirror)
    other = _try_fit(source, person, driver=driver, target=target, mirror=not mirror)
    offer = other.intent is not None and (
        kept.intent is None
        or (
            kept.error is not None
            and other.error is not None
            and other.error <= kept.error * MIRROR_ERROR_RATIO
            and kept.error - other.error >= MIRROR_MIN_GAIN_PERCENT
        )
    )
    if kept.intent is None:
        message = kept.reason
    else:
        used = len(kept.anchors)
        names = ", ".join(_KIND_WORDS[a.kind] for a in kept.anchors)
        message = f"Fitted from {used} of {len(_ANCHORS)} body points ({names})."
        if used == 1:
            message += " Only the position was fitted; drag a corner to resize."
        elif {"conflicting_scale", "excessive_error"} & set(kept.issues):
            message += " The points do not agree well; check the overlay."
    return AutoFit(
        kept.intent,
        message,
        error_percent=kept.error,
        alternative=other.intent if offer else None,
        alternative_error_percent=other.error if offer else None,
        warnings=warnings,
        outline=outline,
    )


# --- the faces fallback --------------------------------------------------------------------------------------


def _primary_face(faces: Sequence[Mapping[str, Any]]) -> tuple[float, float, float, float] | None:
    if not faces:
        return None
    best = max(faces, key=lambda f: f["w"] * f["h"] * float(f.get("confidence", 1.0)))
    return (float(best["x"]), float(best["y"]), float(best["w"]), float(best["h"]))


def fit_faces(
    source_faces: Sequence[Mapping[str, Any]],
    driver_frames: Sequence[Sequence[Mapping[str, Any]]],
    *,
    driver: FrameSize,
    target: FrameSize,
    mirror: bool = False,
) -> AutoFit:
    """Size from the ratio of face heights, position from the face centres (less exact than body points).

    Faces are ``{x, y, w, h, confidence}`` boxes.  One face says nothing about mirroring, so no mirror is offered."""

    chosen = [f for f in (_primary_face(frame) for frame in driver_frames) if f is not None]
    if not chosen:
        return AutoFit(None, NO_DRIVER_PERSON)
    warnings = _crowd_warning(max(len(frame) for frame in driver_frames))
    mine = _primary_face(source_faces)
    if mine is None:
        return AutoFit(None, NO_SOURCE_PERSON, warnings=warnings)
    x, y, w, h = (statistics.median(values) for values in zip(*chosen, strict=True))
    source_xy = (mine[0] + mine[2] / 2.0, mine[1] + mine[3] / 2.0)
    driver_xy = (x + w / 2.0, y + h / 2.0)
    cover = baseline_scale(driver, target)
    scale = mine[3] / (h * cover)
    flipped_x = (driver.width - driver_xy[0]) if mirror else driver_xy[0]
    placed = (
        (target.width - driver.width * cover) / 2.0 + flipped_x * cover,
        (target.height - driver.height * cover) / 2.0 + driver_xy[1] * cover,
    )
    intent = AlignmentIntent(
        scale=scale,
        translate_x=source_xy[0] - scale * placed[0] - target.width / 2.0 * (1.0 - scale),
        translate_y=source_xy[1] - scale * placed[1] - target.height / 2.0 * (1.0 - scale),
        mirror=mirror,
        origin=ORIGIN_DETECTED_FACES,
        anchors=(AnchorPair("head", source_xy, driver_xy),),
        fit={
            "method": "face_height_and_centre",
            "detector": FACE_DETECTOR,
            "source_face_height_px": round(mine[3], 2),
            "driver_face_height_px": round(h, 2),
        },
    )
    try:
        normal = intent.normalized(target)
        resolve_alignment(normal, driver=driver, target=target)
    except AlignmentError as exc:
        return AutoFit(
            None, f"Couldn't fit: {exc.message} Drag the box instead.", warnings=warnings
        )
    return AutoFit(normal, FACES_LABEL, warnings=warnings)


__all__ = [
    "DRIVER_FRAMES",
    "DWPOSE_DETECTOR",
    "FACES_LABEL",
    "FACE_DETECTOR",
    "MIN_SCORE",
    "NO_DRIVER_PERSON",
    "NO_SHARED_POINTS",
    "NO_SOURCE_PERSON",
    "AutoFit",
    "anchor_pairs",
    "first_used_frames",
    "fit_faces",
    "fit_people",
    "median_person",
    "outline_of",
    "primary_person",
    "prominence",
    "usable_people",
]
