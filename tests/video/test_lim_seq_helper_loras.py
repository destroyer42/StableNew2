"""LIM-SEQ: the pinned helper LoRA block is frozen into every segment of a sequence, a Storyboard take and a two-shot clip.

Offline and CPU only.  Admission tests build the one NJR through the controller; executor-path tests run that NJR through
the real ``PipelineRunner.run_njr`` with a fake Comfy backend that compiles each segment's request with the real
``WorkflowCompiler``, so the assertions are on the graph the runner would send.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.controller.two_shot_clip import build_two_shot_njr
from src.pipeline.njr_core_v26 import thaw_json
from src.pipeline.video_sequence_executor import apply_stage_overrides, segment_overrides
from src.video import VideoExecutionResult
from src.video.sequence_job_build import build_sequence_njr
from src.video.sequence_plan import (
    ROOT_PARENT,
    SequencePlan,
    SequencePlanError,
    StoryboardPlanLink,
)
from src.video.sequence_shots import ShotDraft, build_sequence_intent
from src.video.storyboard import StoryboardDraft
from src.video.storyboard_readiness import record_images
from src.video.two_shot_plan import (
    ORDER_DRIVEN_THEN_PROMPT,
    SHOT_PROMPT,
    PlannedShot,
    TwoShotRequest,
    plan_two_shot,
    shot_engine,
)
from src.video.video_workflow_intent import EXPERIMENTAL_OPT_IN_FIELD
from src.video.wan_helper_loras import (
    HELPER_LORAS_KEY,
    check_sequence_helpers,
    resolve_helper_loras,
)
from src.video.workflow_catalog_wan_a14b import WAN_A14B_HIGH_LORA, WAN_A14B_ID, WAN_A14B_VERSION
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_registry import build_default_workflow_registry
from tests.helpers.make_video_313 import make_app, make_image
from tests.pipeline.test_pr_vid_seq_330_runner import FakeComfy, _png, _runner

REGISTRY = build_default_workflow_registry()
TI2V = ("wan22_ti2v_5b_i2v_v1", "1.3.0")
ANIMATE = ("wan_animate2_drive_i2v_v1", "1.3.0")
DR = "dr34ml4y-i2v-v2"
GENERAL = "general-nsfw-v008a"
SLOTS = [{"helper": DR, "high": 0.5, "low": 0.4}]
HIGH_FILE = "DR34ML4Y_I2V_14B_HIGH_V2.safetensors"
LOW_FILE = "DR34ML4Y_I2V_14B_LOW_V2.safetensors"
FRAMES = 17


class CompilingComfy(FakeComfy):
    """The fake backend, plus what the real one does before dispatch: compile the segment's request to the payload."""

    def __init__(self) -> None:
        super().__init__()
        self.payloads: list[dict[str, Any]] = []
        self.stage_helpers: list[Any] = []

    def execute(self, pipeline: Any, request: Any) -> VideoExecutionResult:
        spec = REGISTRY.get(request.workflow_id, request.workflow_version, allow_experimental=True)
        compiled = WorkflowCompiler().compile(spec, request)
        self.payloads.append(compiled.backend_payload["prompt"])
        self.stage_helpers.append(request.stage_config.get(HELPER_LORAS_KEY))
        return super().execute(pipeline, request)


def _loras(graph: dict[str, Any]) -> list[tuple[str, float]]:
    return sorted(
        (node["inputs"]["lora_name"], node["inputs"]["strength_model"])
        for node in graph.values()
        if node.get("class_type") == "LoraLoaderModelOnly"
    )


def _form(**changes: Any) -> dict[str, Any]:
    return {
        "workflow_id": WAN_A14B_ID,
        "workflow_version": WAN_A14B_VERSION,
        "prompt": "the person waves",
        "frame_count": FRAMES,
        EXPERIMENTAL_OPT_IN_FIELD: True,
        **changes,
    }


def _intent(count: int = 3, **segment: Any) -> dict[str, Any]:
    return {
        "segments": [{"frame_count": FRAMES, "seed": 300 + i, **segment} for i in range(count)],
        "assembly": {"enabled": False},
    }


