"""Pure gesture mapping for the inline "Line up the movement" card (VUX-5).

Every gesture on the card maps onto the one constant transform of ``motion_alignment`` (mirror, uniform scale
about the target's centre, then a shift in target pixels), so preparation, the alignment record and the NJR are
unchanged.  This module only converts between the operator's gestures and that transform:

* **box <-> scale/shift.**  The yellow box is the placed driver rectangle (``ResolvedAlignment.placement``).
  Dragging it changes the shift; dragging a corner changes the scale while the *opposite* corner stays put, by
  adjusting the shift, even though the engine scales about the centre.
* **crop <-> scale/shift.**  A crop is the part of the driver's own frame that covers the picture.  It is a zoom
  plus a shift, so it is the same transform (``intent_from_frame_region``).  Only crops with the picture's shape
  are offered, because the transform is uniform.
* **percent <-> pixels.**  The card shows plain percentages: move right in % of the picture's width, move down in
  % of its height, size in % of the driver's fitted (cover) size.
* **view <-> frame.**  Canvas pixels to target-frame pixels for a canvas that shows the picture with a margin.

A value outside the transform's limits is refused with ``AlignmentError`` and its reason, never clamped: the card
keeps the last accepted placement.  Nothing here reads a file, imports Tk or touches a job.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, replace

from src.video.motion_alignment import (
    IDENTITY,
    ORIGIN_MANUAL,
    AlignmentError,
    AlignmentIntent,
    FrameSize,
    Rect,
    baseline_scale,
    intent_from_frame_region,
    resolve_alignment,
)

CORNERS = ("nw", "ne", "sw", "se")
MOVE = "move"
#: A drawn box whose shape differs from the expected one by more than this share is not the same shape.
SHAPE_TOLERANCE = 0.01
#: A resize or crop smaller than this many target pixels on its short side is refused as "too small".
MIN_BOX_PIXELS = 2.0


@dataclass(frozen=True, slots=True)
class Percent:
    """The card's plain numbers."""

    move_right: float  # % of the picture's width
    move_down: float  # % of the picture's height
    size: float  # % of the driver's fitted (cover) size

    def texts(self) -> tuple[str, str, str]:
        return (_fmt(self.move_right), _fmt(self.move_down), _fmt(self.size))


def _fmt(value: float) -> str:
    text = f"{value:.1f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _finite(value: float, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise AlignmentError("invalid_value", f"{label} must be a number.") from exc
    if not math.isfinite(number):
        raise AlignmentError("invalid_value", f"{label} must be a finite number.")
    return number


# --- checking ------------------------------------------------------------------------------------------


def check(intent: AlignmentIntent, *, driver: FrameSize, target: FrameSize) -> AlignmentIntent:
    """The intent as the engine will freeze it (validated and rounded), or ``AlignmentError`` with the reason.

    Uses ``resolve_alignment`` itself, so a gesture is accepted exactly when the preparation would accept it."""

    return resolve_alignment(intent, driver=driver, target=target).intent


# --- box <-> scale/shift ---------------------------------------------------------------------------------


def box_for(intent: AlignmentIntent, *, driver: FrameSize, target: FrameSize) -> Rect:
    """Where the whole driver frame sits in the picture (target pixels).  Mirroring never moves it."""

    effective = baseline_scale(driver, target) * float(intent.scale)
    width, height = driver.width * effective, driver.height * effective
    left = (target.width - width) / 2.0 + float(intent.translate_x)
    top = (target.height - height) / 2.0 + float(intent.translate_y)
    return Rect(left, top, left + width, top + height)


def intent_for_box(
    box: Rect, *, driver: FrameSize, target: FrameSize, mirror: bool = False
) -> AlignmentIntent:
    """The transform that places the driver frame at ``box`` (which must have the driver's shape)."""

    box.validate("driver box")
    expected = driver.width / driver.height
    if abs(box.width / box.height - expected) > SHAPE_TOLERANCE * expected:
        raise AlignmentError(
            "invalid_value",
            "The driver box must keep the driving video's shape (the size is uniform).",
        )
    effective = box.width / driver.width
    scale = effective / baseline_scale(driver, target)
    intent = AlignmentIntent(
        scale=scale,
        translate_x=box.left - (target.width - box.width) / 2.0,
        translate_y=box.top - (target.height - box.height) / 2.0,
        mirror=bool(mirror),
        origin=ORIGIN_MANUAL,
    )
    return check(intent, driver=driver, target=target)


def drag(
    intent: AlignmentIntent, dx: float, dy: float, *, driver: FrameSize, target: FrameSize
) -> AlignmentIntent:
    """Move the box by ``(dx, dy)`` target pixels (the shift changes; the size does not)."""

    moved = replace(
        _manual(intent),
        translate_x=float(intent.translate_x) + _finite(dx, "Horizontal move"),
        translate_y=float(intent.translate_y) + _finite(dy, "Vertical move"),
    )
    return check(moved, driver=driver, target=target)


