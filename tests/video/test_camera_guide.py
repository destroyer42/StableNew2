"""UNI3C-MORE-MOVES: the camera engine's graph, limits, guide video and mirrored truck right.

Offline: a fake depth estimate stands in for the model; no ComfyUI and no GPU."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.video import camera_guide
from src.video.conditioning_inputs import resolve_conditioning_inputs
from src.video.depth_map_resolver import DepthMapResolver
from src.video.video_backend_types import VideoExecutionRequest
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from src.video.workflow_catalog import build_builtin_workflow_specs
from src.video.workflow_catalog_wan_a14b_camera import WAN_A14B_CAMERA_ID
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_controls import resolve_operator_controls

SIZE = (64, 48)


@pytest.fixture
def spec():
    return next(s for s in build_builtin_workflow_specs() if s.workflow_id == WAN_A14B_CAMERA_ID)


def _flat_depth(picture: Image.Image) -> np.ndarray:
    return np.ones(picture.size[::-1], dtype=np.float32)


def _picture(tmp_path: Path) -> Path:
    """Dark on the left, light on the right, so a mirror or a side move can be seen."""

    pixels = np.zeros((SIZE[1], SIZE[0], 3), dtype=np.uint8)
    pixels[:, SIZE[0] // 2 :] = 200
    path = tmp_path / "source.png"
    Image.fromarray(pixels).save(path)
    return path


def _request(tmp_path: Path, spec, controls: dict) -> VideoExecutionRequest:
    return VideoExecutionRequest(
        backend_id="comfy",
        stage_name="video_workflow",
        stage_config={
            "seed": 1,
            "frame_count": 17,
            "source_preparation": {"target_dimensions": {"width": 64, "height": 48}},
            "operator_controls": controls,
        },
        output_dir=tmp_path,
        input_image_path=_picture(tmp_path),
        prompt="a person",
        negative_prompt="",
        job_id="job1",
        workflow_id=spec.workflow_id,
        workflow_version=spec.workflow_version,
        workflow_inputs={},
    )


def _resolve(spec, **controls):
    return resolve_operator_controls(spec, {"operator_controls": controls})


def test_each_move_has_its_own_usual_distance_and_limit(spec) -> None:
    assert _resolve(spec) == {
        "camera_move": "dolly_out",
        "camera_distance": 1.0,
        "camera_speed": 1.0,
    }
    for move, most, usual in (
        ("dolly_in", 1.0, 1.0),
        ("dolly_out", 2.5, 1.0),
        ("truck_left", 0.65, 0.65),
        ("truck_right", 0.65, 0.65),
    ):
        assert _resolve(spec, camera_move=move)["camera_distance"] == usual
        assert _resolve(spec, camera_move=move, camera_distance=most)["camera_distance"] == most
        with pytest.raises(ValueError, match="How far for .* must be between"):
            _resolve(spec, camera_move=move, camera_distance=most + 0.05)
    with pytest.raises(ValueError, match="Camera move must be one of"):
        _resolve(spec, camera_move="orbit")
    with pytest.raises(ValueError, match="How fast"):
        _resolve(spec, camera_speed=3)


def test_a_faster_move_arrives_early_and_holds() -> None:
    slow = camera_guide.camera_path("truck_left", 17, 2.0)
    fast = camera_guide.camera_path("truck_left", 17, 2.0, speed=2.0)

    assert np.allclose(slow[-1][1], fast[-1][1]) and slow[-1][1][0] < 0
    assert np.allclose(fast[8][1], fast[-1][1]) and not np.allclose(slow[8][1], slow[-1][1])


def test_the_guide_video_is_made_at_the_clip_size_and_truck_right_is_a_mirrored_left(
    tmp_path, spec, monkeypatch
) -> None:
    seen: list[np.ndarray] = []
    moves: list[str] = []
    real = camera_guide.camera_path
    monkeypatch.setattr(
        camera_guide,
        "camera_path",
        lambda move, *a, **k: moves.append(move) or real(move, *a, **k),
    )

    def estimate(picture: Image.Image) -> np.ndarray:
        seen.append(np.asarray(picture))
        return _flat_depth(picture)

    def encode(*, frame_paths, output_dir, stem, **_kwargs):  # the hosted runner has no FFmpeg
        video = Path(output_dir) / f"{stem}.mp4"
        video.write_bytes(b"mp4")
        return SimpleNamespace(video_path=str(video))

    monkeypatch.setattr(camera_guide, "encode_frames_out", encode)
    video = camera_guide.make_guide_video(
        _picture(tmp_path),
        {"camera_move": "truck_right"},
        size=SIZE,
        count=17,
        fps=16,
        output_dir=tmp_path,
        stem="guide",
        estimate=estimate,
    )

    assert video.is_file() and video.name == "guide.mp4"
    assert moves == ["truck_left"]
    assert seen[0].shape == (48, 64, 3) and seen[0][0, 0, 0] == 200  # the mirrored picture
    assert not (tmp_path / "conditioning" / "guide").exists()  # its frames are not kept


def test_the_graph_applies_uni3c_at_strength_two_on_both_experts(tmp_path, spec) -> None:
    request = _request(tmp_path, spec, _resolve(spec, camera_move="dolly_in"))
    request.stage_config["camera_guide"] = {"video_path": str(tmp_path / "guide.mp4")}

    graph = WorkflowCompiler().compile(spec, request).backend_payload["prompt"]

    applies = [n for n in graph.values() if n["class_type"] == "WanUni3CControlnetApply"]
    assert [n["inputs"]["strength"] for n in applies] == [2.0, 2.0]
    assert graph["13"]["inputs"]["model"] == ["33", 0] and graph["14"]["inputs"]["model"] == [
        "34",
        0,
    ]
    assert graph["30"]["inputs"]["file"] == str(tmp_path / "guide.mp4")
    assert not [n for n in graph.values() if n["class_type"] == "ImageFlip"]


def test_truck_right_flips_the_picture_in_and_the_frames_out(tmp_path, spec) -> None:
    request = _request(tmp_path, spec, _resolve(spec, camera_move="truck_right"))
    request.stage_config["camera_guide"] = {"video_path": str(tmp_path / "guide.mp4")}

    graph = WorkflowCompiler().compile(spec, request).backend_payload["prompt"]

    into = graph["10"]["inputs"]["start_image"][0]
    out = graph["16"]["inputs"]["images"][0]
    assert graph[into]["class_type"] == graph[out]["class_type"] == "ImageFlip"
    assert graph[into]["inputs"]["image"] == ["9", 0]
    assert graph[out]["inputs"]["image"] == ["15", 0]


def test_the_backend_step_makes_the_guide_before_compiling(tmp_path, spec, monkeypatch) -> None:
    made: dict = {}

    def fake(source, controls, **options):
        made.update(source=source, controls=dict(controls), **options)
        return tmp_path / "guide.mp4"

    monkeypatch.setattr(camera_guide, "make_guide_video", fake)
    request = _request(tmp_path, spec, _resolve(spec, camera_move="truck_left"))

    resolve_conditioning_inputs(spec, request, None, depth_resolver=DepthMapResolver())

    assert request.stage_config["camera_guide"] == {"video_path": str(tmp_path / "guide.mp4")}
    assert made["size"] == SIZE and made["count"] == 17 and made["fps"] == 16
    assert made["controls"]["camera_move"] == "truck_left"


def test_queueing_without_the_depth_model_is_refused(spec, monkeypatch) -> None:
    monkeypatch.setattr(camera_guide, "depth_model_dir", lambda: None)

    builder = VideoWorkflowNjrBuilder(
        workflow_registry=DefaultWorkflowRegistryPort(), output_dir_provider=lambda: "output"
    )

    valid, reason = builder.validate_form_data(
        {
            "workflow_id": spec.workflow_id,
            "frame_count": 81,
            "prompt": "a person",
            "experimental_opt_in": True,
        }
    )

    assert not valid and "Depth Anything V2 Small" in str(reason)


def test_the_phone_offers_the_same_moves_and_limits_as_the_pc() -> None:
    script = Path(
        "services/review_gateway/review_gateway/static/features/clips/camera.js"
    ).read_text(encoding="utf-8")
    rows = re.findall(r'\{ id: "(\w+)", most: ([\d.]+), usual: ([\d.]+) \}', script)

    assert [(a, float(b), float(c)) for a, b, c in rows] == [
        (move.move_id, move.maximum, move.usual) for move in camera_guide.MOVES
    ]
    assert f'const DEFAULT_MOVE = "{camera_guide.DEFAULT_MOVE}"' in script
