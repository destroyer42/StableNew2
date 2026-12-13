"""VUX-9b/9c: the Tk-free two-shot facade -- window requests, one preparation per driven shot, the NJR, the frame-rate
join and seam blend it declares, refusals."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.controller.two_shot_clip import (
    TwoShotClipError,
    build_two_shot_njr,
    check_plan,
    driver_window_requests,
    prepare_driver_windows,
    two_shot_sequence_intent,
)
from src.controller.video_workflow_controller import VideoWorkflowController
from src.video.sequence_plan import FPS_CONVERSION_RIFE_X4_NEAREST, SequencePlan
from src.video.storyboard_root import StoryboardRootError, check_clip_job
from src.video.two_shot_plan import (
    ORDER_DRIVEN_ONLY,
    ORDER_PROMPT_THEN_DRIVEN,
    TwoShotRequest,
    plan_two_shot,
    shot_engine,
)
from tests.helpers.storyboard_380 import FakeRepository
from tests.video.test_vux9b_driven_segments import driver_file, prepared_record

ANIMATE = ("wan_animate2_drive_i2v_v1", "1.3.0")
TI2V = ("wan22_ti2v_5b_i2v_v1", "1.3.0")
A14B = ("wan22_i2v_a14b_4step_v1", "1.0.0")


def _controller(tmp_path: Path) -> VideoWorkflowController:
    return VideoWorkflowController(
        app_controller=SimpleNamespace(job_service=None, output_dir=str(tmp_path / "output"))
    )


def _engine(controller: VideoWorkflowController, workflow: tuple[str, str]) -> Any:
    return shot_engine(controller._workflow_registry.get(*workflow), (480, 832))


def _split_plan(controller: VideoWorkflowController, frames: int = 97) -> Any:
    return plan_two_shot(
        TwoShotRequest(
            order=ORDER_DRIVEN_ONLY,
            driven_engine=_engine(controller, ANIMATE),
            driver_frames=frames,
        )
    )


def test_one_driven_shot_takes_the_operators_request_as_it_is(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    plan = plan_two_shot(
        TwoShotRequest(
            order=ORDER_PROMPT_THEN_DRIVEN,
            driven_engine=_engine(controller, ANIMATE),
            prompt_engine=_engine(controller, TI2V),
            driver_frames=33,
        )
    )
    base = {
        "start": 1.5,
        "unit": "seconds",
        "driver_length_mode": "loop",
        "fps_conversion": "workflow_rate",
    }

    assert driver_window_requests(plan, base) == {1: base}


def test_a_split_driver_is_cut_into_frame_exact_windows(tmp_path: Path) -> None:
    plan = _split_plan(_controller(tmp_path))
    base = {"start": 12, "unit": "frames", "end": 400, "cover": (480, 832)}

    requests = driver_window_requests(plan, base)

    assert [(r["start"], r["end"], r["unit"]) for r in requests.values()] == [
        (12, 93, "frames"),
        (92, 109, "frames"),
    ]
    assert all(
        r["cover"] == (480, 832) and r["fps_conversion"] == "none" for r in requests.values()
    )
    for refused in (
        {"driver_length_mode": "loop"},
        {"fps_conversion": "workflow_rate"},
        {"start": 1.5, "unit": "seconds"},
    ):
        with pytest.raises(TwoShotClipError):
            driver_window_requests(plan, refused)


def test_each_driven_shot_is_prepared_once_for_its_own_length(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    plan = _split_plan(controller)
    calls: list[tuple[str, int, dict[str, Any]]] = []

    def prepare(spec: Any, form: Any, request: Any, root: Any, cancel: Any) -> Any:
        calls.append((spec.workflow_id, form["frame_count"], dict(request)))
        return SimpleNamespace(prepared=True, record={"frames": form["frame_count"]})

    records = prepare_driver_windows(
        plan,
        registry=controller._workflow_registry,
        form_data={"pose_video_path": "C:/walk.mp4"},
        base_request={"unit": "frames"},
        output_root=str(tmp_path),
        prepare=prepare,
    )

    assert [(w, n, r["start"], r["end"]) for w, n, r in calls] == [
        (ANIMATE[0], 81, 0, 81),
        (ANIMATE[0], 17, 80, 97),
    ]
    assert records == {0: {"frames": 81}, 1: {"frames": 17}}

    def fails(*_args: Any) -> Any:
        return SimpleNamespace(prepared=False, record=None, message="The clip ended early.")

    with pytest.raises(TwoShotClipError, match="Shot 1: The clip ended early"):
        prepare_driver_windows(
            plan,
            registry=controller._workflow_registry,
            form_data={},
            base_request={},
            output_root=str(tmp_path),
            prepare=fails,
        )


def _a14b_plan(controller: VideoWorkflowController) -> Any:
    return plan_two_shot(
        TwoShotRequest(
            order=ORDER_PROMPT_THEN_DRIVEN,
            driven_engine=_engine(controller, ANIMATE),
            prompt_engine=_engine(controller, A14B),
            driver_frames=33,
        )
    )


def test_a_16_fps_prompt_shot_declares_the_frame_rate_join(tmp_path: Path) -> None:
    """VUX-9c lifts the 9b refusal: the intent states the clip's rate and the declared conversion."""

    plan = _a14b_plan(_controller(tmp_path))
    check_plan(plan)  # no longer refused
    intent = two_shot_sequence_intent(
        plan, driver_path="C:/d.mp4", prepared={}, prompt="x", seam_blend_frames=6
    )

    assert intent["fps"] == 24
    assert intent["assembly"] == {
        "enabled": True,
        "clip_name": "two_shot",
        "fps_conversion": FPS_CONVERSION_RIFE_X4_NEAREST,
    }
    # The prompt-then-driven seam is not pinned, so the driven shot dissolves from the hand-off frame.
    assert [seg.get("seam_blend_frames") for seg in intent["segments"]] == [None, 6]
    with pytest.raises(TwoShotClipError, match="must be assembled"):
        two_shot_sequence_intent(
            plan, driver_path="C:/d.mp4", prepared={}, prompt="x", assemble=False
        )