def _controller(tmp_path: Path) -> Any:
    _app, controller, _service = make_app(tmp_path)
    return controller


def _build(tmp_path: Path, form: dict[str, Any], intent: dict[str, Any]) -> Any:
    controller = _controller(tmp_path)
    source = _png(tmp_path / "source.png", 9, (480, 832))
    return controller.build_sequence_job(
        source_image_path=str(source), form_data=form, sequence_intent=intent
    )


def _plan(njr: Any) -> dict[str, Any]:
    stage = next(item for item in njr.stage_chain if item.stage_type == "video_workflow")
    return dict(thaw_json(stage.extra)["sequence_metadata"])


def _stage(njr: Any) -> dict[str, Any]:
    return thaw_json(next(s for s in njr.stage_chain if s.stage_type == "video_workflow").extra)


# --- 1. a three-segment A14B sequence ------------------------------------------------------------------------------


def test_every_segment_of_a_sequence_freezes_the_same_helper_block(tmp_path: Path) -> None:
    built = _build(tmp_path, _form(**{HELPER_LORAS_KEY: SLOTS}), _intent(3))
    expected = resolve_helper_loras(REGISTRY.get(WAN_A14B_ID, WAN_A14B_VERSION), SLOTS)
    plan = _plan(built.njr)

    blocks = [segment["helper_loras"] for segment in plan["segments"]]
    assert len(blocks) == 3 and all(block == expected for block in blocks)
    (slot,) = blocks[0]
    assert (slot["helper"], slot["high"], slot["low"]) == (DR, 0.5, 0.4)
    assert [slot["files"][half]["name"] for half in ("high", "low")] == [HIGH_FILE, LOW_FILE]
    assert all(len(slot["files"][half]["sha256"]) == 64 for half in ("high", "low"))
    # The job's own record (what the manifest and History read) is the same block, and the plan still loads.
    assert _stage(built.njr)[HELPER_LORAS_KEY] == expected
    assert thaw_json(built.njr.extra_metadata)["video_workflow"][HELPER_LORAS_KEY] == expected
    assert SequencePlan.from_dict(plan).validate() == []


def test_each_segments_overrides_carry_the_block_and_the_frozen_njr_is_untouched(
    tmp_path: Path,
) -> None:
    built = _build(tmp_path, _form(**{HELPER_LORAS_KEY: SLOTS}), _intent(3))
    plan = SequencePlan.from_dict(_plan(built.njr))
    before = json.dumps(built.njr.to_queue_snapshot(), sort_keys=True, default=str)
    stage_config = _stage(built.njr)

    for segment in plan.segments:
        merged = apply_stage_overrides(
            stage_config, segment_overrides(plan, segment), stage="video_workflow"
        )
        assert merged[HELPER_LORAS_KEY] == [dict(slot) for slot in segment.helper_loras or ()]
    assert json.dumps(built.njr.to_queue_snapshot(), sort_keys=True, default=str) == before


# --- 5. the executor path: the payload the runner would send --------------------------------------------------------


def test_the_runner_sends_the_helper_nodes_for_every_segment(tmp_path: Path) -> None:
    built = _build(tmp_path, _form(**{HELPER_LORAS_KEY: SLOTS}), _intent(3))
    backend = CompilingComfy()

    result = _runner(tmp_path, backend).run_njr(built.njr, cancel_token=None)

    assert result.success is True, result.error
    assert len(backend.payloads) == 3
    for graph in backend.payloads:
        assert (HIGH_FILE, 0.5) in _loras(graph) and (LOW_FILE, 0.4) in _loras(graph)
        assert len([n for n in graph.values() if n.get("class_type") == "LoraLoaderModelOnly"]) == 4
        assert (WAN_A14B_HIGH_LORA, 1.0) in _loras(graph)  # the fixed speed LoRA stays
    assert backend.stage_helpers[0] == backend.stage_helpers[1] == backend.stage_helpers[2]
    assert backend.stage_helpers[0][0]["files"]["high"]["name"] == HIGH_FILE


