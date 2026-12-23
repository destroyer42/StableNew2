"""ANIMATE2-FRAMES-OUT: the finishing passes that need frames can follow an Animate-2 clip."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.video.comfy_finishing_stage import ComfyFinishingSteps
from src.video.frames_out import frames_output_fps
from src.video.workflow_admission import require_workflow_admission
from src.video.workflow_catalog_animate2_frames import FRAMES_VARIANTS, form_with_frames_version
from src.video.workflow_catalog_wan_animate2 import (
    WAN_ANIMATE2_DRIVE_ID,
    cache_variant,
    continuation_workflow,
    is_cache_version,
)
from src.video.workflow_launch_attention import launch_attention
from src.video.workflow_registry import build_default_workflow_registry, latest_spec_per_workflow
from tests.video.test_pr_vid_190_wan_animate2 import _driving_clip
from tests.video.test_vid_finish_njr import _queue, _stage, _warnings

REGISTRY = build_default_workflow_registry()
BUILDER = "src.video.video_workflow_njr_builder"
STAGE = "src.video.comfy_finishing_stage"
PASSES: dict[str, dict[str, Any]] = {
    "seedvr2": {"finishing": {"upscale": True}},
    "relayvsr": {"finishing": {"upscale": True, "upscale_method": "relayvsr"}},
    "deflicker": {"finishing": {"deflicker": True}},
    "film": {"interpolation": {"enabled": True, "method": "film"}},
}


@pytest.fixture(autouse=True)
def installed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(f"{BUILDER}.configured_pass_issues", lambda _pass: ())
    monkeypatch.setattr(f"{BUILDER}.configured_upscale_issues", lambda: ())
    monkeypatch.setattr(f"{STAGE}.pass_install_issues", lambda _pass, _config: ())
    monkeypatch.setattr(f"{STAGE}.upscale_install_issues", lambda _config: ())
    monkeypatch.setattr(f"{STAGE}.build_default_comfy_process_config", lambda: None)


def _job(tmp_path: Path, version: str = "1.6.0", **overrides: Any) -> Any:
    return _queue(
        tmp_path,
        workflow_id=WAN_ANIMATE2_DRIVE_ID,
        workflow_version=version,
        frame_count=41,
        pose_video_path=str(_driving_clip(tmp_path)),
        **overrides,
    )


@pytest.mark.parametrize(("base", "copy"), FRAMES_VARIANTS.items())
def test_the_copy_differs_only_in_what_it_saves(base, copy) -> None:
    video, frames = (REGISTRY.get_offerable(*key) for key in (base, copy))
    before = dict(video.backend_defaults["prompt_template"])
    after = dict(frames.backend_defaults["prompt_template"])
    assert before.pop("16")["class_type"] == "CreateVideo"
    assert before.pop("17")["class_type"] == "SaveVideo"
    saved = after.pop("17")
    assert saved["class_type"] == "SaveImage" and saved["inputs"]["images"] == ["15", 0]
    assert after == before
    assert frames_output_fps(video) is None
    assert frames_output_fps(frames) == video.backend_defaults["frame_count_policy"]["fps"] == 24
    assert frames.input_bindings == video.input_bindings
    assert frames.backend_defaults["runtime_policy"] == video.backend_defaults["runtime_policy"]
    assert launch_attention(frames) == launch_attention(video) == "ck"
    nodes = {d.locator for d in frames.dependency_specs if d.dependency_kind == "stock_node"}
    graph = {node["class_type"] for node in frames.backend_defaults["prompt_template"].values()}
    assert graph == nodes
    assert frames.is_experimental


def test_the_picker_and_the_pose_cache_pairs_are_kept() -> None:
    specs = [
        REGISTRY.get_offerable(WAN_ANIMATE2_DRIVE_ID, version)
        for version in REGISTRY.list_versions(WAN_ANIMATE2_DRIVE_ID)
    ]
    assert [spec.workflow_version for spec in latest_spec_per_workflow(specs)] == ["1.6.0"]
    assert cache_variant(WAN_ANIMATE2_DRIVE_ID, "1.8.0") == (WAN_ANIMATE2_DRIVE_ID, "1.9.0")
    assert is_cache_version(WAN_ANIMATE2_DRIVE_ID, "1.9.0")
    assert not is_cache_version(WAN_ANIMATE2_DRIVE_ID, "1.8.0")
    assert continuation_workflow(WAN_ANIMATE2_DRIVE_ID, "1.8.0") is None


@pytest.mark.parametrize("name", PASSES)
def test_a_job_with_a_pass_runs_the_version_that_saves_frames(tmp_path: Path, name: str) -> None:
    # No opt-in in the form: the version the picker offers is approved, and asking for the pass is the opt-in.
    njr = _job(tmp_path, **PASSES[name])
    stage = _stage(njr)
    assert stage["workflow_version"] == "1.8.0"
    assert stage["video_execution"]["experimental_opt_in"] is True
    assert "video_experimental_workflow" in _warnings(njr)
    require_workflow_admission(
        SimpleNamespace(
            config={"video_workflow": stage},
            stage_chain_labels=["video_workflow"],
            stage_chain=(),
            input_image_paths=njr.input_image_paths,
        )
    )
    spec = REGISTRY.get_offerable(WAN_ANIMATE2_DRIVE_ID, stage["workflow_version"])
    steps = SimpleNamespace(_resolve_process_manager=lambda: None)
    assert ComfyFinishingSteps._require_finishing(steps, spec, stage) is True


def test_the_pose_cache_job_keeps_its_cache(tmp_path: Path) -> None:
    njr = _job(tmp_path, "1.7.0", experimental_opt_in=True, **PASSES["film"])
    assert _stage(njr)["workflow_version"] == "1.9.0"


@pytest.mark.parametrize(
    "overrides", [{}, {"interpolation": {"enabled": True}}, {"finishing": {"loop": "crossfade"}}]
)
def test_a_job_without_such_a_pass_keeps_its_version(overrides: dict[str, Any]) -> None:
    form = {"workflow_id": WAN_ANIMATE2_DRIVE_ID, "workflow_version": "1.6.0", **overrides}
    assert form_with_frames_version(form) is form


def test_a_version_without_a_copy_is_still_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="saves its frames"):
        _job(tmp_path, "1.4.0", experimental_opt_in=True, **PASSES["deflicker"])
