"""CONT-SMOOTH: a Continue take smooths only the segments it made; its lead-in goes into the movie as it was.

Executor-path tests with a fake RIFE and a fake encoder; no RIFE, FFmpeg, GPU or network.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.video import video_interpolation
from src.video.sequence_job_build import build_sequence_njr
from src.video.video_interpolation import (
    SMOOTH_SCOPE_NEW_SEGMENTS,
    VideoInterpolationRequest,
    VideoInterpolationResult,
    interpolate_cut_frames,
)
from tests.video.test_pr_vid_story_380_admission import (
    _a14b_form,
    _intent,
    _lead_in_from_root,
    _link,
)
from tests.video.test_pr_vid_story_380_executor import (
    _run,
    _v2_plan_with_lead_in,
    _v2_plan_without_lead_in,
)


def _recording_interpolate(calls: list[dict[str, Any]]):
    def interpolate(
        *, frame_paths, output_path, source_fps, request, cancel_token=None, **extra
    ) -> VideoInterpolationResult:
        held = list(extra.get("held_frame_paths", ()))
        calls.append(
            {
                "frames": [Path(path) for path in frame_paths],
                "held": [Path(path) for path in held],
                "extra_keys": sorted(extra),
                "fps": source_fps,
            }
        )
        Path(output_path).write_bytes(b"smooth movie")
        total = len(held) + len(frame_paths)
        return VideoInterpolationResult(
            "frames", str(output_path), total, 2 * total, source_fps, 2 * source_fps, 2
        )

    return interpolate


def test_a_take_with_a_lead_in_smooths_only_its_new_frames(tmp_path: Path) -> None:
    plan, lead_in = _v2_plan_with_lead_in(tmp_path, k=5, segments=1)
    calls: list[dict[str, Any]] = []

    run, outcome = _run(
        tmp_path,
        plan,
        smoothing={"enabled": True, "multiplier": 2, "scope": SMOOTH_SCOPE_NEW_SEGMENTS},
        interpolate=_recording_interpolate(calls),
    )

    assembled = run.assembled_frames
    assert assembled is not None and len(calls) == 1
    # The earlier frames reach the smoother as held, untouched, in order; RIFE is handed only the new ones.
    assert calls[0]["held"] == lead_in.frame_paths == assembled[:5]
    assert calls[0]["frames"] == assembled[5:]
    assert (
        len(calls[0]["frames"]) == plan.segments[0].frame_count - 1
    )  # the handoff re-render was dropped
    movie = outcome.ledger.assembly
    assert movie is not None and movie["output_path"].endswith("_smooth.mp4")
    assert movie["smoothing_scope"] == {
        "scope": SMOOTH_SCOPE_NEW_SEGMENTS,
        "held_frames": 5,
        "smoothed_frames": len(assembled) - 5,
    }
    # One frame rate for the whole movie: the job's multiplier applies to the new frames and the held ones alike.
    assert movie["fps"] == 2 * plan.fps and movie["total_frames"] == 2 * len(assembled)
    assert movie["native"]["fps"] == plan.fps and movie["native"]["total_frames"] == len(assembled)


def test_a_job_queued_before_the_scope_existed_still_smooths_the_whole_cut(
    tmp_path: Path,
) -> None:
    plan, _lead_in = _v2_plan_with_lead_in(tmp_path, k=5, segments=1)
    calls: list[dict[str, Any]] = []

    run, outcome = _run(
        tmp_path,
        plan,
        smoothing={"enabled": True, "multiplier": 2},
        interpolate=_recording_interpolate(calls),
    )

    assert run.assembled_frames is not None
    assert calls[0]["frames"] == run.assembled_frames and calls[0]["held"] == []
    assert calls[0]["extra_keys"] == []  # the call is exactly what it was
    assert outcome.ledger.assembly is not None
    assert "smoothing_scope" not in outcome.ledger.assembly


def test_a_take_without_a_lead_in_has_nothing_to_hold(tmp_path: Path) -> None:
    plan = _v2_plan_without_lead_in(tmp_path, segments=1)
    calls: list[dict[str, Any]] = []

    run, outcome = _run(
        tmp_path,
        plan,
        smoothing={"enabled": True, "multiplier": 2, "scope": SMOOTH_SCOPE_NEW_SEGMENTS},
        interpolate=_recording_interpolate(calls),
    )

    assert run.assembled_frames is not None
    assert calls[0]["frames"] == run.assembled_frames and calls[0]["held"] == []
    assert outcome.ledger.assembly is not None
    assert "smoothing_scope" not in outcome.ledger.assembly


def test_the_cut_manifest_keeps_every_native_frame(tmp_path: Path) -> None:
    """Smoothing never changes what a later Continue is built from: the parent cut's native frames."""

    plan, lead_in = _v2_plan_with_lead_in(tmp_path, k=5, segments=1)
    run, outcome = _run(
        tmp_path,
        plan,
        smoothing={"enabled": True, "multiplier": 2, "scope": SMOOTH_SCOPE_NEW_SEGMENTS},
        interpolate=_recording_interpolate([]),
    )

    assert run.assembled_frames is not None
    assert run.assembled_frames[:5] == lead_in.frame_paths
    assert outcome.ledger.assembly["native"]["total_frames"] == len(run.assembled_frames)


