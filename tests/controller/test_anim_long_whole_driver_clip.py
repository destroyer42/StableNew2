"""ANIM-LONG: the whole-driver facade -- one preparation per segment with that segment's own workflow, the intent, and
the ONE frozen NJR (continuation segments, per-segment driver windows, the join blend, the cache versions).

No GPU, ComfyUI or network: the catalog, the NJR builder and admission run on temporary files.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.controller.video_workflow_controller import VideoWorkflowController
from src.controller.whole_driver_clip import (
    WholeDriverClipError,
    build_whole_driver_njr,
    driver_window_requests,
    plan_for_driver,
    prepare_driver_windows,
    segment_seeds,
    whole_driver_sequence_intent,
    workflows_for,
)
from src.video.sequence_admission import verify_segment_drivers
from src.video.sequence_plan import SequencePlan
from src.video.workflow_catalog_wan_animate2 import (
    WAN_ANIMATE2_CONTINUE_CACHE_VERSION,
    WAN_ANIMATE2_CONTINUE_ID,
    WAN_ANIMATE2_CONTINUE_VERSION,
    WAN_ANIMATE2_DRIVE_ID,
)
from tests.video.test_vux9b_driven_segments import driver_file, prepared_record

FIRST = (WAN_ANIMATE2_DRIVE_ID, "1.4.0")
LATER = (WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_CONTINUE_VERSION)


def _controller(tmp_path: Path) -> VideoWorkflowController:
    return VideoWorkflowController(
        app_controller=SimpleNamespace(job_service=None, output_dir=str(tmp_path / "output"))
    )


def _plan(controller: VideoWorkflowController, frames: int = 241, **kwargs: Any) -> Any:
    return plan_for_driver(controller._workflow_registry, frames, **kwargs)


def test_workflows_follow_the_cache_choice() -> None:
    assert workflows_for(False) == (FIRST, LATER)
    assert workflows_for(True) == (
        (WAN_ANIMATE2_DRIVE_ID, "1.5.0"),
        (WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_CONTINUE_CACHE_VERSION),
    )


@pytest.mark.parametrize(
    ("engine", "use_cache", "first", "later"),
    [
        ("1.6.0", False, "1.6.0", "1.2.0"),
        ("1.6.0", True, "1.7.0", "1.3.0"),
        ("1.7.0", False, "1.6.0", "1.2.0"),
        ("1.5.0", False, "1.4.0", "1.0.0"),
    ],
)
def test_every_segment_stays_on_the_chosen_engines_runtime(
    tmp_path: Path, engine: str, use_cache: bool, first: str, later: str
) -> None:
    """VIDEO-01-HELPERS: a ComfyUI v0.48.2 engine never plans a v0.38.0 segment, nor the reverse."""

    plan = _plan(_controller(tmp_path), use_cache=use_cache, engine=(WAN_ANIMATE2_DRIVE_ID, engine))

    assert [(s.workflow_id, s.workflow_version) for s in plan.segments] == [
        (WAN_ANIMATE2_DRIVE_ID, first),
        (WAN_ANIMATE2_CONTINUE_ID, later),
    ]


def test_window_requests_cut_frames_or_seconds(tmp_path: Path) -> None:
    plan = _plan(_controller(tmp_path))
    frames = driver_window_requests(plan, {"cover": (480, 832)}, start=12)
    assert [(r["start"], r["end"], r["unit"], r["fps_conversion"]) for r in frames.values()] == [
        (12, 12 + 121, "frames", "none"),
        (12 + 120, 12 + 120 + 121, "frames", "none"),
    ]
    assert all(r["cover"] == (480, 832) for r in frames.values())

    seconds = driver_window_requests(plan, {}, start=1.5, convert=True)
    assert [(r["start"], r["end"], r["unit"], r["fps_conversion"]) for r in seconds.values()] == [
        (1.5, None, "seconds", "workflow_rate"),
        (6.5, None, "seconds", "workflow_rate"),
    ]


def test_a_driver_that_fits_one_clip_is_not_a_sequence(tmp_path: Path) -> None:
    plan = _plan(_controller(tmp_path), 97)
    assert plan.single_clip
    with pytest.raises(WholeDriverClipError, match="fits in one clip"):
        driver_window_requests(plan, {})
    with pytest.raises(WholeDriverClipError, match="fits in one clip"):
        whole_driver_sequence_intent(plan, driver_path="d.mp4", prepared={}, prompt="x")


def test_each_segment_is_prepared_once_with_its_own_workflow(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    plan = _plan(controller)
    calls: list[tuple[str, str, int, dict[str, Any]]] = []

    def prepare(spec: Any, form: Any, request: Any, root: Any, cancel: Any) -> Any:
        calls.append((spec.workflow_id, spec.workflow_version, form["frame_count"], dict(request)))
        return SimpleNamespace(prepared=True, record={"frames": form["frame_count"]})

    records = prepare_driver_windows(
        plan,
        registry=controller._workflow_registry,
        form_data={"pose_video_path": "C:/walk.mp4"},
        base_request={"cover": (480, 832)},
        output_root=str(tmp_path),
        prepare=prepare,
    )

    assert [(c[0], c[1], c[2], c[3]["start"], c[3]["end"]) for c in calls] == [
        (FIRST[0], "1.4.0", 121, 0, 121),
        (LATER[0], LATER[1], 121, 120, 241),
    ]
    assert records == {0: {"frames": 121}, 1: {"frames": 121}}

    def fails(*_args: Any) -> Any:
        return SimpleNamespace(prepared=False, record=None, message="The clip ended early.")

    with pytest.raises(WholeDriverClipError, match="Segment 1: The clip ended early"):
        prepare_driver_windows(
            plan,
            registry=controller._workflow_registry,
            form_data={},
            base_request={},
            output_root=str(tmp_path),
            prepare=fails,
        )


def test_the_intent_carries_one_driver_block_and_the_blend_per_later_segment(
    tmp_path: Path,
) -> None:
    plan = _plan(_controller(tmp_path), 481, join_blend_frames=4)
    intent = whole_driver_sequence_intent(
        plan,
        driver_path="C:/walk.mp4",
        prepared={},
        prompt="she walks",
        operator_controls={"reference_image_strength": 1.15},
        seeds=segment_seeds(7, 4),
    )

    assert intent["assembly"] == {"enabled": True, "clip_name": "whole_driver"}
    assert [
        (s["workflow_id"], s["frame_count"], s["overlap_frames"]) for s in intent["segments"]
    ] == [
        (FIRST[0], 121, 0),
        (LATER[0], 121, 1),
        (LATER[0], 121, 1),
        (LATER[0], 121, 1),
    ]
    assert [s.get("seam_blend_frames") for s in intent["segments"]] == [None, 4, 4, 4]
    assert [s["seed"] for s in intent["segments"]] == [7, 8, 9, 10]
    assert [
        (s["driver"]["window_start"], s["driver"]["window_end"]) for s in intent["segments"]
    ] == [
        (0, 121),
        (120, 241),
        (240, 361),
        (360, 481),
    ]
    assert all(
        s["driver"]["operator_controls"] == {"reference_image_strength": 1.15}
        for s in intent["segments"]
    )
    with pytest.raises(WholeDriverClipError, match="must be assembled"):
        whole_driver_sequence_intent(
            plan, driver_path="d.mp4", prepared={}, prompt="x", assemble=False
        )


def test_seeds_are_the_jobs_seed_plus_the_segment_or_left_to_admission() -> None:
    assert segment_seeds("11", 3) == {0: 11, 1: 12, 2: 13}
    assert segment_seeds("", 2) == {0: None, 1: None}
    assert segment_seeds("random", 2) == {0: None, 1: None}


def _build(tmp_path: Path, frames: int, *, cache: bool = False, blend: int = 0, **form: Any) -> Any:
    controller = _controller(tmp_path)
    plan = _plan(controller, frames, join_blend_frames=blend, use_cache=cache)
    original = driver_file(tmp_path / "walk.mp4")
    prepared = {
        s.index: prepared_record(
            tmp_path,
            original,
            s.frame_count,
            start=s.window_start,
            workflow=(s.workflow_id, s.workflow_version),
        )
        for s in plan.segments
    }
    source = tmp_path / "source.png"
    Image.new("RGB", (480, 832), (1, 2, 3)).save(source)
    built = build_whole_driver_njr(
        njr_builder=controller._njr_builder,
        registry=controller._workflow_registry,
        plan=plan,
        source_image_path=str(source),
        form_data={
            "prompt": "she walks",
            "experimental_opt_in": True,
            "seed": "5",
            "pose_video_path": str(original),
            "operator_controls": {
                "reference_image_strength": 1.3,
                "pose_end_percent": 0.85,
                "pose_prompt": "walking",
            },
            **form,
        },
        driver_path=str(original),
        prepared=prepared,
    )
    return plan, built, prepared


def test_a_whole_driver_clip_is_one_njr_with_a_continuation_per_later_segment(
    tmp_path: Path,
) -> None:
    plan, built, prepared = _build(tmp_path, 481, blend=4)

    stage = built.njr.workload.config["video_workflow"]
    frozen = SequencePlan.from_dict(stage["sequence_metadata"])
    assert (stage["workflow_id"], stage["workflow_version"]) == FIRST
    assert [(s.workflow_id, s.workflow_version) for s in frozen.segments] == [
        FIRST,
        LATER,
        LATER,
        LATER,
    ]
    assert [s.frame_count for s in frozen.segments] == [121] * 4
    assert [(s.driver.window_start, s.driver.window_end) for s in frozen.segments] == [
        (0, 121),
        (120, 241),
        (240, 361),
        (360, 481),
    ]
    assert [s.overlap_frames for s in frozen.segments] == [0, 1, 1, 1]
    assert not any(s.camera_join for s in frozen.segments)  # JOIN-CAM-2 is for Storyboard takes
    assert [s.seam_blend_frames for s in frozen.segments] == [0, 4, 4, 4]
    assert [s.anchor_policy for s in frozen.segments] == [
        "source",
        "carry_last_frame",
        "carry_last_frame",
        "carry_last_frame",
    ]
    # Every segment follows the job's own controls and its own prepared window.
    assert all(
        s.driver.controls["reference_image_strength"] == 1.3
        and s.driver.controls["pose_end_percent"] == 0.85
        for s in frozen.segments
    )
    assert [s.driver.pose_path for s in frozen.segments] == [
        prepared[i]["derived"]["path"] for i in range(4)
    ]
    assert frozen.assembled_frames == plan.total_frames == 481
    assert frozen.plan_origin["kind"] == "whole_driver" and frozen.plan_origin["segments"] == 4
    assert frozen.experimental_opt_in is True
    # The plan is frozen at admission, and every window verifies against its recorded bytes.
    verify_segment_drivers(frozen)
    assert frozen.to_dict()["plan_digest"] == stage["sequence_metadata"]["plan_digest"]


def test_the_cache_choice_runs_every_segment_on_a_cache_version(tmp_path: Path) -> None:
    _plan_, built, _prepared = _build(tmp_path, 241, cache=True)

    stage = built.njr.workload.config["video_workflow"]
    frozen = SequencePlan.from_dict(stage["sequence_metadata"])
    assert [(s.workflow_id, s.workflow_version) for s in frozen.segments] == [
        (WAN_ANIMATE2_DRIVE_ID, "1.5.0"),
        (WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_CONTINUE_CACHE_VERSION),
    ]
    assert frozen.plan_origin["pose_cache"] is True


def test_a_continuation_workflow_cannot_start_a_sequence(tmp_path: Path) -> None:
    from src.video.sequence_admission import freeze_sequence_plan
    from src.video.sequence_plan import STAGE_VIDEO_WORKFLOW, SequencePlanError

    controller = _controller(tmp_path)
    source = tmp_path / "source.png"
    Image.new("RGB", (480, 832), (1, 2, 3)).save(source)
    with pytest.raises(SequencePlanError, match="cannot be the first segment"):
        freeze_sequence_plan(
            {"segments": [{"frame_count": 41, "prompt": "x"}]},
            stage=STAGE_VIDEO_WORKFLOW,
            fps=24,
            base_workflow=LATER,
            registry=controller._workflow_registry,
            experimental_opt_in=True,
            target_size=(480, 832),
        )
