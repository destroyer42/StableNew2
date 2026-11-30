"""VUX-10: the pure auto-fit (synthetic keypoints) and its additive provenance.

No detector, model, file or runtime: people and faces are built as data.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from src.conditioning.reference_map import pose
from src.video import auto_fit
from src.video.motion_alignment import (
    ORIGIN_DETECTED_DWPOSE,
    ORIGIN_DETECTED_FACES,
    ORIGIN_LABELS,
    ORIGIN_MANUAL,
    AlignmentIntent,
    FrameSize,
    alignment_from_record,
    resolve_alignment,
)

DRIVER, TARGET = FrameSize(480, 832), FrameSize(480, 832)

#: An asymmetric standing pose (one arm side forward), so its mirror image is not itself.  COCO index -> point.
POSE = {
    0: (252.0, 140.0),  # nose
    1: (262.0, 132.0),  # left eye (on the right of the picture: facing the camera)
    2: (244.0, 132.0),
    3: (276.0, 138.0),
    4: (236.0, 138.0),
    5: (300.0, 220.0),  # left shoulder
    6: (200.0, 190.0),  # right shoulder, higher
    11: (285.0, 420.0),
    12: (225.0, 400.0),
    15: (330.0, 700.0),
    16: (230.0, 660.0),
}


def person(
    points: dict[int, tuple[float, float]], *, score: float = 0.9, detection: float = 0.9
) -> pose.PosePerson:
    xy = np.zeros((pose.KEYPOINTS, 2))
    scores = np.zeros(pose.KEYPOINTS)
    for joint, point in points.items():
        xy[joint], scores[joint] = point, score
    return pose.PosePerson(xy, scores, detection)


def placed(
    points: dict[int, tuple[float, float]], intent: AlignmentIntent
) -> dict[int, tuple[float, float]]:
    """Where ``intent`` puts driver points: the picture's person for a known scale and shift."""

    resolved = resolve_alignment(intent, driver=DRIVER, target=TARGET)
    return {joint: resolved.to_target(point) for joint, point in points.items()}


def fit(source: dict, driver: dict, **kw: object) -> auto_fit.AutoFit:
    return auto_fit.fit_people(
        [person(source)], [[person(driver)]], driver=DRIVER, target=TARGET, **kw
    )


def test_a_known_scale_and_shift_is_recovered_with_detected_provenance() -> None:
    wanted = AlignmentIntent(scale=0.8, translate_x=36.0, translate_y=-24.0)
    result = fit(placed(POSE, wanted), POSE)
    assert result.intent is not None
    assert result.intent.scale == pytest.approx(0.8, abs=1e-3)
    assert (result.intent.translate_x, result.intent.translate_y) == pytest.approx(
        (36.0, -24.0), abs=0.05
    )
    assert result.intent.mirror is False and result.error_percent == pytest.approx(0.0, abs=0.01)
    assert result.alternative is None and result.hint == ""
    assert "6 of 6 body points" in result.message
    assert result.intent.origin == ORIGIN_DETECTED_DWPOSE
    assert ORIGIN_LABELS[result.intent.origin] == "detected (DWPose v1)"
    assert result.intent.fit is not None and result.intent.fit["detector"] == "dwpose-onnx/1"
    assert [a.kind for a in result.intent.anchors] == list(result.intent.fit["anchor_kinds"])
    assert result.outline is not None


def test_the_mirrored_case_suggests_mirroring_but_never_applies_it() -> None:
    wanted = AlignmentIntent(scale=0.9, translate_x=10.0, translate_y=5.0, mirror=True)
    # The picture holds the driver's pose flipped: its anatomical left is the driver's right.
    flipped = {
        auto_fit._SWAPPED.get(joint, joint): point for joint, point in placed(POSE, wanted).items()
    }
    result = fit(flipped, POSE)
    assert result.intent is None or result.intent.mirror is False  # never mirrors by itself
    assert result.alternative is not None and result.alternative.mirror is True
    assert result.alternative.scale == pytest.approx(0.9, abs=1e-3)
    assert result.alternative_error_percent == pytest.approx(0.0, abs=0.01)
    assert result.hint_button == "Use mirrored"
    assert "mirrored" in result.hint
    # With Mirror already on, the same people fit as they are and nothing else is offered.
    on = fit(flipped, POSE, mirror=True)
    assert on.intent is not None and on.intent.mirror is True and on.alternative is None