def _fake_rife(monkeypatch, seen: dict[str, Any]) -> None:
    def process(self, *, frames, config, work_dir):
        seen.setdefault("rife_inputs", []).append([frame.getpixel((0, 0))[0] for frame in frames])
        seen.setdefault("rife_counts", []).append(len(frames))
        # RIFE: every input, then its in-between (the last input is held for the tail).
        smoothed = [item for frame in frames for item in (frame, frame.copy())]
        return smoothed, {"interpolation": {"model": "fake"}}

    def export(*, image_paths, output_path, fps, **_kwargs):
        seen["encoded"] = [Image.open(path).getpixel((0, 0)) for path in image_paths]
        seen["fps"] = fps
        Path(output_path).write_bytes(b"mp4")
        return Path(output_path)

    monkeypatch.setattr(video_interpolation.SVDPostprocessRunner, "process_frames", process)
    monkeypatch.setattr(
        video_interpolation, "validate_svd_postprocess_config", lambda _c: (True, None)
    )
    monkeypatch.setattr(video_interpolation, "export_image_sequence_video", export)


def _frames(folder: Path, colours: list[int]) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for position, colour in enumerate(colours):
        path = folder / f"f_{position:03d}.png"
        Image.new("RGB", (4, 4), (colour, 0, 0)).save(path)
        paths.append(path)
    return paths


def test_the_held_frames_are_repeated_not_changed_and_the_seam_gets_its_in_between(
    tmp_path: Path, monkeypatch
) -> None:
    seen: dict[str, Any] = {}
    _fake_rife(monkeypatch, seen)
    held = _frames(tmp_path / "held", [10, 11, 12])  # earlier frames; 12 is the last (the handoff)
    new = _frames(tmp_path / "new", [20, 21])

    result = interpolate_cut_frames(
        frame_paths=new,
        held_frame_paths=held,
        output_path=tmp_path / "cut_smooth.mp4",
        source_fps=16,
        request=VideoInterpolationRequest(multiplier=2),
    )

    # RIFE reads the last held frame and the new ones, nothing earlier.
    assert seen["rife_inputs"] == [[12, 20, 21]]
    # Earlier frames 10 and 11 are held twice each; then RIFE's output: 12, its in-between with 20, 20, 21, in-between.
    assert [pixel[0] for pixel in seen["encoded"]] == [10, 10, 11, 11, 12, 12, 20, 20, 21, 21]
    assert seen["fps"] == 32
    assert (result.input_frame_count, result.output_frame_count, result.output_fps) == (5, 10, 32)


def test_without_held_frames_the_cut_is_smoothed_as_before(tmp_path: Path, monkeypatch) -> None:
    seen: dict[str, Any] = {}
    _fake_rife(monkeypatch, seen)

    result = interpolate_cut_frames(
        frame_paths=_frames(tmp_path / "all", [1, 2, 3]),
        output_path=tmp_path / "cut_smooth.mp4",
        source_fps=16,
        request=VideoInterpolationRequest(multiplier=2),
    )

    assert seen["rife_counts"] == [3]
    assert [pixel[0] for pixel in seen["encoded"]] == [1, 1, 2, 2, 3, 3]
    assert (result.input_frame_count, result.output_frame_count) == (3, 6)


@pytest.mark.parametrize("enabled", [True, False])
def test_a_take_freezes_its_smoothing_scope_and_a_plain_sequence_does_not(
    tmp_path: Path,
    monkeypatch,
    enabled,
) -> None:
    from src.video import video_workflow_njr_builder
    from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
    from src.video.workflow_registry import build_default_workflow_registry

    registry = build_default_workflow_registry()
    a14b_builder = VideoWorkflowNjrBuilder(
        workflow_registry=registry, output_dir_provider=lambda: str(tmp_path / "out")
    )
    rife = tmp_path / "rife-ncnn-vulkan.exe"
    rife.write_bytes(b"x")
    monkeypatch.setattr(video_workflow_njr_builder, "find_rife_executable", lambda _p=None: rife)
    form = {**_a14b_form(), "interpolation": {"enabled": True}}
    lead_in, handoff = _lead_in_from_root(tmp_path, k=78)

    built = build_sequence_njr(
        njr_builder=a14b_builder,
        registry=registry,
        source_image_path=str(handoff),
        form_data=form,
        sequence_intent=_intent(rows=1),
        storyboard=_link(lead_in if enabled else None, take_ids=("t1",)),
        exact_source=True,
    )

    block = dict(built.njr.stage_chain[0].extra)["cut_interpolation"]
    assert block["enabled"] is True
    if enabled:
        assert block["scope"] == SMOOTH_SCOPE_NEW_SEGMENTS
    else:
        assert "scope" not in block
