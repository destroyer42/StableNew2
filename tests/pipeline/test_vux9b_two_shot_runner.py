"""VUX-9b through the real runner: a two-shot clip is ONE NJR and ONE ``run_njr`` call.

The NJR is built by the Tk-free facade (``src/controller/two_shot_clip.py``) from a real VUX-9a plan over the real
catalog specs (Animate-2 1.3.0 and TI2V-5B 1.3.0).  A fake Comfy backend writes small real PNGs: TI2V-5B saves its
frames (a native carry), Animate-2 only a clip, so its frames are decoded (a fake decoder) and its carried frame has
the decoded basis.  No GPU, runtime, FFmpeg or network is touched.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.controller.two_shot_clip import build_two_shot_njr
from src.controller.video_workflow_controller import VideoWorkflowController
from src.video import ComfyWorkflowVideoBackend, VideoExecutionResult
from src.video.sequence_ledger import read_ledger
from src.video.sequence_plan import SequencePlanError
from src.video.sequence_resume import SequenceResumeError, build_resume_njr
from src.video.two_shot_plan import (
    ORDER_DRIVEN_THEN_PROMPT,
    ORDER_PROMPT_THEN_DRIVEN,
    TwoShotRequest,
    plan_two_shot,
    shot_engine,
)
from src.video.workflow_registry import build_default_workflow_registry
from tests.pipeline.test_pr_vid_seq_330_runner import FakeComfy, _png, _runner, _sha

ANIMATE = ("wan_animate2_drive_i2v_v1", "1.3.0")
TI2V = ("wan22_ti2v_5b_i2v_v1", "1.3.0")
CONTROLS = {"pose_prompt": "dancing", "pose_strength": 0.9}


class TwoEngineComfy(FakeComfy):
    """TI2V-5B saves frames; Animate-2 ends in an encoded clip.  Records each segment's driver fields."""

    def __init__(self) -> None:
        super().__init__()
        self.drivers: list[dict[str, Any]] = []
        self.validated: list[tuple[str, tuple[str, ...]]] = []

    def validate_workflow(self, request: Any) -> None:
        """The real backend's check: every requested control is one the segment's workflow accepts."""

        self.validated.append((request.workflow_id, tuple(request.requested_controls)))
        ComfyWorkflowVideoBackend.validate_workflow(
            SimpleNamespace(_workflow_registry=build_default_workflow_registry()), request
        )

    def execute(self, pipeline: Any, request: Any) -> VideoExecutionResult:
        config = dict(request.stage_config)
        self.frames_out = request.workflow_id != ANIMATE[0]
        self.drivers.append(
            {
                "workflow": request.workflow_id,
                "pose_video_path": config.get("pose_video_path"),
                "pose_video_sha256": config.get("pose_video_sha256"),
                "operator_controls": config.get("operator_controls"),
                "motion_source_preparation": config.get("motion_source_preparation"),
                "controls": list((config.get("video_execution") or {}).get("controls") or ()),
            }
        )
        return super().execute(pipeline, request)


