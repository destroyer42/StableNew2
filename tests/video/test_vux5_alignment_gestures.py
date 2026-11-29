"""VUX-5: the pure gesture mapping behind the inline "Line up the movement" card.

Every gesture must land on the existing constant transform (``motion_alignment``), round-trip, and be refused --
never clamped -- outside the transform's limits.
"""

from __future__ import annotations

import pytest
from PIL import Image

from src.video import alignment_gestures as g
from src.video.motion_alignment import (
    MAX_SCALE,
    MIN_SCALE,
    ORIGIN_ANCHOR_FIT,
    ORIGIN_MANUAL,
    AlignmentError,
    AlignmentIntent,
    AnchorPair,
    FrameSize,
    Rect,
    resolve_alignment,
    transform_frame,
)

TARGET = FrameSize(480, 832)  # a 3:4-ish portrait picture
DRIVER = FrameSize(270, 480)  # a 9:16 driver
WIDE = FrameSize(1280, 720)  # a landscape driver: the cover crops its sides


def _close(a: Rect, b: Rect, tol: float = 0.05) -> bool:
    return all(
        abs(x - y) <= tol
        for x, y in zip(
            (a.left, a.top, a.right, a.bottom), (b.left, b.top, b.right, b.bottom), strict=True
        )
    )


# --- box <-> scale/shift ---------------------------------------------------------------------------------


@pytest.mark.parametrize("driver", [DRIVER, WIDE])
def test_the_box_is_exactly_the_placement_the_engine_resolves(driver: FrameSize) -> None:
    intent = AlignmentIntent(scale=0.8, translate_x=-30.0, translate_y=42.5)
    resolved = resolve_alignment(intent, driver=driver, target=TARGET)
    assert _close(g.box_for(intent, driver=driver, target=TARGET), resolved.placement, 1e-6)


@pytest.mark.parametrize(
    "intent",
    [
        AlignmentIntent(),
        AlignmentIntent(scale=0.5, translate_x=100.0, translate_y=-50.0),
        AlignmentIntent(scale=2.25, translate_x=-120.25, translate_y=33.0, mirror=True),
    ],
)
def test_box_round_trips_to_the_same_transform(intent: AlignmentIntent) -> None:
    box = g.box_for(intent, driver=DRIVER, target=TARGET)
    back = g.intent_for_box(box, driver=DRIVER, target=TARGET, mirror=intent.mirror)
    assert (back.scale, back.translate_x, back.translate_y, back.mirror) == (
        intent.scale,
        intent.translate_x,
        intent.translate_y,
        intent.mirror,
    )
    assert _close(g.box_for(back, driver=DRIVER, target=TARGET), box)


def test_a_box_of_another_shape_is_refused() -> None:
    with pytest.raises(AlignmentError, match="shape"):
        g.intent_for_box(Rect(0, 0, 200, 200), driver=DRIVER, target=TARGET)


def test_dragging_changes_only_the_shift() -> None:
    start = AlignmentIntent(scale=0.75, translate_x=10.0, translate_y=5.0)
    moved = g.drag(start, 25.0, -15.0, driver=DRIVER, target=TARGET)
    assert (moved.scale, moved.translate_x, moved.translate_y) == (0.75, 35.0, -10.0)
    before = g.box_for(start, driver=DRIVER, target=TARGET)
    after = g.box_for(moved, driver=DRIVER, target=TARGET)
    assert after.width == pytest.approx(before.width)
    assert after.left - before.left == pytest.approx(25.0)


@pytest.mark.parametrize("corner", g.CORNERS)
def test_a_corner_resize_keeps_the_opposite_corner_fixed(corner: str) -> None:
    start = AlignmentIntent(scale=0.6, translate_x=20.0, translate_y=-10.0)
    box = g.box_for(start, driver=DRIVER, target=TARGET)
    fixed = g.corner_point(box, g.opposite(corner))
    grabbed = g.corner_point(box, corner)
    # Pull the corner outwards by 30 px on x.
    out = 30.0 if corner[1] == "e" else -30.0
    resized = g.resize_corner(
        start, corner, (grabbed[0] + out, grabbed[1]), driver=DRIVER, target=TARGET
    )
    new_box = g.box_for(resized, driver=DRIVER, target=TARGET)
    assert resized.scale > start.scale
    assert g.corner_point(new_box, g.opposite(corner)) == pytest.approx(fixed, abs=0.05)
    assert new_box.width == pytest.approx(box.width + 30.0, abs=0.1)


