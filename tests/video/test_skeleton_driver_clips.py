"""Code-made stick-figure driver clips: movement rules, determinism and the written files (CPU, FFmpeg only)."""

from __future__ import annotations

import hashlib
import json
import math
import subprocess

import numpy as np
import pytest

from src.pipeline.video import resolve_ffmpeg_executable
from src.video import skeleton_driver_clips as clips
from src.video.motion_source_preparation import target_pixel_format
from tools import make_skeleton_driver_clips as tool

INDEX = {name: i for i, name in enumerate(clips.POINT_NAMES)}
BONES = (
    ("shoulder", "elbow", clips._UPPER_ARM),
    ("elbow", "wrist", clips._FOREARM),
    ("hip", "knee", clips._THIGH),
    ("knee", "ankle", clips._SHIN),
)


def _settings(movement: clips.Movement, frame: int) -> dict[str, float]:
    return {name: clips._value(track, frame) for name, track in movement.tracks.items()}


def _x(pose, name):
    return pose[INDEX[name]][0]


def _y(pose, name):
    return pose[INDEX[name]][1]


def _need_ffmpeg():
    ffmpeg = resolve_ffmpeg_executable()
    if ffmpeg is None:
        pytest.skip("FFmpeg is not installed")
    return ffmpeg


def test_the_four_movements_exist():
    assert set(clips.MOVEMENTS) == {"pace_left", "turn_around", "sit_down", "wave"}


@pytest.mark.parametrize("movement_id", sorted(clips.MOVEMENTS))
def test_limbs_keep_their_length_and_stay_on_the_canvas(movement_id):
    movement = clips.MOVEMENTS[movement_id]
    for frame in range(clips.FRAMES):
        points, _ = clips.joints(_settings(movement, frame))
        for side in ("right", "left"):
            for a, b, length in BONES:
                got = math.dist(points[INDEX[f"{side}_{a}"]], points[INDEX[f"{side}_{b}"]])
                assert got == pytest.approx(length, abs=0.01), (frame, side, a)
        assert all(0 <= x < 768 and 0 <= y < 1024 for x, y, _z in points)


@pytest.mark.parametrize("movement_id", sorted(clips.MOVEMENTS))
def test_a_foot_moves_only_while_it_is_lifted(movement_id):
    movement = clips.MOVEMENTS[movement_id]
    for key, side in (("r", "right"), ("l", "left")):
        for frame in range(clips.FRAMES - 1):
            now, after = _settings(movement, frame), _settings(movement, frame + 1)
            if now.get(f"{key}_lift", 0.0) or after.get(f"{key}_lift", 0.0):
                continue
            index = INDEX[f"{side}_ankle"]
            assert clips.joints(now)[0][index] == clips.joints(after)[0][index]


@pytest.mark.parametrize("movement_id", sorted(clips.MOVEMENTS))
def test_every_movement_starts_from_the_same_pose_and_moves_smoothly(movement_id):
    poses = np.array(clips.movement_keypoints(clips.MOVEMENTS[movement_id]))
    assert poses.shape == (121, 18, 3)
    rest = clips.movement_keypoints(clips.Movement("rest", "Rest"), frames=1)[0]
    assert poses[0].tolist() == rest
    assert np.abs(np.diff(poses[:, :, :2], axis=0)).max() < 30


def test_what_each_movement_does():
    first, last = {}, {}
    for name, movement in clips.MOVEMENTS.items():
        poses = clips.movement_keypoints(movement)
        first[name], last[name] = poses[0], poses[-1]
    pace = clips.MOVEMENTS["pace_left"]
    moved = [
        a[0] - b[0]
        for a, b in zip(
            clips.movement_keypoints(pace)[-1], clips.movement_keypoints(pace)[0], strict=True
        )
    ]
    assert moved == pytest.approx([-110.0] * 18, abs=0.02)

    turned = last["turn_around"]
    assert _x(first["turn_around"], "right_shoulder") < _x(first["turn_around"], "left_shoulder")
    assert _x(turned, "right_shoulder") > _x(turned, "left_shoulder")
    assert [n for n in clips.POINT_NAMES if turned[INDEX[n]][2] == 0.0] == [
        "nose",
        "right_eye",
        "left_eye",
    ]
    assert _y(last["sit_down"], "right_hip") - _y(first["sit_down"], "right_hip") > 120

    wave = clips.movement_keypoints(clips.MOVEMENTS["wave"])
    assert all(_y(pose, "right_wrist") < _y(pose, "right_shoulder") for pose in wave[36:87])
    assert min(_x(pose, "right_wrist") for pose in wave) > 384 - 240
    side = np.sign(np.diff([_x(pose, "right_wrist") for pose in wave[36:87]]))
    assert int((np.diff(side[side != 0]) != 0).sum()) >= 5
    assert [p[INDEX["left_wrist"]] for p in wave] == [wave[0][INDEX["left_wrist"]]] * 121