def test_a_plan_at_one_rate_states_no_rate_and_blends_only_when_asked(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    plan = plan_two_shot(
        TwoShotRequest(
            order=ORDER_PROMPT_THEN_DRIVEN,
            driven_engine=_engine(controller, ANIMATE),
            prompt_engine=_engine(controller, TI2V),
            driver_frames=33,
        )
    )
    intent = two_shot_sequence_intent(plan, driver_path="C:/d.mp4", prepared={}, prompt="x")

    assert "fps" not in intent and intent["assembly"] == {"enabled": True, "clip_name": "two_shot"}
    assert all("seam_blend_frames" not in seg for seg in intent["segments"])


def test_the_a14b_then_driven_clip_is_one_njr_with_a_16_fps_first_segment(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    plan = _a14b_plan(controller)
    source = tmp_path / "source.png"
    Image.new("RGB", (480, 832), (1, 2, 3)).save(source)
    driver = driver_file(tmp_path / "dance.mp4")

    built = build_two_shot_njr(
        njr_builder=controller._njr_builder,
        registry=controller._workflow_registry,
        plan=plan,
        source_image_path=str(source),
        form_data={"prompt": "she dances", "experimental_opt_in": True},
        driver_path=str(driver),
        prepared={},
        prompt_shot_prompt="she stands",
        seam_blend_frames=4,
    )

    stage = built.njr.workload.config["video_workflow"]
    frozen = SequencePlan.from_dict(stage["sequence_metadata"])
    assert stage["workflow_id"] == A14B[0] and frozen.fps == 24
    assert [s.fps for s in frozen.segments] == [16, None]
    assert [s.seam_blend_frames for s in frozen.segments] == [0, 4]
    assert frozen.assembly.fps_conversion == FPS_CONVERSION_RIFE_X4_NEAREST
    assert frozen.assembled_frames == plan.total_frames

    # Its saved frames play at two rates, so a Continue is told before it starts and offers the last frame instead.
    repo = FakeRepository()
    job_id = repo.add(built.njr, result={"success": True, "metadata": {}})
    with pytest.raises(StoryboardRootError, match="made at different frame rates"):
        check_clip_job(repo, job_id, controller._workflow_registry)


def test_plans_this_package_cannot_run_are_refused(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    retired = plan_two_shot(
        TwoShotRequest(
            order=ORDER_PROMPT_THEN_DRIVEN,
            driven_engine=_engine(controller, ANIMATE),
            prompt_engine=_engine(controller, ("wan_animate2_prompt_i2v_v1", "1.0.0")),
            driver_frames=33,
        )
    )
    with pytest.raises(TwoShotClipError, match="31 of 31"):
        two_shot_sequence_intent(retired, driver_path="C:/d.mp4", prepared={}, prompt="x")


def test_a_split_driver_becomes_one_njr_with_one_frozen_window_per_shot(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    plan = _split_plan(controller)
    original = driver_file(tmp_path / "walk.mp4")
    prepared = {
        0: prepared_record(tmp_path, original, 81),
        1: prepared_record(tmp_path, original, 17, start=80),
    }
    source = tmp_path / "source.png"
    Image.new("RGB", (480, 832), (1, 2, 3)).save(source)

    built = build_two_shot_njr(
        njr_builder=controller._njr_builder,
        registry=controller._workflow_registry,
        plan=plan,
        source_image_path=str(source),
        form_data={
            "prompt": "she walks",
            "experimental_opt_in": True,
            "pose_video_path": str(original),  # taken from the form into each shot's own block
            "motion_library_asset": {"asset_id": "a", "sha256": "b"},
            "operator_controls": {"pose_prompt": "walking"},
        },
        driver_path=str(original),
        prepared=prepared,
    )

    stage = built.njr.workload.config["video_workflow"]
    frozen = SequencePlan.from_dict(stage["sequence_metadata"])
    windows = [(s.driver.window_start, s.driver.window_end) for s in frozen.segments if s.driver]
    assert windows == [(0, 81), (80, 97)]
    assert [s.driver.pose_path for s in frozen.segments if s.driver] == [
        prepared[0]["derived"]["path"],
        prepared[1]["derived"]["path"],
    ]
    assert all(s.driver and s.driver.controls["pose_prompt"] == "walking" for s in frozen.segments)
    assert [s.overlap_frames for s in frozen.segments] == [0, 1]
    assert not any(s.camera_join for s in frozen.segments)  # JOIN-CAM-2 is for Storyboard takes
    assert frozen.experimental_opt_in is True and frozen.assembly.clip_name == "two_shot"


@pytest.mark.parametrize(("given", "smoothed"), [({}, True), ({"enabled": False}, False)])
def test_a_two_shot_join_is_smoothed_unless_the_form_turns_it_off(
    monkeypatch, given, smoothed
) -> None:
    from src.controller import two_shot_clip

    seen: dict[str, object] = {}
    monkeypatch.setattr(two_shot_clip, "build_sequence_njr", lambda **kwargs: seen.update(kwargs))
    monkeypatch.setattr(two_shot_clip, "two_shot_sequence_intent", lambda *_a, **_k: {})
    shot = SimpleNamespace(workflow_id="w", workflow_version="1")
    two_shot_clip.build_two_shot_njr(
        njr_builder=None,
        registry=None,
        plan=SimpleNamespace(shots=[shot]),
        source_image_path="s.png",
        form_data={"interpolation": given} if given else {},
        driver_path="d.mp4",
        prepared={},
    )

    assert seen["form_data"]["interpolation"]["enabled"] is smoothed
