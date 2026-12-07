"""ANIM-LONG: a whole-driver plan through the sequence executor and the backend hooks, with fakes.

No GPU, ComfyUI or network.  The plan is the one the facade freezes into the NJR; the segment callback writes small
real PNGs (``tests.video.test_pr_vid_seq_330_executor.Segments``); the assembly is recorded, not encoded.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.pipeline.video_sequence_executor import segment_overrides
from src.video.comfy_workflow_backend import (
    ComfyWorkflowVideoBackend,
    _aligned_subject_path,
    _sequence_ref_pad_hash,
)
from src.video.sequence_plan import SequencePlan
from src.video.workflow_catalog_wan_animate2 import (
    WAN_ANIMATE2_CONTINUE_CACHE_VERSION,
    WAN_ANIMATE2_CONTINUE_ID,
    WAN_ANIMATE2_CONTINUE_VERSION,
    WAN_ANIMATE2_DRIVE_ID,
)
from src.video.workflow_registry import build_default_workflow_registry
from tests.controller.test_anim_long_whole_driver_clip import _build
from tests.video.test_pr_vid_seq_330_executor import (
    Segments,
    _executor,
    _fake_assemble,
    _png,
    _sha,
)


def _frozen(tmp_path: Path, frames: int = 481, **kwargs: Any) -> tuple[SequencePlan, Any]:
    plan, built, _prepared = _build(tmp_path, frames, **kwargs)
    stage = built.njr.workload.config["video_workflow"]
    return SequencePlan.from_dict(stage["sequence_metadata"]), stage


def _recording_assemble(seen: list[list[Path]]) -> Any:
    def assemble(frames: Any, plan: Any, **kw: Any) -> Any:
        seen.append([Path(frame) for frame in frames])
        return _fake_assemble(frames, plan, run_dir=kw["run_dir"], job_id=kw["job_id"])

    return assemble


def test_the_executor_runs_every_window_carries_each_last_frame_and_assembles_the_whole_clip(
    tmp_path: Path,
) -> None:
    frozen, _stage = _frozen(tmp_path, blend=4)
    seen: list[list[Path]] = []
    segments = Segments(tmp_path)

    outcome = _executor(tmp_path, frozen, segments, assemble=_recording_assemble(seen)).execute(
        source_image_path=str(tmp_path / "source.png")
    )

    assert [call[0].index for call in segments.calls] == [0, 1, 2, 3]
    assert [call[0].frame_count for call in segments.calls] == [121] * 4
    ledger = outcome.ledger
    for position in (1, 2, 3):
        previous = ledger.segments[position - 1]
        assert segments.input_hashes[position] == previous.final_frame.file.sha256
    # 4 x 121 generated, 3 carried frames dropped: the whole 481-frame driver, blended in place (not added).
    assert len(seen[0]) == 481 == ledger.assembly["total_frames"]
    blended = [path for path in seen[0] if "blended" in str(path)]
    assert len(blended) == 3 * 4
    used = ledger.assembly["segments"]
    assert [entry["frames_used"] for entry in used] == [121, 120, 120, 120]
    assert [entry.get("seam_blend_frames") for entry in used] == [None, 4, 4, 4]


def test_without_a_blend_the_join_is_a_hard_cut(tmp_path: Path) -> None:
    frozen, _stage = _frozen(tmp_path, 241)
    seen: list[list[Path]] = []

    _executor(tmp_path, frozen, Segments(tmp_path), assemble=_recording_assemble(seen)).execute(
        source_image_path=str(tmp_path / "source.png")
    )

    assert len(seen[0]) == 241
    assert not [path for path in seen[0] if "blended" in str(path)]


def test_each_segment_gets_its_own_workflow_window_and_the_jobs_controls(tmp_path: Path) -> None:
    frozen, _stage = _frozen(tmp_path, 241, cache=True)

    first = segment_overrides(frozen, frozen.segments[0], base_controls=["source_image"])
    later = segment_overrides(frozen, frozen.segments[1], base_controls=["source_image"])

    assert first["workflow_id"] == WAN_ANIMATE2_DRIVE_ID and first["workflow_version"] == "1.5.0"
    assert later["workflow_id"] == WAN_ANIMATE2_CONTINUE_ID
    assert later["workflow_version"] == WAN_ANIMATE2_CONTINUE_CACHE_VERSION
    assert first["pose_video_path"] != later["pose_video_path"]
    assert first["operator_controls"] == later["operator_controls"]
    assert later["operator_controls"]["reference_image_strength"] == 1.3
    assert later["operator_controls"]["pose_end_percent"] == 0.85
    assert "pose_video" in later["video_execution"]["controls"]
    assert later["video_execution"]["experimental_opt_in"] is True


def _spec(workflow_id: str, version: str) -> Any:
    return build_default_workflow_registry().get(workflow_id, version, allow_experimental=True)


def _stage_config(tmp_path: Path, *, sha: str | None) -> dict[str, Any]:
    prepared = _png(tmp_path / "prepared_source.png", 9)
    config: dict[str, Any] = {"source_preparation": {"prepared_image_path": str(prepared)}}
    if sha is not None:
        config["sequence_metadata"] = {"source": {"path": str(prepared), "sha256": sha}}
    return config


def test_the_identity_image_is_checked_against_the_sequence_source_hash(tmp_path: Path) -> None:
    continuation = _spec(WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_CONTINUE_VERSION)
    plain = _spec(WAN_ANIMATE2_DRIVE_ID, "1.4.0")
    config = _stage_config(tmp_path, sha="b" * 64)
    path = config["source_preparation"]["prepared_image_path"]

    assert _sequence_ref_pad_hash(continuation, config) == (path, "b" * 64)
    assert _sequence_ref_pad_hash(continuation, _stage_config(tmp_path, sha=None)) is None
    assert _sequence_ref_pad_hash(plain, config) is None


def test_the_frozen_plan_records_the_source_the_identity_image_is_checked_against(
    tmp_path: Path,
) -> None:
    frozen, stage = _frozen(tmp_path, 241)
    prepared = stage["source_preparation"]["prepared_image_path"]
    config = {
        "source_preparation": stage["source_preparation"],
        "sequence_metadata": stage["sequence_metadata"],
    }
    continuation = _spec(WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_CONTINUE_VERSION)

    path, digest = _sequence_ref_pad_hash(continuation, config) or ("", "")
    assert path == prepared
    assert digest == frozen.source["sha256"] == _sha(Path(prepared))


def test_an_aligned_driver_is_compared_with_the_original_picture_on_a_continuation(
    tmp_path: Path,
) -> None:
    request = SimpleNamespace(
        input_image_path="carried_frame.png",
        stage_config={"source_preparation": {"prepared_image_path": "original.png"}},
    )
    continuation = _spec(WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_CONTINUE_VERSION)
    plain = _spec(WAN_ANIMATE2_DRIVE_ID, "1.4.0")

    assert _aligned_subject_path(continuation, request) == "original.png"
    assert _aligned_subject_path(plain, request) == "carried_frame.png"
    bare = SimpleNamespace(input_image_path="carried_frame.png", stage_config={})
    assert _aligned_subject_path(continuation, bare) == "carried_frame.png"


@pytest.mark.parametrize(
    ("held", "wanted", "expected"),
    [
        ((WAN_ANIMATE2_DRIVE_ID, "1.4.0"), (WAN_ANIMATE2_CONTINUE_ID, "1.0.0"), True),
        ((WAN_ANIMATE2_DRIVE_ID, "1.5.0"), (WAN_ANIMATE2_CONTINUE_ID, "1.1.0"), True),
        ((WAN_ANIMATE2_DRIVE_ID, "1.4.0"), (WAN_ANIMATE2_DRIVE_ID, "1.4.0"), True),
        ((WAN_ANIMATE2_DRIVE_ID, "1.4.0"), ("wan22_ti2v_5b_i2v_v1", "1.3.0"), False),
        (None, (WAN_ANIMATE2_CONTINUE_ID, "1.0.0"), False),
        (("not_registered", "9.9.9"), (WAN_ANIMATE2_CONTINUE_ID, "1.0.0"), False),
    ],
)
def test_the_sequence_keeps_its_warm_runtime_between_animate2_segments(
    held: Any, wanted: tuple[str, str], expected: bool
) -> None:
    backend = ComfyWorkflowVideoBackend()
    assert backend._holds_same_models(_spec(*wanted), held) is expected