def test_the_hint_states_both_errors_in_percent() -> None:
    result = auto_fit.AutoFit(
        AlignmentIntent(),
        "Fitted.",
        error_percent=7.2,
        alternative=AlignmentIntent(mirror=True),
        alternative_error_percent=2.4,
    )
    assert result.hint == "Closer if mirrored (error 2% vs 7%)"


def test_a_single_shared_anchor_fits_only_the_shift() -> None:
    result = fit({0: (300.0, 200.0)}, {0: (240.0, 150.0)})
    assert result.intent is not None
    assert result.intent.scale == 1.0
    assert (result.intent.translate_x, result.intent.translate_y) == pytest.approx((60.0, 50.0))
    assert "1 of 6" in result.message and "Only the position" in result.message
    assert result.error_percent is None and result.alternative is None


def test_low_score_joints_are_dropped_and_the_coverage_reported() -> None:
    weak = person(POSE)
    for joint in (11, 12, 15, 16, 6):
        weak.scores[joint] = 0.29
    result = auto_fit.fit_people([person(POSE)], [[weak]], driver=DRIVER, target=TARGET)
    assert result.intent is not None
    assert [a.kind for a in result.intent.anchors] == ["head", "left_shoulder"]
    assert "2 of 6 body points (head, left shoulder)" in result.message


def test_a_point_outside_the_frame_is_not_used() -> None:
    cut = dict(POSE)
    cut[15] = (330.0, 1100.0)  # the ankle midpoint falls below the picture
    pairs = auto_fit.anchor_pairs(
        person(cut), person(POSE), source_size=TARGET, driver_size=DRIVER, mirror=False
    )
    assert "feet" not in [p.kind for p in pairs]


def test_nobody_and_nothing_in_common_say_what_to_do() -> None:
    nobody = auto_fit.fit_people([person(POSE)], [[]], driver=DRIVER, target=TARGET)
    assert nobody.intent is None and nobody.message == auto_fit.NO_DRIVER_PERSON
    empty = auto_fit.fit_people([], [[person(POSE)]], driver=DRIVER, target=TARGET)
    assert empty.intent is None and empty.message == auto_fit.NO_SOURCE_PERSON
    apart = fit({0: POSE[0]}, {15: POSE[15], 16: POSE[16]})
    assert apart.intent is None and apart.message == auto_fit.NO_SHARED_POINTS


def test_an_out_of_range_fit_is_refused_never_clamped() -> None:
    tiny = {joint: (240 + (x - 240) * 0.1, 400 + (y - 400) * 0.1) for joint, (x, y) in POSE.items()}
    huge = fit(POSE, tiny)  # your person is ten times the driver's: above the 4x limit
    assert huge.intent is None
    assert "outside the supported" in huge.message and "Drag the box instead." in huge.message
    close = {0: (240.0, 400.0), 5: (241.0, 401.0), 6: (239.0, 401.0)}
    squeezed = fit(close, close)
    assert squeezed.intent is None and "too close together" in squeezed.message


def test_several_people_warn_and_the_most_prominent_is_used() -> None:
    small = person(
        {j: (x / 4, y / 4) for j, (x, y) in POSE.items()},
        detection=0.99,
    )
    result = auto_fit.fit_people(
        [person(POSE)], [[small, person(POSE)]], driver=DRIVER, target=TARGET
    )
    assert result.intent is not None and result.intent.scale == pytest.approx(1.0, abs=1e-3)
    assert result.warnings == ("The driver shows 2 people; the most prominent one was used.",)
    assert result.warnings[0] in result.text


def test_prominence_uses_the_detector_box_when_there_is_one() -> None:
    boxed = pose.PosePerson(*_arrays(), 0.5, (0.0, 0.0, 100.0, 200.0))
    assert auto_fit.prominence(boxed) == pytest.approx(10_000.0)


def _arrays() -> tuple[np.ndarray, np.ndarray]:
    one = person(POSE)
    return one.points, one.scores