def opposite(corner: str) -> str:
    if corner not in CORNERS:
        raise ValueError(f"Unknown corner {corner!r}.")
    return ("s" if corner[0] == "n" else "n") + ("e" if corner[1] == "w" else "w")


def corner_point(box: Rect, corner: str) -> tuple[float, float]:
    if corner not in CORNERS:
        raise ValueError(f"Unknown corner {corner!r}.")
    return (
        box.left if corner[1] == "w" else box.right,
        box.top if corner[0] == "n" else box.bottom,
    )


def resize_corner(
    intent: AlignmentIntent,
    corner: str,
    point: tuple[float, float],
    *,
    driver: FrameSize,
    target: FrameSize,
) -> AlignmentIntent:
    """Drag ``corner`` of the box to ``point`` (target pixels); the opposite corner stays where it is.

    The box keeps the driver's shape: its new width follows whichever axis the hand moved further."""

    box = box_for(intent, driver=driver, target=target)
    fixed = corner_point(box, opposite(corner))
    px, py = _finite(point[0], "Corner x"), _finite(point[1], "Corner y")
    sign_x = 1.0 if corner[1] == "e" else -1.0
    sign_y = 1.0 if corner[0] == "s" else -1.0
    aspect = driver.width / driver.height
    width = max(sign_x * (px - fixed[0]), sign_y * (py - fixed[1]) * aspect)
    height = width / aspect
    if min(width, height) < MIN_BOX_PIXELS:
        raise AlignmentError("invalid_value", "The driver box cannot be made that small.")
    left = fixed[0] if sign_x > 0 else fixed[0] - width
    top = fixed[1] if sign_y > 0 else fixed[1] - height
    return intent_for_box(
        Rect(left, top, left + width, top + height),
        driver=driver,
        target=target,
        mirror=intent.mirror,
    )


def centre(intent: AlignmentIntent, *, driver: FrameSize, target: FrameSize) -> AlignmentIntent:
    """No shift: the box is centred on the picture at its current size."""

    return check(
        replace(_manual(intent), translate_x=0.0, translate_y=0.0), driver=driver, target=target
    )


def toggle_mirror(
    intent: AlignmentIntent, *, driver: FrameSize, target: FrameSize
) -> AlignmentIntent:
    """Flip left to right.  The box is symmetric about the centre, so it does not move."""

    return check(replace(_manual(intent), mirror=not intent.mirror), driver=driver, target=target)


def reset() -> AlignmentIntent:
    """The cover placement: what the workflow's own resize does with an unaligned clip."""

    return IDENTITY


def _manual(intent: AlignmentIntent) -> AlignmentIntent:
    # A hand gesture makes the numbers the operator's own (as an edit in the dialog does).
    return replace(intent, origin=ORIGIN_MANUAL, anchors=(), frame_region=None, fit=None)


# --- crop <-> scale/shift --------------------------------------------------------------------------------


def crop_for(intent: AlignmentIntent, *, driver: FrameSize, target: FrameSize) -> Rect:
    """The part of the driver's own frame (driver pixels) that the picture shows under ``intent``.

    It can reach outside the driver frame when the box does not cover the picture."""

    box = box_for(intent, driver=driver, target=target)
    effective = box.width / driver.width
    left = (0.0 - box.left) / effective
    right = (target.width - box.left) / effective
    if intent.mirror:
        left, right = driver.width - right, driver.width - left
    top = (0.0 - box.top) / effective
    bottom = (target.height - box.top) / effective
    return Rect(left, top, right, bottom)


def intent_for_crop(
    region: Rect, *, driver: FrameSize, target: FrameSize, mirror: bool = False
) -> AlignmentIntent:
    """The transform that makes ``region`` of the driver frame fill the picture.

    The region must have the picture's shape and lie inside the driver frame; anything else is refused."""

    region.validate("crop region")
    expected = target.width / target.height
    if abs(region.width / region.height - expected) > SHAPE_TOLERANCE * expected:
        raise AlignmentError(
            "invalid_value", "The crop must have the picture's shape (the size is uniform)."
        )
    fitted = intent_from_frame_region(region, driver=driver, target=target, mirror=mirror)
    return check(_manual(fitted), driver=driver, target=target)


