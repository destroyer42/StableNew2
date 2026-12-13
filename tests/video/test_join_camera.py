"""JOIN-CAM: measuring the background's movement at a join and carrying it into the next clip."""

from __future__ import annotations

import json
import math

import numpy as np
import pytest

from src.video import join_camera as jc
from tests.helpers.optional_deps import requires_cv2

WIDTH, HEIGHT, FPS = 320, 448, 24.0


def _texture(height: int, width: int, seed: int) -> np.ndarray:
    import cv2

    noise = np.random.default_rng(seed).integers(0, 256, (height // 4, width // 4), np.uint8)
    return cv2.resize(noise, (width, height), interpolation=cv2.INTER_CUBIC)


def _clip(
    count: int = 16,
    *,
    pan: float = 0.0,
    tilt: float = 0.0,
    zoom: float = 0.0,
    fps: float = FPS,
    person: float = 0.0,
) -> list[np.ndarray]:
    """``count`` frames of a background moving at the given rates per second, ``person`` crossing the middle."""

    import cv2

    world = _texture(HEIGHT * 2, WIDTH * 2, seed=1)
    body = _texture(HEIGHT - 80, WIDTH // 3, seed=2)
    centre = np.array([(WIDTH - 1) / 2.0, (HEIGHT - 1) / 2.0])
    frames = []
    for index in range(count):
        t = index / fps
        scale = math.exp(zoom * t)
        offset = centre + (pan * t, tilt * t) - scale * (centre + (WIDTH / 2, HEIGHT / 2))
        matrix = np.array([[scale, 0.0, offset[0]], [0.0, scale, offset[1]]])
        frame = cv2.warpAffine(world, matrix, (WIDTH, HEIGHT), flags=cv2.INTER_LINEAR)
        left = WIDTH // 3 + round(person * t)
        frame[80 : 80 + body.shape[0], left : left + body.shape[1]] = body
        frames.append(frame)
    return frames


def _plan(parent: list[np.ndarray], clip: list[np.ndarray]) -> dict:
    return jc.plan_treatment(*jc.measure_join(parent, FPS, clip, FPS), FPS)


def _moving(
    *, pan: float = 0.0, tilt: float = 0.0, zoom: float = 0.0, **read: float
) -> jc.Movement:
    """A movement as a clean reading gives it, so a plan can be tested without frames (or OpenCV)."""

    found = {"fitted": 1.0, "agreement": 1.0, "spread": 0.0} | read
    return jc.Movement(pan=pan, tilt=tilt, zoom=zoom, roll=0.0, width=WIDTH, height=HEIGHT, **found)


def _blank(count: int) -> list[np.ndarray]:
    return [np.zeros((HEIGHT, WIDTH), np.uint8) for _ in range(count)]


@requires_cv2
@pytest.mark.parametrize(
    ("pan", "tilt", "zoom"), [(30.0, -18.0, 0.0), (0.0, 0.0, 0.08), (-24.0, 12.0, 0.03)]
)
def test_measure_reads_known_background_movement_past_a_moving_person(pan, tilt, zoom) -> None:
    found = jc.measure(_clip(pan=pan, tilt=tilt, zoom=zoom, person=-60.0), FPS)

    assert found is not None and found.trusted
    assert found.pan == pytest.approx(pan, abs=1.0)
    assert found.tilt == pytest.approx(tilt, abs=1.0)
    assert found.zoom == pytest.approx(zoom, abs=0.005)


@requires_cv2
def test_speeds_are_per_second_whatever_the_frame_rate() -> None:
    slow = jc.measure(_clip(pan=30.0, fps=16.0), 16.0)
    fast = jc.measure(_clip(pan=30.0, fps=24.0), 24.0)

    assert slow is not None and fast is not None
    assert slow.pan == pytest.approx(fast.pan, abs=1.0)


@requires_cv2
def test_a_still_clip_after_a_moving_camera_carries_the_movement_on_and_stops() -> None:
    parent = _clip(pan=18.0, tilt=-12.0, zoom=0.05)
    clip = _clip(48)

    plan = _plan(parent, clip)
    shown = jc.apply_treatment(clip, plan)

    assert plan["action"] == jc.CARRY_ON
    assert plan["jump_left"] < plan["jump"] / 2
    assert plan["end_scale"] <= jc.MAX_SCALE
    assert shown[0] is clip[0]
    start = jc.measure(shown[:5], FPS)
    stopped = jc.measure(shown[30:], FPS)
    assert start is not None and stopped is not None
    assert start.pan > 0 and start.tilt < 0 and start.zoom > 0
    assert jc.speed(stopped.velocity, WIDTH, HEIGHT) < 1.0
    assert json.loads(json.dumps(plan)) == plan


def test_no_frame_of_a_carried_clip_shows_an_edge() -> None:
    plan = jc.plan_treatment(_moving(pan=25.0, tilt=20.0), _moving(), FPS)
    corners = np.array([[0, 0], [WIDTH - 1, 0], [0, HEIGHT - 1], [WIDTH - 1, HEIGHT - 1]])

    assert plan["action"] == jc.CARRY_ON
    for matrix in jc.transforms(plan, 48):
        source = np.linalg.solve(matrix[:, :2], (corners - matrix[:, 2]).T).T
        assert source.min() >= -0.01
        assert source[:, 0].max() <= WIDTH - 1 + 0.01
        assert source[:, 1].max() <= HEIGHT - 1 + 0.01


def test_a_fast_movement_is_carried_only_as_far_as_the_enlargement_allows() -> None:
    plan = jc.plan_treatment(_moving(pan=150.0), _moving(), FPS)

    assert plan["action"] == jc.CARRY_ON
    assert plan["share"] < 1.0
    assert plan["end_scale"] <= jc.MAX_SCALE


def test_the_same_movement_on_both_sides_is_left_alone() -> None:
    clip = _blank(4)

    plan = jc.plan_treatment(_moving(pan=20.0), _moving(pan=20.0), FPS)

    assert plan["action"] == jc.NOT_NEEDED
    assert all(a is b for a, b in zip(jc.apply_treatment(clip, plan), clip, strict=True))


def test_a_camera_pulling_back_cannot_be_carried_on() -> None:
    plan = jc.plan_treatment(_moving(zoom=-0.08), _moving(), FPS)

    assert plan["action"] == jc.CANNOT_CARRY


@pytest.mark.parametrize("read", [{"fitted": 0.5}, {"agreement": 0.2}, {"spread": 40.0}])
def test_an_unsteady_reading_is_not_acted_on(read: dict[str, float]) -> None:
    steady, unsteady = _moving(pan=20.0), _moving(pan=20.0, **read)

    for before, after in ((steady, unsteady), (unsteady, steady), (None, steady), (steady, None)):
        assert jc.plan_treatment(before, after, FPS)["action"] == jc.CANNOT_TELL


@requires_cv2
def test_a_background_with_nothing_to_follow_cannot_be_told() -> None:
    flat = [np.full((HEIGHT, WIDTH), 128, np.uint8)] * 16

    plan = _plan(_clip(pan=20.0), flat)

    assert jc.measure(flat, FPS) is None
    assert plan["action"] == jc.CANNOT_TELL
    assert all(a is b for a, b in zip(jc.apply_treatment(flat, plan), flat, strict=True))


@requires_cv2
def test_the_same_frames_give_the_same_plan_and_picture() -> None:
    parent, clip = _clip(pan=22.0, zoom=0.04), _clip()

    first, second = _plan(parent, clip), _plan(parent, clip)

    assert first == second
    for a, b in zip(jc.apply_treatment(clip, first), jc.apply_treatment(clip, second), strict=True):
        assert np.array_equal(a, b)


def test_a_plan_of_another_schema_is_refused() -> None:
    with pytest.raises(ValueError):
        jc.apply_treatment(_blank(2), {"schema": "other", "action": jc.CARRY_ON})