def test_the_driver_frames_are_medianed_so_one_noisy_frame_does_not_move_the_fit() -> None:
    noisy = dict(POSE)
    noisy[5] = (460.0, 40.0)
    frames = [[person(POSE)], [person(noisy)], [person(POSE)]]
    result = auto_fit.fit_people([person(POSE)], frames, driver=DRIVER, target=TARGET)
    assert result.intent is not None
    assert result.intent.scale == pytest.approx(1.0, abs=1e-3)
    assert result.error_percent == pytest.approx(0.0, abs=0.01)


def test_the_first_used_frames_follow_the_plan_including_a_lead_in() -> None:
    assert auto_fit.first_used_frames([10, 11, 12, 13]) == {10: 0, 11: 1, 12: 2}
    # A lead-in holds the pose that actually starts; the next distinct frames follow it.
    assert auto_fit.first_used_frames([5, 5, 5, 5, 6, 7, 8]) == {5: 0, 6: 4, 7: 5}
    assert auto_fit.first_used_frames([2, 2]) == {2: 0}


def _face(x: float, y: float, size: float, confidence: float = 0.9) -> dict[str, float]:
    return {"x": x, "y": y, "w": size, "h": size, "confidence": confidence}


@pytest.mark.parametrize("mirror", [False, True])
def test_the_faces_fit_matches_face_height_and_centre(mirror: bool) -> None:
    mine, theirs = _face(100, 80, 60), _face(200, 150, 90)
    result = auto_fit.fit_faces([mine], [[theirs]], driver=DRIVER, target=TARGET, mirror=mirror)
    assert result.intent is not None and result.message == auto_fit.FACES_LABEL
    assert result.intent.origin == ORIGIN_DETECTED_FACES
    assert ORIGIN_LABELS[result.intent.origin] == "detected (faces, YuNet)"
    resolved = resolve_alignment(result.intent, driver=DRIVER, target=TARGET)
    assert resolved.to_target((245.0, 195.0)) == pytest.approx((130.0, 110.0), abs=0.05)
    assert 90 * resolved.effective_scale == pytest.approx(60.0, abs=0.05)
    assert result.alternative is None  # one face says nothing about mirroring


def test_the_faces_fit_refuses_out_of_range_and_says_when_there_is_no_face() -> None:
    huge = auto_fit.fit_faces(
        [_face(0, 0, 400)], [[_face(10, 10, 20)]], driver=DRIVER, target=TARGET
    )
    assert huge.intent is None and "Drag the box instead." in huge.message
    none = auto_fit.fit_faces([_face(1, 1, 50)], [[], []], driver=DRIVER, target=TARGET)
    assert none.message == auto_fit.NO_DRIVER_PERSON
    mine = auto_fit.fit_faces([], [[_face(1, 1, 50)]], driver=DRIVER, target=TARGET)
    assert mine.message == auto_fit.NO_SOURCE_PERSON


def test_provenance_round_trips_and_does_not_change_the_transform() -> None:
    wanted = AlignmentIntent(scale=0.8, translate_x=36.0, translate_y=-24.0)
    detected = fit(placed(POSE, wanted), POSE).intent
    assert detected is not None
    by_hand = AlignmentIntent(
        scale=detected.scale,
        translate_x=detected.translate_x,
        translate_y=detected.translate_y,
    )
    ours = resolve_alignment(detected, driver=DRIVER, target=TARGET)
    theirs = resolve_alignment(by_hand, driver=DRIVER, target=TARGET)
    assert ours.transform_sha256 == theirs.transform_sha256
    record = ours.to_record()
    assert record["intent"]["origin"] == ORIGIN_DETECTED_DWPOSE
    assert record["intent"]["anchors"] and record["fit"]["detector"] == "dwpose-onnx/1"
    assert alignment_from_record(record).transform_sha256 == ours.transform_sha256
    # A record written before VUX-10 (manual, no detector fields) still verifies unchanged.
    old = theirs.to_record()
    assert old["intent"]["origin"] == ORIGIN_MANUAL and "fit" not in old
    assert alignment_from_record(old).transform_sha256 == theirs.transform_sha256
    assert math.isfinite(ours.effective_scale)