def crop_from_drag(
    start: tuple[float, float],
    end: tuple[float, float],
    intent: AlignmentIntent,
    *,
    driver: FrameSize,
    target: FrameSize,
) -> Rect:
    """A box dragged from ``start`` to ``end`` over the shown driver (target pixels) -> a driver-frame crop.

    The box takes the picture's shape, anchored at ``start`` and sized by whichever axis moved further, and is
    mapped through the current placement into the driver's own pixels."""

    sx, sy = _finite(start[0], "Crop x"), _finite(start[1], "Crop y")
    ex, ey = _finite(end[0], "Crop x"), _finite(end[1], "Crop y")
    aspect = target.width / target.height
    width = max(abs(ex - sx), abs(ey - sy) * aspect)
    height = width / aspect
    if min(width, height) < MIN_BOX_PIXELS:
        raise AlignmentError("invalid_value", "Drag a larger crop box.")
    left = sx if ex >= sx else sx - width
    top = sy if ey >= sy else sy - height
    box = box_for(intent, driver=driver, target=target)
    effective = box.width / driver.width

    def to_driver_x(x: float) -> float:
        qx = (x - box.left) / effective
        return driver.width - qx if intent.mirror else qx

    x_a, x_b = to_driver_x(left), to_driver_x(left + width)
    region = Rect(
        min(x_a, x_b),
        (top - box.top) / effective,
        max(x_a, x_b),
        (top + height - box.top) / effective,
    )
    if (
        region.left < 0
        or region.top < 0
        or region.right > driver.width
        or region.bottom > driver.height
    ):
        raise AlignmentError("invalid_value", "The crop must lie inside the driving video's frame.")
    return region


# --- percent <-> pixels ----------------------------------------------------------------------------------


def percent_for(intent: AlignmentIntent, *, target: FrameSize) -> Percent:
    return Percent(
        move_right=float(intent.translate_x) / target.width * 100.0,
        move_down=float(intent.translate_y) / target.height * 100.0,
        size=float(intent.scale) * 100.0,
    )


def intent_for_percent(
    move_right: float,
    move_down: float,
    size: float,
    *,
    mirror: bool,
    driver: FrameSize,
    target: FrameSize,
) -> AlignmentIntent:
    """The plain numbers -> the transform (the conversion to pixels happens here)."""

    intent = AlignmentIntent(
        scale=_finite(size, "Size") / 100.0,
        translate_x=_finite(move_right, "Move right") / 100.0 * target.width,
        translate_y=_finite(move_down, "Move down") / 100.0 * target.height,
        mirror=bool(mirror),
    )
    return check(intent, driver=driver, target=target)


# --- view <-> frame --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ViewFit:
    """How the picture sits on a canvas: canvas = offset + frame * scale."""

    scale: float
    offset_x: float
    offset_y: float

    @classmethod
    def fit(
        cls, target: FrameSize, canvas_width: float, canvas_height: float, margin: float = 0.0
    ) -> ViewFit:
        usable_w, usable_h = canvas_width - 2 * margin, canvas_height - 2 * margin
        if usable_w <= 0 or usable_h <= 0:
            raise ValueError("The canvas is smaller than its margin.")
        scale = min(usable_w / target.width, usable_h / target.height)
        return cls(
            scale,
            (canvas_width - target.width * scale) / 2.0,
            (canvas_height - target.height * scale) / 2.0,
        )

    def to_view(self, x: float, y: float) -> tuple[float, float]:
        return (self.offset_x + x * self.scale, self.offset_y + y * self.scale)

    def to_frame(self, x: float, y: float) -> tuple[float, float]:
        return ((x - self.offset_x) / self.scale, (y - self.offset_y) / self.scale)

    def rect_to_view(self, rect: Rect) -> Rect:
        left, top = self.to_view(rect.left, rect.top)
        right, bottom = self.to_view(rect.right, rect.bottom)
        return Rect(left, top, right, bottom)


def hit_test(point: tuple[float, float], box: Rect, *, handle: float = 8.0) -> str | None:
    """Which part of ``box`` (canvas pixels) a press at ``point`` grabs: a corner, the body, or nothing."""

    x, y = point
    for corner in CORNERS:
        cx, cy = corner_point(box, corner)
        if abs(x - cx) <= handle and abs(y - cy) <= handle:
            return corner
    if box.left <= x <= box.right and box.top <= y <= box.bottom:
        return MOVE
    return None


def affine_between(old: Rect, new: Rect) -> Callable[[float, float], tuple[float, float]]:
    """Map a point of the old box to the same point of the new one (the cheap preview while dragging)."""

    k = new.width / old.width

    def mapping(x: float, y: float) -> tuple[float, float]:
        return (new.left + (x - old.left) * k, new.top + (y - old.top) * k)

    return mapping


__all__ = [
    "CORNERS",
    "MIN_BOX_PIXELS",
    "MOVE",
    "SHAPE_TOLERANCE",
    "Percent",
    "ViewFit",
    "affine_between",
    "box_for",
    "centre",
    "check",
    "corner_point",
    "crop_for",
    "crop_from_drag",
    "drag",
    "hit_test",
    "intent_for_box",
    "intent_for_crop",
    "intent_for_percent",
    "opposite",
    "percent_for",
    "reset",
    "resize_corner",
    "toggle_mirror",
]
