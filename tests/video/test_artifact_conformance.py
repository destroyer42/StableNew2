"""Synthetic history only. No backend, media or share required."""

from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest

from src.video.artifact_conformance import Mp4Evidence, PngFrames, validate_comfy_artifact
from src.video.comfy_workflow_backend import ComfyWorkflowVideoBackend


def descriptor(name):
    return {"filename": name, "type": "output", "subfolder": "video"}


def frames(*indices):
    return {"images": [descriptor(f"take_{i}_.png") for i in indices]}


SMOKE = {"images": [descriptor("sample.mp4") | {"format": "video/mp4"}], "animated": [True]}
STREAM = Mp4Evidence("video/sample.mp4", "h264", 17, Fraction(16))


def test_save_image_preserves_windows_encoder_contract():
    node = frames(*range(17, 0, -1))
    original = deepcopy(node)
    expected = PngFrames(tuple(f"video/take_{i}_.png" for i in range(1, 18)), Fraction(24))
    assert validate_comfy_artifact(node, mode="frames", frame_count=17, fps=24) == expected
    assert node == original
    rate = Fraction(24000, 1001)
    assert (
        validate_comfy_artifact(frames(9, 10), mode="frames", frame_count=2, fps=rate).fps == rate
    )


@pytest.mark.parametrize("key", ["images", "videos", "gifs"])
def test_direct_video_requires_its_own_contract(key):
    node = {key: SMOKE["images"], "animated": [True]}
    assert (
        validate_comfy_artifact(node, mode="h264_mp4", frame_count=17, fps=16, stream=STREAM)
        == STREAM
    )
    with pytest.raises(ValueError, match="PNG"):
        validate_comfy_artifact(node, mode="frames", frame_count=17, fps=24)


@pytest.mark.parametrize(
    "stream",
    [
        None,
        replace(STREAM, codec="hevc"),
        replace(STREAM, path="elsewhere.mp4"),
        replace(STREAM, frame_count=16),
        replace(STREAM, fps=Fraction(24)),
    ],
)
def test_suffix_cannot_establish_stream_contract(stream):
    with pytest.raises(ValueError, match="evidence|mismatch"):
        validate_comfy_artifact(SMOKE, mode="h264_mp4", frame_count=17, fps=16, stream=stream)


@pytest.mark.parametrize(
    "node",
    [
        {},
        None,
        {"images": {}},
        {"images": [None]},
        {"images": [{}]},
        frames(1),
        frames(1, 2, 3),
        frames(1, 3),
        frames(2, 2),
        frames(1, "01"),
        frames(1, 2) | {"videos": SMOKE["images"]},
        frames(1, 2) | {"animated": [True]},
        *[
            {"images": [descriptor("take_1_.png"), bad]}
            for bad in [
                descriptor("take_2_.jpg"),
                descriptor("take_2_.png") | {"format": "video/mp4"},
                descriptor("other_2_.png"),
                descriptor("take_.png"),
                descriptor("take_2_.png") | {"type": "temp"},
                descriptor("take_2_.png") | {"animated": True},
                descriptor("take_2_.png") | {"subfolder": "../escape"},
                descriptor("C:\\take_2_.png"),
                descriptor("/take_2_.png"),
            ]
        ],
    ],
)
def test_invalid_frames_never_truncated_deduplicated_or_skipped(node):
    with pytest.raises(ValueError):
        validate_comfy_artifact(node, mode="frames", frame_count=2, fps=24)


@pytest.mark.parametrize("count,rate", [(True, 24), (1, False), (1, 0), (0, 24), (1, 23.98)])
def test_invalid_timing(count, rate):
    with pytest.raises(ValueError):
        validate_comfy_artifact(frames(1), mode="frames", frame_count=count, fps=rate)


def test_windows_history_resolution_still_handles_thumbnail_and_video(tmp_path: Path):
    history = {"outputs": {"11": frames(1), "58": SMOKE}}
    resolved = ComfyWorkflowVideoBackend()._resolve_output_paths(
        history_entry=history, compiled_outputs={"output_dir": str(tmp_path)}
    )
    assert resolved["primary_path"] == str(tmp_path / "video/sample.mp4")
    assert resolved["output_paths"] == [resolved["primary_path"]]
    assert resolved["frame_paths"] == [str(tmp_path / "video/take_1_.png")]
    with pytest.raises(ValueError, match="one direct MP4"):
        validate_comfy_artifact(
            history["outputs"]["11"], mode="h264_mp4", frame_count=17, fps=16, stream=STREAM
        )


@pytest.mark.parametrize("extra", [{"codec": "hevc"}, {"format": "image/png"}])
def test_conflicting_direct_video_metadata(extra):
    node = {"images": [descriptor("sample.mp4") | extra]}
    with pytest.raises(ValueError, match="metadata"):
        validate_comfy_artifact(node, mode="h264_mp4", frame_count=17, fps=16, stream=STREAM)
