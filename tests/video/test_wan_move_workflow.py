"""The hidden experimental Wan-Move workflow (MOVE-A)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.controller.video_workflow_controller import VideoWorkflowController
from src.video import make_modes as mm
from src.video.movement_paths import compile_movement_paths
from src.video.video_backend_types import VideoExecutionRequest
from src.video.workflow_catalog import build_builtin_workflow_specs
from src.video.workflow_catalog_wan_a14b import WAN_A14B_MODEL_FILES
from src.video.workflow_catalog_wan_move import (
    WAN_MOVE_ID,
    WAN_MOVE_MODEL_FILES,
    WAN_MOVE_TRACKS_INPUT,
    build_wan_move_spec,
)
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_contracts import WORKFLOW_CAP_MOTION_PATHS
from src.video.workflow_frame_count import (
    frame_count_advisory,
    legal_frame_counts,
    parse_frame_count,
)
from src.video.workflow_tasks import TASKS, choose_workflow, eligible_workflows

_TRACKS = compile_movement_paths(
    {
        "version": 1,
        "frame": {"width": 832, "height": 480, "crop": {"x": 0, "y": 0, "width": 1, "height": 1}},
        "paths": [{"kind": "hold", "spot": {"x": 0.5, "y": 0.5}}],
    },
    width=832,
    height=480,
    length=81,
).track_coords


def _request(tmp_path: Path, workflow_inputs: dict) -> VideoExecutionRequest:
    return VideoExecutionRequest(
        backend_id="comfy",
        stage_name="video_workflow",
        stage_config={
            "seed": 7,
            "frame_count": 81,
            "source_preparation": {"target_dimensions": {"width": 832, "height": 480}},
        },
        output_dir=tmp_path,
        input_image_path=tmp_path / "source.png",
        prompt="the boat drifts right",
        negative_prompt="blurry",
        job_id="job-1",
        workflow_inputs=workflow_inputs,
    )


def test_graph_uses_the_core_wan_move_nodes() -> None:
    spec = build_wan_move_spec()
    graph = spec.backend_defaults["prompt_template"]
    kinds = [node["class_type"] for node in graph.values()]
    for kind in ("LoadImage", "WanMoveTracksFromCoords", "WanMoveTrackToVideo", "KSampler"):
        assert kinds.count(kind) == 1
    assert "VAEDecode" in kinds and "SaveImage" in kinds
    assert "WanTrackToVideo" not in kinds
    assert "track_mask" not in json.dumps(graph)
    declared = {d.locator for d in spec.dependency_specs if d.dependency_kind == "stock_node"}
    assert declared == set(kinds)


def test_it_is_experimental_opt_in_and_never_a_default() -> None:
    spec = build_wan_move_spec()
    assert spec.workflow_version == "1.0.0"
    assert spec.governance_state == "experimental"
    assert WORKFLOW_CAP_MOTION_PATHS in spec.capability_tags
    assert spec.backend_defaults["picker_default"] is False
    assert spec.backend_defaults["make_video_default"] is False
    assert spec.backend_defaults["operator_projection"]["not_task_default"] is True
    assert "resource_readiness" not in spec.backend_defaults  # nothing measured, nothing claimed


def test_every_model_file_has_a_full_sha256_and_shares_the_recorded_pins() -> None:
    digests = {name: digest for _id, name, _hint, digest in WAN_MOVE_MODEL_FILES}
    assert len(digests) == 5
    assert all(len(d) == 64 and int(d, 16) >= 0 for d in digests.values())
    a14b = {entry[1]: entry[3] for entry in WAN_A14B_MODEL_FILES}
    assert digests["wan_2.1_vae.safetensors"] == a14b["wan_2.1_vae.safetensors"]


def test_compile_refuses_a_job_without_paths(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=WAN_MOVE_TRACKS_INPUT):
        WorkflowCompiler().compile(build_wan_move_spec(), _request(tmp_path, {}))


def test_compile_puts_the_tracks_on_the_node_unchanged(tmp_path: Path) -> None:
    compiled = WorkflowCompiler().compile(
        build_wan_move_spec(), _request(tmp_path, {WAN_MOVE_TRACKS_INPUT: _TRACKS})
    )
    prompt = compiled.backend_payload["prompt"]
    by_kind = {node["class_type"]: node["inputs"] for node in prompt.values()}
    assert by_kind["WanMoveTracksFromCoords"]["track_coords"] == _TRACKS
    assert by_kind["WanMoveTrackToVideo"]["width"] == 832
    assert by_kind["WanMoveTrackToVideo"]["length"] == 81
    assert by_kind["KSampler"]["seed"] == 7
    assert by_kind["SaveImage"]["filename_prefix"] == "stablenew/wan_move_job-1"


def test_no_task_or_engine_list_offers_it() -> None:
    record = build_wan_move_spec().to_dict()
    for task in TASKS:
        assert eligible_workflows(task.task_id, [record]) == []
        assert choose_workflow(task.task_id, [record], pinned_workflow_id=WAN_MOVE_ID) is None
    for mode in mm.MAKE_MODES:
        assert mm.engines_for(mode.task_id, [record]) == ()
    assert mm.phone_supports(record) == ()
    assert [(item.workflow_id, item.reason) for item in mm.excluded_engines([record])] == [
        (WAN_MOVE_ID, mm.NEEDS_PATHS_REASON)
    ]


def test_it_is_registered_once_and_no_other_version_or_task_list_has_it() -> None:
    specs = [s for s in build_builtin_workflow_specs() if s.workflow_id == WAN_MOVE_ID]
    assert [s.to_dict() for s in specs] == [build_wan_move_spec().to_dict()]
    records = VideoWorkflowController(app_controller=None).list_workflow_specs()
    assert WAN_MOVE_ID in {record["workflow_id"] for record in records}
    for task in TASKS:
        offered = eligible_workflows(task.task_id, records)
        assert WAN_MOVE_ID not in {record["workflow_id"] for record in offered}
    for mode in mm.MAKE_MODES:
        engines = mm.engines_for(mode.task_id, records)
        assert WAN_MOVE_ID not in {engine.workflow_id for engine in engines}


def test_clips_past_81_frames_are_allowed_with_the_advisory_and_122_is_refused() -> None:
    spec = build_wan_move_spec()
    policy = spec.backend_defaults["frame_count_policy"]
    assert legal_frame_counts(spec)[-1] == 121
    assert parse_frame_count(spec, 121) == 121
    with pytest.raises(ValueError, match="cannot generate 125 frames"):
        parse_frame_count(spec, 125)
    assert frame_count_advisory(policy, 81) == ""
    assert frame_count_advisory(policy, 17) == ""
    assert "Longer than 81 frames" in frame_count_advisory(policy, 85)
    assert "Longer than 81 frames" in frame_count_advisory(policy, 121)
    assert policy["default"] == 81


def test_drawn_tracks_cover_every_frame_of_a_121_frame_clip() -> None:
    document = {
        "version": 1,
        "frame": {"width": 832, "height": 480, "crop": {"x": 0, "y": 0, "width": 1, "height": 1}},
        "paths": [{"kind": "hold", "spot": {"x": 0.5, "y": 0.5}}],
    }
    tracks = compile_movement_paths(document, width=832, height=480, length=121).track_coords
    parsed = json.loads(tracks) if isinstance(tracks, str) else tracks
    assert parsed
    for track in parsed:
        assert len(track) == 121
