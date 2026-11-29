"""VUX-9c through the real runner: an A14B (16 fps) prompt shot then an Animate-2 (24 fps) driven shot is ONE NJR and
ONE ``run_njr`` call, and the movie is assembled at 24 fps with the A14B shot raised to it.

The NJR is built by the facade from a real VUX-9a plan over the real catalog specs.  The fake Comfy backend writes small
real PNGs (A14B saves frames, Animate-2 only a clip, decoded by a fake decoder).  RIFE is switched off by patching the
finder, so the join takes the nearest frames and records its judder warning; no GPU or network is touched.  The movie
encode is the real FFmpeg one (skipped when FFmpeg is absent).
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest

from src.controller.two_shot_clip import build_two_shot_njr
from src.pipeline.video import resolve_ffmpeg_executable
from src.video.sequence_ledger import read_ledger
from src.video.sequence_plan import SequencePlan
from src.video.two_shot_plan import (
    ORDER_DRIVEN_THEN_PROMPT,
    ORDER_PROMPT_THEN_DRIVEN,
    TwoShotRequest,
    plan_two_shot,
    shot_engine,
)
from src.video.workflow_registry import build_default_workflow_registry
from tests.pipeline.test_pr_vid_seq_330_runner import _png, _runner
from tests.pipeline.test_vux9b_two_shot_runner import (
    ANIMATE,
    CONTROLS,
    TwoEngineComfy,
    _controller,
    _decoder,
)

A14B = ("wan22_i2v_a14b_4step_v1", "1.0.0")
needs_ffmpeg = pytest.mark.skipif(
    resolve_ffmpeg_executable() is None, reason="FFmpeg is not installed"
)


def _sha(path: Path | str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _no_rife(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("src.video.sequence_assembly.find_rife_executable", lambda _path: None)


def _build(tmp_path: Path, order: str, *, assemble: bool = True) -> tuple[Any, Any]:
    controller = _controller(tmp_path)
    registry = controller._workflow_registry
    plan = plan_two_shot(
        TwoShotRequest(
            order=order,
            driven_engine=shot_engine(registry.get(*ANIMATE), (480, 832)),
            prompt_engine=shot_engine(registry.get(*A14B), (480, 832)),
            driver_frames=17,
        )
    )
    driver = tmp_path / "dance.mp4"
    driver.write_bytes(b"a driving video")
    built = build_two_shot_njr(
        njr_builder=controller._njr_builder,
        registry=registry,
        plan=plan,
        source_image_path=str(_png(tmp_path / "source.png", 9)),
        form_data={
            "prompt": "she dances",
            # This test measures the frame-rate join itself, so the joined clip is not smoothed afterwards.
            "interpolation": {"enabled": False},
            "experimental_opt_in": True,
            "operator_controls": dict(CONTROLS),
        },
        driver_path=str(driver),
        prepared={},
        prompt_shot_prompt="she stands at the window",
        seeds={0: 11, 1: 22},
        clip_name="two_shot",
        assemble=assemble,
        seam_blend_frames=3 if order == ORDER_PROMPT_THEN_DRIVEN else 0,
    )
    return built, plan


@needs_ffmpeg
def test_a14b_then_animate2_assembles_one_24_fps_movie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _decoder(monkeypatch)
    _no_rife(monkeypatch)
    built, plan = _build(tmp_path, ORDER_PROMPT_THEN_DRIVEN)
    backend = TwoEngineComfy()

    result = _runner(tmp_path, backend).run_njr(built.njr, cancel_token=None)

    assert result.success is True, result.error
    assert [d["workflow"] for d in backend.drivers] == [A14B[0], ANIMATE[0]]
    assert [r["frame_count"] for r in backend.requests] == [s.frame_count for s in plan.shots]
    ledger = read_ledger(Path(result.metadata["sequence_artifact"]["ledger_path"]))
    # The driven shot starts from the A14B shot's own last native frame.
    assert backend.requests[1]["input_sha"] == ledger.segments[0].final_frame.file.sha256
    assembly = ledger.assembly
    assert assembly["fps"] == 24 and assembly["total_frames"] == plan.total_frames
    join = assembly["segments"][0]["fps_conversion"]
    assert join["method"] == "nearest" and "judders" in join["warning"]
    assert (join["native_fps"], join["output_fps"]) == (16, 24)
    assert join["converted_frames"] == plan.join[0].converted_frames
    assert assembly["segments"][1]["seam_blend_frames"] == 3
    assert [s.processing["fps"] for s in ledger.segments] == [16, 24]
    movie = Path(str(assembly["output_path"]))
    assert movie.is_file() and movie.stat().st_size > 0
    assert backend.releases == [[A14B, ANIMATE]]


def test_driven_then_a14b_hands_the_decoded_frame_to_the_16_fps_shot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _decoder(monkeypatch)
    _no_rife(monkeypatch)
    built, plan = _build(tmp_path, ORDER_DRIVEN_THEN_PROMPT, assemble=True)
    frozen = SequencePlan.from_dict(
        built.njr.workload.config["video_workflow"]["sequence_metadata"]
    )
    assert frozen.fps == 24 and [s.fps for s in frozen.segments] == [None, 16]
    seen: list[list[Path]] = []

    def assemble(frames: Any, plan_: Any, **kw: Any) -> Any:
        from tests.video.test_pr_vid_seq_330_executor import _fake_assemble

        seen.append([Path(frame) for frame in frames])
        return _fake_assemble(frames, plan_, run_dir=kw["run_dir"], job_id=kw["job_id"])

    monkeypatch.setattr("src.pipeline.video_sequence_executor.assemble_sequence_frames", assemble)
    result = _runner(tmp_path, TwoEngineComfy()).run_njr(built.njr, cancel_token=None)

    assert result.success is True, result.error
    ledger = read_ledger(Path(result.metadata["sequence_artifact"]["ledger_path"]))
    assert [s.final_frame.basis for s in ledger.segments] == ["decoded", "native"]
    frames = seen[0]
    assert len(frames) == plan.total_frames == frozen.assembled_frames
    # The cut ends on the A14B shot's last native frame, byte for byte.
    assert _sha(frames[-1]) == ledger.segments[1].final_frame.file.sha256


def test_each_segment_of_a_joined_plan_compiles_against_its_own_graph(tmp_path: Path) -> None:
    """The real compiler binds the A14B and Animate-2 segments from their overridden copies of the stage config."""

    from src.pipeline.video_sequence_executor import apply_stage_overrides, segment_overrides
    from src.video.video_backend_types import VideoExecutionRequest
    from src.video.workflow_compiler import WorkflowCompiler

    built, _plan = _build(tmp_path, ORDER_PROMPT_THEN_DRIVEN)
    config = built.njr.workload.config["video_workflow"]
    plan = SequencePlan.from_dict(config["sequence_metadata"])
    registry = build_default_workflow_registry()
    for segment in plan.segments:
        stage = apply_stage_overrides(
            config,
            segment_overrides(plan, segment, base_controls=config["video_execution"]["controls"]),
            stage="video_workflow",
        )
        spec = registry.get(segment.workflow_id, segment.workflow_version, allow_experimental=True)
        compiled = WorkflowCompiler().compile(
            spec,
            VideoExecutionRequest(
                backend_id="comfy",
                stage_name="video_workflow",
                stage_config=stage,
                output_dir=tmp_path / f"seg{segment.index}",
                input_image_path=tmp_path / "source.png",
                prompt=segment.prompt,
                negative_prompt=segment.negative_prompt,
                job_id=f"job_seg{segment.index:02d}",
                workflow_id=segment.workflow_id,
                workflow_version=segment.workflow_version,
                requested_controls=tuple(stage["video_execution"]["controls"]),
                experimental_opt_in=stage["video_execution"]["experimental_opt_in"],
            ),
        )
        assert compiled.backend_payload["prompt"]