def test_the_same_sequence_without_helpers_sends_the_unchanged_graphs(tmp_path: Path) -> None:
    plain = _build(tmp_path / "plain", _form(), _intent(3))
    plan = _plan(plain.njr)
    assert all("helper_loras" not in segment for segment in plan["segments"])
    assert HELPER_LORAS_KEY not in _stage(plain.njr)
    backend = CompilingComfy()

    result = _runner(tmp_path / "plain", backend).run_njr(plain.njr, cancel_token=None)

    assert result.success is True, result.error
    assert all(len(_loras(graph)) == 2 for graph in backend.payloads)  # the two speed LoRAs only
    # A job with helpers differs only by the added loader nodes and the rewired inputs.
    helped = _build(tmp_path / "helped", _form(**{HELPER_LORAS_KEY: SLOTS}), _intent(3))
    other = CompilingComfy()
    _runner(tmp_path / "helped", other).run_njr(helped.njr, cancel_token=None)
    for before, after in zip(backend.payloads, other.payloads, strict=True):
        assert set(before) < set(after)
        # Files and output names are per run; every other node is the graph the job had without helpers.
        untouched = {
            node
            for node, body in before.items()
            if node not in ("5", "6") and not {"image", "filename_prefix"} & set(body["inputs"])
        }
        assert untouched and {n: before[n] for n in untouched} == {n: after[n] for n in untouched}


def test_a_plan_stored_before_this_field_still_inherits_the_jobs_record(tmp_path: Path) -> None:
    """CONT-1 takes stored with only the job's record: each segment keeps inheriting it (replay unchanged)."""

    built = _build(tmp_path, _form(**{HELPER_LORAS_KEY: SLOTS}), _intent(2))
    stored = SequencePlan.from_dict(_plan(built.njr))
    old = SequencePlan.from_dict(
        replace(
            stored,
            segments=tuple(replace(item, helper_loras=None) for item in stored.segments),
        ).to_dict()
    )
    assert all(segment.helper_loras is None for segment in old.segments)
    merged = apply_stage_overrides(
        _stage(built.njr), segment_overrides(old, old.segments[1]), stage="video_workflow"
    )
    assert merged[HELPER_LORAS_KEY] == _stage(built.njr)[HELPER_LORAS_KEY]


# --- 4. replay of stored jobs ---------------------------------------------------------------------------------------


def test_a_plan_without_helpers_serialises_and_digests_as_before(tmp_path: Path) -> None:
    built = _build(tmp_path, _form(), _intent(2))
    plan = _plan(built.njr)
    assert all("helper_loras" not in segment for segment in plan["segments"])
    loaded = SequencePlan.from_dict(plan)
    assert loaded.to_dict()["plan_digest"] == plan["plan_digest"]
    # Helpers are part of what a plan proves: the digest of the helped plan differs and checks out itself.
    helped = _plan(_build(tmp_path / "h", _form(**{HELPER_LORAS_KEY: SLOTS}), _intent(2)).njr)
    assert SequencePlan.from_dict(helped).to_dict()["plan_digest"] == helped["plan_digest"]
    assert helped["plan_digest"] != plan["plan_digest"]


def test_a_plan_whose_segments_disagree_on_helpers_is_not_loadable(tmp_path: Path) -> None:
    plan = _plan(_build(tmp_path, _form(**{HELPER_LORAS_KEY: SLOTS}), _intent(3)).njr)
    plan["segments"][1].pop("helper_loras")
    with pytest.raises(SequencePlanError):
        SequencePlan.from_dict(plan)
    plan = _plan(_build(tmp_path / "b", _form(**{HELPER_LORAS_KEY: SLOTS}), _intent(3)).njr)
    plan["segments"][2]["helper_loras"][0]["high"] = 0.9
    with pytest.raises(SequencePlanError):
        SequencePlan.from_dict(plan)


# --- 3. an engine without helpers is refused, named ----------------------------------------------------------------