def test_a_corner_resize_follows_the_axis_the_hand_moved_further() -> None:
    start = AlignmentIntent(scale=0.5)
    box = g.box_for(start, driver=DRIVER, target=TARGET)
    resized = g.resize_corner(
        start, "se", (box.right + 5.0, box.bottom + 100.0), driver=DRIVER, target=TARGET
    )
    new_box = g.box_for(resized, driver=DRIVER, target=TARGET)
    assert new_box.bottom == pytest.approx(box.bottom + 100.0, abs=0.2)


def test_centre_zeroes_the_shift_and_keeps_the_size() -> None:
    centred = g.centre(
        AlignmentIntent(scale=1.5, translate_x=-80.0, translate_y=12.0, mirror=True),
        driver=DRIVER,
        target=TARGET,
    )
    assert (centred.scale, centred.translate_x, centred.translate_y, centred.mirror) == (
        1.5,
        0.0,
        0.0,
        True,
    )


def test_a_mirrored_box_sits_where_the_unmirrored_one_does_but_points_swap_sides() -> None:
    plain = AlignmentIntent(scale=0.7, translate_x=40.0)
    mirrored = g.toggle_mirror(plain, driver=DRIVER, target=TARGET)
    assert mirrored.mirror is True
    assert _close(
        g.box_for(plain, driver=DRIVER, target=TARGET),
        g.box_for(mirrored, driver=DRIVER, target=TARGET),
        1e-9,
    )
    left_hand = (20.0, 200.0)
    a = resolve_alignment(plain, driver=DRIVER, target=TARGET).to_target(left_hand)
    b = resolve_alignment(mirrored, driver=DRIVER, target=TARGET).to_target(left_hand)
    box = g.box_for(plain, driver=DRIVER, target=TARGET)
    assert a[0] < box.center[0] < b[0]  # the same driver point lands on the other side
    assert g.toggle_mirror(mirrored, driver=DRIVER, target=TARGET).mirror is False


def test_reset_is_the_cover_placement() -> None:
    assert g.reset().is_identity
    resolved = resolve_alignment(g.reset(), driver=DRIVER, target=TARGET)
    assert resolved.placement.left <= 0 and resolved.placement.right >= TARGET.width


def test_a_gesture_makes_the_numbers_the_operators_own() -> None:
    fitted = AlignmentIntent(
        scale=0.9,
        origin=ORIGIN_ANCHOR_FIT,
        anchors=(AnchorPair("head", (10.0, 10.0), (12.0, 12.0)),),
        fit={"method": "x"},
    )
    moved = g.drag(fitted, 1.0, 0.0, driver=DRIVER, target=TARGET)
    assert moved.origin == ORIGIN_MANUAL and moved.anchors == () and moved.fit is None


# --- bounds are refused, never clamped ------------------------------------------------------------------


def test_a_drag_past_one_frame_is_refused_not_clamped() -> None:
    start = AlignmentIntent(scale=0.5, translate_x=TARGET.width - 10.0)
    with pytest.raises(AlignmentError) as caught:
        g.drag(start, 20.0, 0.0, driver=DRIVER, target=TARGET)
    assert caught.value.code == "translation_out_of_range"


def test_a_resize_past_the_scale_limits_is_refused_not_clamped() -> None:
    start = AlignmentIntent(scale=MAX_SCALE - 0.01)
    box = g.box_for(start, driver=DRIVER, target=TARGET)
    with pytest.raises(AlignmentError) as caught:
        g.resize_corner(start, "se", (box.right + 400.0, box.bottom), driver=DRIVER, target=TARGET)
    assert caught.value.code in {"scale_out_of_range", "translation_out_of_range"}
    small = AlignmentIntent(scale=MIN_SCALE + 0.01)
    box = g.box_for(small, driver=DRIVER, target=TARGET)
    with pytest.raises(AlignmentError):
        g.resize_corner(
            small, "se", (box.left + box.width * 0.5, box.top), driver=DRIVER, target=TARGET
        )


