"""VUX-9b: the Tk-free two-shot facade -- window requests, one preparation per driven shot, the NJR, refusals."""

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
from src.video.sequence_plan import SequencePlan
from src.video.two_shot_plan import (
    ORDER_DRIVEN_ONLY,
    ORDER_PROMPT_THEN_DRIVEN,
    TwoShotRequest,
    plan_two_shot,
    shot_engine,
)
from tests.video.test_vux9b_driven_segments import driver_file, prepared_record

ANIMATE = ("wan_animate2_drive_i2v_v1", "1.3.0")
TI2V = ("wan22_ti2v_5b_i2v_v1", "1.3.0")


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


def test_plans_this_package_cannot_run_are_refused(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    a14b = plan_two_shot(
        TwoShotRequest(
            order=ORDER_PROMPT_THEN_DRIVEN,
            driven_engine=_engine(controller, ANIMATE),
            prompt_engine=_engine(controller, ("wan22_i2v_a14b_4step_v1", "1.0.0")),
            driver_frames=33,
        )
    )
    with pytest.raises(TwoShotClipError, match="VUX-9c"):
        check_plan(a14b)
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
    assert frozen.experimental_opt_in is True and frozen.assembly.clip_name == "two_shot"