def test_a_sequence_with_an_engine_that_takes_no_helpers_is_refused_naming_it(
    tmp_path: Path,
) -> None:
    intent = _intent(3)
    intent["segments"][1].update(workflow_id=TI2V[0], workflow_version=TI2V[1])
    with pytest.raises(SequencePlanError) as refused:
        _build(tmp_path, _form(**{HELPER_LORAS_KEY: SLOTS}), intent)
    text = str(refused.value)
    assert "segment 1" in text and "segment 0" not in text.split("these run on")[1]
    assert "segment 2" not in text.split("these run on")[1]
    assert "Nothing was queued" in text


def test_every_helpless_segment_is_named_and_a_first_one_too(tmp_path: Path) -> None:
    intent = _intent(3)
    for position in (0, 2):
        intent["segments"][position].update(workflow_id=TI2V[0], workflow_version=TI2V[1])
    with pytest.raises(SequencePlanError) as refused:
        _build(tmp_path, _form(**{HELPER_LORAS_KEY: SLOTS}), intent)
    named = str(refused.value).split("these run on")[1]
    assert "segment 0" in named and "segment 2" in named and "segment 1" not in named


def test_a_bad_helper_choice_is_refused_with_the_single_clip_reason(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="At most 2"):
        _build(
            tmp_path,
            _form(
                **{
                    HELPER_LORAS_KEY: [
                        SLOTS[0],
                        {"helper": GENERAL},
                        {"helper": "k3nk-4llinone-v1"},
                    ]
                }
            ),
            _intent(2),
        )


def test_the_builder_refuses_a_plan_that_does_not_carry_the_block() -> None:
    frozen = resolve_helper_loras(REGISTRY.get(WAN_A14B_ID, WAN_A14B_VERSION), SLOTS)
    with pytest.raises(ValueError, match="frozen into every segment"):
        check_sequence_helpers({"sequence_id": "s", "segments": []}, frozen)
    with pytest.raises(ValueError, match="frozen into every segment"):
        check_sequence_helpers({"segments": [{"helper_loras": frozen}, {}]}, frozen)
    check_sequence_helpers({"segments": [{"helper_loras": frozen}] * 2}, frozen)


# --- 2. storyboards and two-shot clips -----------------------------------------------------------------------------


def test_a_storyboard_draft_with_a_helper_freezes_it_into_each_shot(tmp_path: Path) -> None:
    app, controller, service = make_app(tmp_path)
    draft = record_images(
        replace(
            StoryboardDraft.new("Walk"),
            source_path=make_image(tmp_path / "source.png", (480, 832)),
            workflow_id=WAN_A14B_ID,
            workflow_version=WAN_A14B_VERSION,
            settings=(("prompt", "waves"),),
            shots=(
                ShotDraft(prompt="waves", frame_count=FRAMES, seed="11"),
                ShotDraft(prompt="turns", frame_count=FRAMES, seed="22"),
                ShotDraft(prompt="walks", frame_count=FRAMES, seed="33"),
            ),
        )
    )
    form = {
        "workflow_id": WAN_A14B_ID,
        "workflow_version": WAN_A14B_VERSION,
        "prompt": "waves",
        EXPERIMENTAL_OPT_IN_FIELD: True,
        HELPER_LORAS_KEY: SLOTS,
    }
    built = controller.build_sequence_job(
        source_image_path=draft.source_path,
        form_data=form,
        sequence_intent=build_sequence_intent(draft.shots, clip_name=draft.clip_name),
        storyboard=draft,
    )
    blocks = [segment["helper_loras"] for segment in _plan(built.njr)["segments"]]
    assert (
        len(blocks) == 3
        and blocks[0] == blocks[1] == blocks[2] == _stage(built.njr)[HELPER_LORAS_KEY]
    )
    assert service.calls == [] and app is not None