def test_a_box_dragged_off_the_picture_is_refused() -> None:
    start = AlignmentIntent(scale=0.3, translate_x=-300.0)
    with pytest.raises(AlignmentError) as caught:
        g.drag(start, -50.0, 0.0, driver=DRIVER, target=TARGET)
    assert caught.value.code == "no_overlap"


def test_a_corner_dragged_past_its_opposite_is_refused() -> None:
    start = AlignmentIntent(scale=0.5)
    box = g.box_for(start, driver=DRIVER, target=TARGET)
    with pytest.raises(AlignmentError):
        g.resize_corner(
            start, "se", (box.left - 40.0, box.top - 40.0), driver=DRIVER, target=TARGET
        )


# --- crop = scale + shift --------------------------------------------------------------------------------


@pytest.mark.parametrize("mirror", [False, True])
@pytest.mark.parametrize("driver", [DRIVER, WIDE])
def test_crop_round_trips_to_the_same_transform(driver: FrameSize, mirror: bool) -> None:
    intent = g.check(
        AlignmentIntent(scale=1.6, translate_x=35.0, translate_y=-20.0, mirror=mirror),
        driver=driver,
        target=TARGET,
    )
    region = g.crop_for(intent, driver=driver, target=TARGET)
    back = g.intent_for_crop(region, driver=driver, target=TARGET, mirror=mirror)
    assert back.scale == pytest.approx(intent.scale, abs=1e-4)
    assert back.translate_x == pytest.approx(intent.translate_x, abs=0.011)
    assert back.translate_y == pytest.approx(intent.translate_y, abs=0.011)
    assert back.mirror is mirror


def test_a_crop_is_a_zoom_plus_a_shift_of_the_same_pixels() -> None:
    # Crop a part left of centre of a landscape driver; the region must fill the picture exactly.
    region = Rect(400.0, 60.0, 400.0 + 300.0, 60.0 + 300.0 * TARGET.height / TARGET.width)
    intent = g.intent_for_crop(region, driver=WIDE, target=TARGET)
    resolved = resolve_alignment(intent, driver=WIDE, target=TARGET)
    assert intent.scale > 1.0  # a crop zooms in
    assert resolved.fill_fraction == pytest.approx(0.0, abs=1e-3)  # it covers the picture
    assert resolved.source_box[0] == pytest.approx(region.left, abs=0.5)
    assert resolved.source_box[1] == pytest.approx(region.top, abs=0.5)
    # The frame comes out of the same pixel operation the clip uses.
    frame = Image.new("RGB", (WIDE.width, WIDE.height), (10, 20, 30))
    assert transform_frame(frame, resolved).size == (TARGET.width, TARGET.height)


def test_a_crop_of_another_shape_or_outside_the_driver_is_refused() -> None:
    with pytest.raises(AlignmentError, match="shape"):
        g.intent_for_crop(Rect(0, 0, 200, 100), driver=WIDE, target=TARGET)
    tall = 300.0 * TARGET.height / TARGET.width
    with pytest.raises(AlignmentError, match="inside"):
        g.intent_for_crop(Rect(1100.0, 0.0, 1400.0, tall), driver=WIDE, target=TARGET)


def test_a_dragged_crop_takes_the_pictures_shape_and_maps_through_the_placement() -> None:
    intent = AlignmentIntent()  # cover placement
    region = g.crop_from_drag((100.0, 100.0), (300.0, 150.0), intent, driver=DRIVER, target=TARGET)
    assert region.width / region.height == pytest.approx(TARGET.width / TARGET.height, rel=1e-6)
    resolved = resolve_alignment(intent, driver=DRIVER, target=TARGET)
    assert (region.left, region.top) == pytest.approx(resolved.to_driver((100.0, 100.0)), abs=1e-6)
    fitted = g.intent_for_crop(region, driver=DRIVER, target=TARGET)
    # The dragged box now fills the picture: its top-left corner lands on the picture's corner.
    after = resolve_alignment(fitted, driver=DRIVER, target=TARGET)
    assert after.to_target((region.left, region.top)) == pytest.approx((0.0, 0.0), abs=0.05)