def test_another_size_keeps_the_proportions():
    base = clips.movement_keypoints(clips.MOVEMENTS["wave"], frames=1)[0]
    tall = clips.movement_keypoints(clips.MOVEMENTS["wave"], (576, 1024), frames=1)[0]
    scale = 0.75
    for (x, y, _), (tx, ty, _t) in zip(base, tall, strict=True):
        assert (tx, ty) == pytest.approx((x * scale, y * scale + 128), abs=0.011)


def test_a_hidden_point_is_not_drawn():
    pose = clips.movement_keypoints(clips.MOVEMENTS["wave"], frames=1)[0]
    x, y, _ = pose[INDEX["left_ankle"]]
    assert clips.render_frame(pose, clips.BASE_SIZE)[round(y), round(x)].any()
    pose[INDEX["left_ankle"]][2] = 0.0
    assert not clips.render_frame(pose, clips.BASE_SIZE)[round(y), round(x)].any()


@pytest.mark.parametrize("size", [(767, 1024), (128, 512), (768, 4096)])
def test_unusable_sizes_are_refused(size):
    with pytest.raises(clips.SkeletonClipError, match="even number"):
        clips.check_size(size)


def test_an_impossible_leg_and_an_unknown_setting_are_refused():
    with pytest.raises(clips.SkeletonClipError, match="cannot span"):
        clips.joints({"r_foot_x": -300.0})
    with pytest.raises(clips.SkeletonClipError, match="unknown joint settings: tail"):
        clips.joints({"tail": 1.0})


def test_the_same_poses_give_the_same_file_and_nothing_is_replaced(tmp_path):
    ffmpeg = _need_ffmpeg()
    size = (384, 512)
    poses = clips.movement_keypoints(clips.MOVEMENTS["wave"], size)[28:36]
    records = []
    for name in ("a", "b"):
        target = tmp_path / name / "clip.mp4"
        records.append(
            clips.write_clip(
                poses, size, target, ffmpeg=ffmpeg, clip_id="w", label="Wave", source="keyframes"
            )
        )
        assert hashlib.sha256(target.read_bytes()).hexdigest() == records[-1]["clip_sha256"]
        assert json.loads(target.with_suffix(".json").read_text("utf-8")) == records[-1]
    assert records[0] == records[1]
    # The record alone is enough to draw the clip again.
    pixels = hashlib.sha256()
    for pose in records[0]["poses"]:
        pixels.update(clips.render_frame(pose, size).tobytes())
    assert pixels.hexdigest() == records[0]["pixels_sha256"]

    before = (tmp_path / "a" / "clip.mp4").read_bytes()
    with pytest.raises(clips.SkeletonClipError, match="already exists"):
        clips.write_clip(
            poses,
            size,
            tmp_path / "a" / "clip.mp4",
            ffmpeg=ffmpeg,
            clip_id="w",
            label="",
            source="",
        )
    assert (tmp_path / "a" / "clip.mp4").read_bytes() == before


def test_the_tool_writes_a_full_clip(tmp_path, capsys):
    _need_ffmpeg()
    args = ["--out", str(tmp_path), "--movement", "sit_down", "--size", "256x384"]
    assert tool.main(args) == 0
    record = json.loads((tmp_path / "sit_down_256x384.json").read_text("utf-8"))
    assert (record["frames"], record["fps"], record["width"], record["height"]) == (
        121,
        24,
        256,
        384,
    )
    assert (tmp_path / "sit_down_256x384.mp4").stat().st_size > 0
    # The driver forms must be able to use it: they refuse a pixel format they cannot keep.
    seen = subprocess.run(
        [str(_need_ffmpeg()), "-hide_banner", "-i", str(tmp_path / "sit_down_256x384.mp4")],
        capture_output=True,
        check=False,
    ).stderr.decode("utf-8", errors="replace")
    assert f"{clips.PIXEL_FORMAT}(" in seen or f"{clips.PIXEL_FORMAT}," in seen
    assert target_pixel_format(clips.PIXEL_FORMAT) == clips.PIXEL_FORMAT
    assert tool.main(args) == 1
    assert "already exists" in capsys.readouterr().err
