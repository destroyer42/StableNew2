"""VIDEO-09A: the face-detail nodes on CPU (box smoothing, crop and paste, feathering) and the pass graph."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.video import comfy_face_detail_pass as face_pass
from src.video.comfy_finishing_passes import pass_install_issues
from tests.helpers.owned_comfy_node import OWNED_NODES, load_owned_node

NODE_FILE = OWNED_NODES / "stablenew_face_detail.py"


@pytest.fixture
def node(monkeypatch):
    return load_owned_node(NODE_FILE, monkeypatch)


def _box(x: float, y: float, size: float = 20.0) -> dict:
    return {"x": x, "y": y, "width": size, "height": size, "label": "face", "score": 0.9}


# ------------------------------------------------------------------ tracking and smoothing


def test_one_face_is_followed_and_another_is_not_taken_for_it(node) -> None:
    per_frame = [
        [_box(0, 0, 10), _box(100, 100, 30)],  # the larger face is followed
        [_box(2, 2, 10), _box(104, 100, 30)],
        [_box(4, 4, 10)],  # it is gone; the small far face is someone else
        [_box(108, 100, 30)],
    ]
    track = node.track_face(per_frame)
    assert track[0] == (115.0, 115.0, 30.0) and track[1] == (119.0, 115.0, 30.0)
    assert track[2] is None and track[3] == (123.0, 115.0, 30.0)


def test_short_gaps_are_interpolated_and_long_ones_are_not_pasted(node) -> None:
    track = [None, (0.0, 0.0, 10.0), None, (10.0, 20.0, 10.0), None, None, None, (30.0, 20.0, 10.0)]
    boxes, seen = node.fill_gaps(track, max_gap=1)
    assert boxes[0] == boxes[1] and boxes[2] == (5.0, 10.0, 10.0)
    assert seen == [False, True, True, True, False, False, False, True]
    with pytest.raises(node.FaceDetailRefused, match="no face"):
        node.fill_gaps([None, None], max_gap=8)


def test_smoothing_keeps_a_still_box_and_flattens_a_jitter(node) -> None:
    assert node.moving_average([5.0] * 4, 9) == [5.0] * 4
    smooth = node.moving_average([0.0, 9.0, 0.0, 9.0, 0.0, 9.0], 3)
    assert smooth[1:-1] == [3.0, 6.0, 3.0, 6.0]
    assert node.moving_average([1.0, 2.0], 1) == [1.0, 2.0]


def test_squares_are_padded_and_stay_inside_the_picture(node) -> None:
    boxes = [(5.0, 5.0, 20.0), (95.0, 55.0, 20.0), (50.0, 30.0, 500.0)]
    squares = node.square_boxes(boxes, width=100, height=60, padding=2.0, window=1)
    assert squares == [(0, 0, 40), (60, 20, 40), (20, 0, 60)]


def test_weights_fade_towards_frames_without_the_face(node) -> None:
    assert node.paste_weights([True, True, True, False, True], 1) == [1.0, 1.0, 0.5, 0.0, 0.5]
    assert node.paste_weights([True, True], 4) == [1.0, 1.0]


def test_the_feather_rises_from_each_edge_to_one(node) -> None:
    line = node.feather_profile(20, 0.25)
    assert line == line[::-1] and line[10] == 1.0 and 0 < line[0] < 0.1
    assert all(a <= b for a, b in zip(line[:9], line[1:10], strict=True))
    assert node.feather_profile(8, 0.0) == [1.0] * 8
    assert node.clip_length(1) == 1 and node.clip_length(6) == 9 and node.clip_length(81) == 81


# ------------------------------------------------------------------ crop and paste


def _clip(frames: int = 6):
    torch = pytest.importorskip("torch")
    generator = torch.Generator().manual_seed(0)
    return torch.rand((frames, 64, 96, 3), generator=generator)


def test_cropping_then_pasting_changes_only_the_square_of_frames_with_the_face(node) -> None:
    torch = pytest.importorskip("torch")  # CI has no torch: only these two tests need it
    images = _clip()
    boxes = [[_box(30, 20, 16)]] * 3 + [[]] * 3
    crops, track, first = node.StableNewFaceTrackCrop().apply(
        images, boxes, size=32, padding=2.0, smoothing=1, max_gap=0, fade=0
    )
    assert crops.shape == (9, 32, 32, 3) and torch.equal(first, crops[:1])
    assert track["squares"][0] == (22, 12, 32)  # as large as the crop, so it is cut unscaled
    assert torch.allclose(crops[0], images[0, 12:44, 22:54], atol=1e-6)

    (out,) = node.StableNewFacePaste().apply(images, torch.zeros_like(crops), track, feather=0.25)

    assert out.shape == images.shape and torch.equal(out[3:], images[3:])
    assert torch.equal(out[0, :12], images[0, :12]) and torch.equal(
        out[0, :, :22], images[0, :, :22]
    )
    assert torch.equal(out[0, :, 54:], images[0, :, 54:]) and torch.equal(
        out[0, 44:], images[0, 44:]
    )
    assert out[0, 28, 38].abs().max() == 0  # the middle is all repaired picture
    assert torch.allclose(
        out[0, 12, 38], images[0, 12, 38], atol=0.05
    )  # the edge is nearly original
    assert torch.equal(images, _clip())  # the input clip is not written to


def test_pasting_the_untouched_crop_back_leaves_the_clip_as_it_was(node) -> None:
    torch = pytest.importorskip("torch")  # CI has no torch: only these two tests need it
    images = _clip(5)
    crops, track = node.crop_face(
        images, [[_box(30, 20, 16)]] * 5, size=32, padding=2.0, window=1, max_gap=8, fade=4
    )
    assert torch.allclose(node.paste_face(images, crops, track, feather=0.15), images, atol=1e-6)


def test_boxes_or_a_track_from_another_clip_are_refused(node) -> None:
    images = _clip()
    with pytest.raises(node.FaceDetailRefused, match="5 frames of face boxes"):
        node.crop_face(images, [[_box(1, 1)]] * 5, size=32, padding=2, window=1, max_gap=0, fade=0)
    crops, track = node.crop_face(
        images, [[_box(1, 1)]] * 6, size=32, padding=2, window=1, max_gap=0, fade=0
    )
    with pytest.raises(node.FaceDetailRefused, match="another clip"):
        node.paste_face(images[:5], crops, track, feather=0.1)
    with pytest.raises(node.FaceDetailRefused, match="repaired frames"):
        node.paste_face(images, crops[:5], track, feather=0.1)


# ------------------------------------------------------------------ the registered pass


def _graph(**extra):
    return face_pass.build_face_detail_prompt(
        "v", frame_count=81, seed=0, filename_prefix="p", **extra
    )


def test_the_graph_uses_the_declared_nodes_and_is_pinned(node) -> None:
    graph = _graph()
    assert {n["class_type"] for n in graph.values()} == set(face_pass.FACE_DETAIL_PASS.nodes)
    assert set(node.NODE_CLASS_MAPPINGS) <= set(face_pass.FACE_DETAIL_PASS.nodes)
    for entry in graph.values():
        for value in entry["inputs"].values():
            assert not isinstance(value, list) or value[0] in graph
    blob = json.dumps(
        {"graph": graph, "files": [asdict(i) for i in face_pass.FACE_DETAIL_PASS.files]},
        sort_keys=True,
        separators=(",", ":"),
    )
    assert hashlib.sha256(blob.encode()).hexdigest() == face_pass.FACE_DETAIL_PASS.pinned_digest
    assert graph["14"]["inputs"]["length"] == 81 and graph["16"]["inputs"]["denoise"] == 0.3
    assert graph["18"]["inputs"]["images"] == ["2", 0]


def test_a_character_lora_sits_on_the_low_noise_expert_only_when_asked_for() -> None:
    assert "8" not in _graph()
    graph = _graph(character_lora="her.safetensors", character_strength=0.8)
    assert graph["8"]["inputs"]["model"] == ["7", 0] and graph["9"]["inputs"]["model"] == ["8", 0]
    assert graph["8"]["inputs"]["strength_model"] == 0.8


def test_the_install_check_names_the_missing_detector_model(tmp_path: Path) -> None:
    for relative, node_ids in face_pass.FACE_DETAIL_PASS.core_nodes:
        source = tmp_path / relative
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("\n".join(f'node_id="{name}",' for name in node_ids), encoding="utf-8")
    config = SimpleNamespace(command=("python", "main.py"), working_dir=str(tmp_path))
    issues = pass_install_issues(face_pass.FACE_DETAIL_PASS, config)
    assert len(issues) == len(face_pass.FACE_DETAIL_PASS.files)
    assert "mediapipe_face_fp32.safetensors" in issues[0] and "models/detection" in issues[0]