def test_a_dragged_crop_on_a_mirrored_driver_maps_to_the_unmirrored_pixels() -> None:
    intent = AlignmentIntent(mirror=True)
    region = g.crop_from_drag((50.0, 50.0), (250.0, 50.0), intent, driver=DRIVER, target=TARGET)
    resolved = resolve_alignment(intent, driver=DRIVER, target=TARGET)
    right_x, _ = resolved.to_driver((50.0, 50.0))
    assert region.right == pytest.approx(
        right_x, abs=1e-6
    )  # the drag's left edge is the region's right
    fitted = g.intent_for_crop(region, driver=DRIVER, target=TARGET, mirror=True)
    assert fitted.mirror is True and fitted.scale > 1.0


def test_a_dragged_crop_off_the_driver_or_too_small_is_refused() -> None:
    shrunk = AlignmentIntent(scale=0.4)
    with pytest.raises(AlignmentError, match="inside"):
        g.crop_from_drag((0.0, 0.0), (200.0, 0.0), shrunk, driver=DRIVER, target=TARGET)
    with pytest.raises(AlignmentError, match="larger"):
        g.crop_from_drag(
            (10.0, 10.0), (10.5, 10.5), AlignmentIntent(), driver=DRIVER, target=TARGET
        )


# --- percent <-> pixels ----------------------------------------------------------------------------------


def test_percent_round_trips_to_pixels() -> None:
    intent = AlignmentIntent(scale=0.85, translate_x=48.0, translate_y=-83.2)
    percent = g.percent_for(intent, target=TARGET)
    assert (percent.move_right, percent.move_down, percent.size) == pytest.approx(
        (10.0, -10.0, 85.0)
    )
    assert percent.texts() == ("10", "-10", "85")
    back = g.intent_for_percent(10.0, -10.0, 85.0, mirror=False, driver=DRIVER, target=TARGET)
    assert (back.scale, back.translate_x, back.translate_y) == (0.85, 48.0, -83.2)


def test_percent_out_of_range_is_refused_with_the_reason() -> None:
    with pytest.raises(AlignmentError) as caught:
        g.intent_for_percent(0.0, 0.0, 500.0, mirror=False, driver=DRIVER, target=TARGET)
    assert caught.value.code == "scale_out_of_range"
    with pytest.raises(AlignmentError) as caught:
        g.intent_for_percent(120.0, 0.0, 100.0, mirror=False, driver=DRIVER, target=TARGET)
    assert caught.value.code == "translation_out_of_range"
    with pytest.raises(AlignmentError, match="number"):
        g.intent_for_percent(float("nan"), 0.0, 100.0, mirror=False, driver=DRIVER, target=TARGET)


def test_percent_texts_are_plain() -> None:
    assert g.Percent(0.0, -0.04, 100.0).texts() == ("0", "0", "100")
    assert g.Percent(12.345, 3.0, 99.95).texts() == ("12.3", "3", "100")


# --- view <-> frame and hit testing ----------------------------------------------------------------------


def test_the_view_fit_round_trips_canvas_and_frame_pixels() -> None:
    fit = g.ViewFit.fit(TARGET, 360, 420, margin=30)
    assert TARGET.height * fit.scale == pytest.approx(360.0)  # height-limited inside the margin
    for point in ((0.0, 0.0), (TARGET.width, TARGET.height), (123.4, 567.8)):
        assert fit.to_frame(*fit.to_view(*point)) == pytest.approx(point)
    with pytest.raises(ValueError):
        g.ViewFit.fit(TARGET, 40, 40, margin=30)


def test_hit_test_finds_corners_then_the_body() -> None:
    box = Rect(100, 100, 200, 250)
    assert g.hit_test((198, 248), box) == "se"
    assert g.hit_test((101, 102), box) == "nw"
    assert g.hit_test((150, 180), box) == g.MOVE
    assert g.hit_test((20, 20), box) is None


def test_the_drag_preview_maps_the_old_box_onto_the_new_one() -> None:
    old, new = Rect(0, 0, 100, 200), Rect(50, 20, 250, 420)
    mapping = g.affine_between(old, new)
    assert mapping(0, 0) == (50, 20)
    assert mapping(100, 200) == pytest.approx((250, 420))