def _decoder(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    import src.video.sequence_frames as frames_module

    calls: list[Path] = []

    def decode(clip: Path, out_dir: Path, _cancel: Any = None) -> list[Path]:
        calls.append(clip)
        return [_png(out_dir / f"d_{n:06d}.png", 40 + n) for n in range(1, 18)]

    monkeypatch.setattr(frames_module, "decode_clip_to_frames", decode)
    monkeypatch.setattr("src.pipeline.video_sequence_executor.decode_clip_to_frames", decode)
    return calls


def _controller(tmp_path: Path) -> VideoWorkflowController:
    app = SimpleNamespace(job_service=None, output_dir=str(tmp_path / "output"))
    return VideoWorkflowController(app_controller=app)


def _plan(controller: VideoWorkflowController, order: str) -> Any:
    registry = controller._workflow_registry
    return plan_two_shot(
        TwoShotRequest(
            order=order,
            driven_engine=shot_engine(registry.get(*ANIMATE), (480, 832)),
            prompt_engine=shot_engine(registry.get(*TI2V), (480, 832)),
            driver_frames=17,
        )
    )


def _build(tmp_path: Path, order: str) -> tuple[Any, Path, Any]:
    controller = _controller(tmp_path)
    plan = _plan(controller, order)
    driver = tmp_path / "dance.mp4"
    driver.write_bytes(b"a driving video")
    built = build_two_shot_njr(
        njr_builder=controller._njr_builder,
        registry=controller._workflow_registry,
        plan=plan,
        source_image_path=str(_png(tmp_path / "source.png", 9)),
        form_data={
            "prompt": "she dances",
            "experimental_opt_in": True,
            "operator_controls": dict(CONTROLS),
        },
        driver_path=str(driver),
        prepared={},
        prompt_shot_prompt="she stands at the window",
        seeds={0: 11, 1: 22},
        clip_name="two_shot",
        assemble=False,  # the movie encode is FFmpeg's; these tests are about the segments
    )
    return built, driver, plan


def test_prompt_then_driven_runs_both_engines_in_one_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    decoded = _decoder(monkeypatch)
    built, driver, plan = _build(tmp_path, ORDER_PROMPT_THEN_DRIVEN)
    backend = TwoEngineComfy()

    result = _runner(tmp_path, backend).run_njr(built.njr, cancel_token=None)

    assert result.success is True, result.error
    assert [d["workflow"] for d in backend.drivers] == [TI2V[0], ANIMATE[0]]
    prompt_shot, driven_shot = backend.drivers
    assert prompt_shot["pose_video_path"] is None and prompt_shot["operator_controls"] is None
    assert "pose_video" not in prompt_shot["controls"]
    assert (driven_shot["pose_video_path"], driven_shot["pose_video_sha256"]) == (
        str(driver.resolve()),
        _sha(driver),
    )
    assert driven_shot["operator_controls"]["pose_prompt"] == "dancing"
    assert driven_shot["operator_controls"]["pose_strength"] == 0.9
    assert "pose_video" in driven_shot["controls"]
    assert [r["prompt"] for r in backend.requests] == ["she stands at the window", "she dances"]
    assert [r["frame_count"] for r in backend.requests] == [s.frame_count for s in plan.shots]

    ledger = read_ledger(Path(result.metadata["sequence_artifact"]["ledger_path"]))
    assert [s.final_frame.basis for s in ledger.segments] == ["native", "decoded"]
    assert backend.requests[1]["input_sha"] == ledger.segments[0].final_frame.file.sha256
    assert len(decoded) == 1
    assert backend.releases == [[TI2V, ANIMATE]]  # one release at the end, naming both engines


def test_driven_then_prompt_carries_the_decoded_frame_into_the_prompt_shot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _decoder(monkeypatch)
    built, driver, _plan_ = _build(tmp_path, ORDER_DRIVEN_THEN_PROMPT)
    stage = built.njr.workload.config["video_workflow"]
    # The job's own stage config is segment 0's, so it carries the driver, as a single driven clip does.
    assert stage["pose_video_path"] == str(driver.resolve()) and stage["workflow_id"] == ANIMATE[0]
    backend = TwoEngineComfy()

    result = _runner(tmp_path, backend).run_njr(built.njr, cancel_token=None)

    assert result.success is True, result.error
    driven_shot, prompt_shot = backend.drivers
    assert driven_shot["pose_video_path"] == str(driver.resolve())
    assert (
        prompt_shot["pose_video_path"] is None and prompt_shot["motion_source_preparation"] is None
    )
    assert prompt_shot["operator_controls"] is None and "pose_video" not in prompt_shot["controls"]
    ledger = read_ledger(Path(result.metadata["sequence_artifact"]["ledger_path"]))
    assert [s.final_frame.basis for s in ledger.segments] == ["decoded", "native"]
    assert ledger.segments[1].input_anchor.basis == "decoded"
    assert backend.requests[1]["input_sha"] == ledger.segments[0].final_frame.file.sha256
    assert backend.releases == [[ANIMATE, TI2V]]
    # The real control check passed for both: the prompt shot no longer requests segment 0's driving video.
    assert [w for w, _controls in backend.validated] == [ANIMATE[0], TI2V[0]]
    assert "pose_video" not in backend.validated[1][1]


def test_a_changed_driver_is_refused_before_anything_is_dispatched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _decoder(monkeypatch)
    built, driver, _plan_ = _build(tmp_path, ORDER_PROMPT_THEN_DRIVEN)
    driver.write_bytes(b"another driving video")
    backend = TwoEngineComfy()

    result = _runner(tmp_path, backend).run_njr(built.njr, cancel_token=None)

    assert result.success is False and "driving video changed" in str(result.error)
    assert (
        backend.requests == [] and backend.releases
    )  # nothing dispatched; the release still ran once


def test_a_resume_re_verifies_the_drivers_of_the_segments_it_still_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _decoder(monkeypatch)
    built, driver, _plan_ = _build(tmp_path, ORDER_PROMPT_THEN_DRIVEN)
    backend = TwoEngineComfy()
    backend.fail_on = 1  # the driven shot fails; the prompt shot is committed
    failed = _runner(tmp_path, backend).run_njr(built.njr, cancel_token=None)
    assert failed.success is False
    ledger_path = next(tmp_path.rglob("sequence_state.json"))

    resumed = build_resume_njr(built.njr, stage_name="video_workflow", ledger_path=ledger_path)
    assert resumed.job_id != built.njr.job_id
    driver.write_bytes(b"changed after the failure")
    with pytest.raises(SequenceResumeError, match="segment 1 driving video changed"):
        build_resume_njr(built.njr, stage_name="video_workflow", ledger_path=ledger_path)


def test_a_two_shot_plan_digest_differs_from_the_same_plan_without_drivers(tmp_path: Path) -> None:
    built, _driver, _plan_ = _build(tmp_path, ORDER_PROMPT_THEN_DRIVEN)
    plan = built.njr.workload.config["video_workflow"]["sequence_metadata"]

    assert "driver" not in plan["segments"][0] and plan["segments"][1]["driver"]["window_end"] == 17
    with pytest.raises(SequencePlanError):
        from src.video.sequence_plan import SequencePlan

        SequencePlan.from_dict({**dict(plan), "segments": [dict(plan["segments"][0])]})


def test_ledger_hashes_match_the_files_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _decoder(monkeypatch)
    built, _driver, _plan_ = _build(tmp_path, ORDER_DRIVEN_THEN_PROMPT)
    result = _runner(tmp_path, TwoEngineComfy()).run_njr(built.njr, cancel_token=None)
    ledger = read_ledger(Path(result.metadata["sequence_artifact"]["ledger_path"]))

    for segment in ledger.segments:
        frame = Path(segment.final_frame.file.path)
        assert hashlib.sha256(frame.read_bytes()).hexdigest() == segment.final_frame.file.sha256


def test_the_jobs_licence_attestation_reaches_the_sequence_ledger_and_run_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.pipeline.policy_warnings import with_provenance_metadata
    from src.video.licence_attestation import ATTESTATION_KEY

    _decoder(monkeypatch)
    built, _driver, _plan_ = _build(tmp_path, ORDER_DRIVEN_THEN_PROMPT)
    record = {
        "attested": True,
        "text_version": "ltx25-non-explicit-1",
        "attested_at": "2026-11-28T12:00:00+00:00",
    }
    njr = with_provenance_metadata(built.njr, {**built.njr.extra_metadata, ATTESTATION_KEY: record})

    result = _runner(tmp_path, TwoEngineComfy()).run_njr(njr, cancel_token=None)

    artifact = result.metadata["sequence_artifact"]
    assert artifact[ATTESTATION_KEY] == record
    assert read_ledger(Path(artifact["ledger_path"])).licence_attestation == record


@pytest.mark.parametrize("order", [ORDER_PROMPT_THEN_DRIVEN, ORDER_DRIVEN_THEN_PROMPT])
def test_each_segments_overridden_stage_config_compiles_against_its_own_graph(
    tmp_path: Path, order: str
) -> None:
    """The real compiler binds every segment's inputs from its overridden copy of the frozen stage config."""

    from src.pipeline.video_sequence_executor import apply_stage_overrides, segment_overrides
    from src.video.sequence_plan import SequencePlan
    from src.video.video_backend_types import VideoExecutionRequest
    from src.video.workflow_compiler import WorkflowCompiler

    built, driver, _plan_ = _build(tmp_path, order)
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
        bound = json.dumps(compiled.backend_payload["prompt"])
        assert (str(driver.resolve()).replace("\\", "\\\\") in bound) is (
            segment.driver is not None
        )