def test_a_storyboard_take_with_a_helper_and_one_without_an_engine(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    source = _png(tmp_path / "root.png", 3, (832, 480))
    link = StoryboardPlanLink(
        storyboard_id="sb", parent_id=ROOT_PARENT, take_ids=("t1", "t2"), handoff_index=None
    )
    intent = {"segments": [{"frame_count": FRAMES, "seed": 1}, {"frame_count": FRAMES, "seed": 2}]}

    def make(**form: Any) -> Any:
        return build_sequence_njr(
            njr_builder=controller._njr_builder,
            registry=controller._workflow_registry,
            source_image_path=str(source),
            form_data=_form(**form),
            sequence_intent=intent,
            storyboard=link,
        )

    built = make(**{HELPER_LORAS_KEY: SLOTS})
    plan = _plan(built.njr)
    assert plan["policy_version"].endswith("v2")
    assert [s["helper_loras"] for s in plan["segments"]] == [
        _stage(built.njr)[HELPER_LORAS_KEY]
    ] * 2
    helpless = {"workflow_id": TI2V[0], "workflow_version": TI2V[1]}
    with pytest.raises(SequencePlanError, match="segment 0 .*segment 1 "):
        build_sequence_njr(
            njr_builder=controller._njr_builder,
            registry=controller._workflow_registry,
            source_image_path=str(source),
            form_data=_form(**helpless, **{HELPER_LORAS_KEY: SLOTS}),
            sequence_intent=intent,
            storyboard=link,
        )


def _two_a14b_shots() -> Any:
    shots = tuple(
        PlannedShot(
            index=index,
            kind=SHOT_PROMPT,
            workflow_id=WAN_A14B_ID,
            workflow_version=WAN_A14B_VERSION,
            native_fps=16,
            frame_count=FRAMES,
            overlap_frames=0 if index == 0 else 1,
            output_start=0,
            output_frames=FRAMES,
        )
        for index in range(2)
    )
    return SimpleNamespace(shots=shots, seams=(), requires_frame_rate_join=False)


def test_a_two_shot_request_on_a14b_freezes_the_helper_into_both_shots(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    built = build_two_shot_njr(
        njr_builder=controller._njr_builder,
        registry=controller._workflow_registry,
        plan=_two_a14b_shots(),
        source_image_path=str(_png(tmp_path / "source.png", 9, (480, 832))),
        form_data=_form(**{HELPER_LORAS_KEY: SLOTS}),
        driver_path="unused.mp4",
        prepared={},
        seeds={0: 5, 1: 6},
        assemble=False,
    )
    blocks = [segment["helper_loras"] for segment in _plan(built.njr)["segments"]]
    assert len(blocks) == 2 and blocks[0] == blocks[1] == _stage(built.njr)[HELPER_LORAS_KEY]
    backend = CompilingComfy()
    result = _runner(tmp_path, backend).run_njr(built.njr, cancel_token=None)
    assert result.success is True, result.error
    assert all((HIGH_FILE, 0.5) in _loras(graph) for graph in backend.payloads)
    assert len(backend.payloads) == 2


def test_the_offered_two_shot_pairing_has_no_helper_engine_and_names_both_shots(
    tmp_path: Path,
) -> None:
    controller = _controller(tmp_path)
    registry = controller._workflow_registry
    plan = plan_two_shot(
        TwoShotRequest(
            order=ORDER_DRIVEN_THEN_PROMPT,
            driven_engine=shot_engine(registry.get(*ANIMATE), (480, 832)),
            prompt_engine=shot_engine(registry.get(*TI2V), (480, 832)),
            driver_frames=17,
        )
    )
    driver = tmp_path / "dance.mp4"
    driver.write_bytes(b"a driving video")
    with pytest.raises(SequencePlanError) as refused:
        build_two_shot_njr(
            njr_builder=controller._njr_builder,
            registry=registry,
            plan=plan,
            source_image_path=str(_png(tmp_path / "source.png", 9, (480, 832))),
            form_data={
                "prompt": "she dances",
                EXPERIMENTAL_OPT_IN_FIELD: True,
                "operator_controls": {"pose_prompt": "dancing", "pose_strength": 0.9},
                HELPER_LORAS_KEY: SLOTS,
            },
            driver_path=str(driver),
            prepared={},
        )
    named = str(refused.value).split("these run on")[1]
    assert "segment 0" in named and "segment 1" in named
