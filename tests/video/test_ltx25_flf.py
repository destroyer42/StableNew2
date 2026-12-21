"""LTX-CONTROL-1: the experimental LTX-2.5 start-and-end-image workflow, from catalog to frozen NJR.

No GPU, Comfy process, model or network: the graph is compiled and the job built against temp files.  It proves the
spec is registered, gated and wired as declared; not that the real ComfyUI accepts the graph or that the clip arrives at
the end image.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.controller.video_workflow_controller import VideoWorkflowController
from src.pipeline.njr_core_v26 import thaw_json
from src.pipeline.policy_warnings import CODE_VIDEO_EXPERIMENTAL, CODE_VIDEO_LICENCE_RESTRICTION
from src.video import make_modes as mm
from src.video import workflow_picker as picker
from src.video.licence_attestation import (
    LTX25_ATTESTATION_TEXT,
    attestation_record,
    declared_attestation,
    with_attestation,
)
from src.video.motion_rerun import intent_snapshot, rerun_form_state
from src.video.video_backend_types import VideoExecutionRequest
from src.video.video_workflow_intent import form_visibility
from src.video.workflow_admission import require_workflow_admission
from src.video.workflow_catalog_ltx25 import (
    LTX25_FRAME_COUNT_POLICY,
    LTX25_ID,
    LTX25_VERSION,
)
from src.video.workflow_catalog_ltx25_flf import (
    LTX25_FLF_GUIDE_STRENGTH,
    LTX25_FLF_ID,
    LTX25_FLF_STOCK_NODES,
    LTX25_FLF_VERSION,
    build_ltx25_flf_spec,
)
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_contracts import WORKFLOW_CAP_END_FRAME_VIDEO
from src.video.workflow_registry import build_default_workflow_registry
from src.video.workflow_tasks import (
    TASK_ANIMATE,
    TASK_BATCH,
    TASK_BETWEEN,
    TASK_FOLLOW_CLIP,
    TASK_SEQUENCE,
    choose_workflow,
    eligible_workflows,
)
from src.video.workflow_warnings import accepted_workflow_warnings


def _image(path: Path, size: tuple[int, int], color: str = "navy") -> str:
    Image.new("RGB", size, color).save(path)
    return str(path)


def _spec():
    return build_default_workflow_registry().get(
        LTX25_FLF_ID, LTX25_FLF_VERSION, allow_experimental=True
    )


def _records() -> list[dict[str, Any]]:
    return VideoWorkflowController(
        app_controller=None, workflow_registry=DefaultWorkflowRegistryPort()
    ).list_workflow_specs()


@pytest.fixture
def builder(tmp_path):
    controller = VideoWorkflowController(
        app_controller=SimpleNamespace(
            job_service=SimpleNamespace(), output_dir=str(tmp_path / "output")
        )
    )
    return controller._njr_builder


def _form(end_image: str, **extra: Any) -> dict[str, Any]:
    return {
        "workflow_id": LTX25_FLF_ID,
        "workflow_version": LTX25_FLF_VERSION,
        "prompt": "turns toward the camera",
        "seed": "7",
        "frame_count": 25,
        "end_anchor_path": end_image,
        "experimental_opt_in": True,
        **extra,
    }


def _build(builder, source: str, form):
    frozen = builder.freeze_inputs(source, form)
    return frozen, builder.build_job(form, frozen)


def _stage(njr):
    return thaw_json(next(s for s in njr.stage_chain if s.stage_type == "video_workflow").extra)


# --- the spec ------------------------------------------------------------------------------------


def test_the_spec_builds_and_is_registered_experimental() -> None:
    spec = build_ltx25_flf_spec()
    assert (spec.workflow_id, spec.workflow_version) == (LTX25_FLF_ID, "1.0.0")
    assert spec.is_experimental and spec.governance_state == "experimental"
    assert spec.pinned_revision == "catalog:ltx25_distilled_flf_v1@1.0.0"
    assert (
        spec.governance_notes.startswith("EXPERIMENTAL")
        and "NOT QUALIFIED" in spec.governance_notes
    )
    assert spec.backend_defaults["make_video_default"] is False
    assert WORKFLOW_CAP_END_FRAME_VIDEO in spec.capability_tags
    assert "end_anchor" in spec.required_input_names
    registry = build_default_workflow_registry()
    assert registry.list_versions(LTX25_FLF_ID) == [
        "1.0.0",
        "1.1.0",  # LIMITS-VIDEO
        "1.2.0",  # VIDEO-LORA-LTX25
    ]
    with pytest.raises(KeyError, match="explicit experimental opt-in"):
        registry.get(LTX25_FLF_ID, LTX25_FLF_VERSION)
    with pytest.raises(KeyError):
        build_ltx25_flf_spec("1.1.0")


def test_the_existing_ltx_ids_and_versions_are_not_touched() -> None:
    registry = build_default_workflow_registry()
    assert registry.list_versions(LTX25_ID) == ["1.0.0", "1.0.1", "1.1.0", "1.2.0", "1.3.0"]
    assert registry.list_versions("ltx25_distilled_i2v_audio_v1") == [
        "1.0.0",
        "1.0.1",
        "1.1.0",
        "1.2.0",
        "1.3.0",
    ]
    i2v = registry.get(LTX25_ID, LTX25_VERSION, allow_experimental=True)
    assert "end_anchor" not in i2v.required_input_names


def test_the_graph_has_two_guides_at_the_first_and_last_frame_at_0_7() -> None:
    graph = build_ltx25_flf_spec().backend_defaults["prompt_template"]
    guides = {k: v for k, v in graph.items() if v["class_type"] == "LTXVAddGuide"}
    assert len(guides) == 2
    by_idx = {g["inputs"]["frame_idx"]: g["inputs"] for g in guides.values()}
    assert sorted(by_idx) == [-1, 0]
    assert all(g["strength"] == 0.7 == LTX25_FLF_GUIDE_STRENGTH for g in by_idx.values())
    # The start image guides frame 0 and the end image the last frame.
    start, end = by_idx[0], by_idx[-1]
    assert graph[start["image"][0]]["inputs"]["image"] == ["5", 0]
    assert graph["5"]["inputs"]["image"] == "{{input.source_image}}"
    assert graph[end["image"][0]]["inputs"]["image"] == ["7", 0]
    assert graph["7"]["inputs"]["image"] == "{{input.end_anchor}}"
    # The guides are chained: the second takes the first one's conditioning and latent.
    assert end["positive"][0] == start_id(guides, 0) and end["latent"] == [start_id(guides, 0), 2]


def start_id(guides: dict[str, Any], idx: int) -> str:
    return next(k for k, v in guides.items() if v["inputs"]["frame_idx"] == idx)


def test_the_graph_is_one_stage_with_the_guides_cropped_before_decode() -> None:
    graph = build_ltx25_flf_spec().backend_defaults["prompt_template"]
    kinds = [node["class_type"] for node in graph.values()]
    assert kinds.count("SamplerCustomAdvanced") == 1
    assert "LatentUpscaleModelLoader" not in kinds and "LTXVLatentUpsampler" not in kinds
    assert "LTXVImgToVideoInplace" not in kinds
    assert not {"LTXVConcatAVLatent", "LTXVAudioVAEDecode", "TextGenerateLTX2Prompt"} & set(kinds)
    crop = next(n for n in graph.values() if n["class_type"] == "LTXVCropGuides")
    decode = next(n for n in graph.values() if n["class_type"] == "VAEDecodeTiled")
    assert graph[decode["inputs"]["samples"][0]]["class_type"] == "LTXVCropGuides"
    assert graph[crop["inputs"]["latent"][0]]["class_type"] == "SamplerCustomAdvanced"
    assert kinds[-1] == "SaveImage"
    nodes = {
        d.locator
        for d in build_ltx25_flf_spec().dependency_specs
        if d.dependency_kind == "stock_node"
    }
    assert nodes == set(LTX25_FLF_STOCK_NODES) == set(kinds)


def test_the_graph_uses_the_apps_int8_files_and_no_new_download() -> None:
    spec = build_ltx25_flf_spec()
    files = {d.locator for d in spec.dependency_specs if d.dependency_kind == "model_file"}
    assert files == {
        "ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors",
        "gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors",
        "ltx-2.5-video-vae-bf16.safetensors",
    }
    ids = {
        key
        for node in spec.backend_defaults["prompt_template"].values()
        for key, value in node["inputs"].items()
        if key in ("unet_name", "clip_name", "vae_name")
    }
    assert ids == {"unet_name", "clip_name", "vae_name"}


def test_frame_and_fps_rules_are_the_ltx_ones() -> None:
    defaults = build_ltx25_flf_spec().backend_defaults
    assert defaults["frame_count_policy"] == LTX25_FRAME_COUNT_POLICY
    assert defaults["frame_count_policy"]["fps"] == 24
    assert defaults["output_policy"] == {"mode": "frames", "fps": 24}
    assert defaults["end_frame_preparation"] == "match_source"
    assert defaults["runtime_policy"]["required_launch_flags"] == ["--disable-pinned-memory"]
    assert defaults["resource_readiness"]["policy"] == "ltx25_distilled_i2v"


def test_both_images_and_the_size_reach_the_compiled_graph(tmp_path) -> None:
    request = VideoExecutionRequest(
        backend_id="comfy",
        stage_name="video_workflow",
        stage_config={
            "seed": 7,
            "frame_count": 49,
            "source_preparation": {"target_dimensions": {"width": 768, "height": 1344}},
        },
        output_dir=tmp_path,
        input_image_path=tmp_path / "start.png",
        end_anchor_path=tmp_path / "end.png",
        prompt="p",
        negative_prompt="n",
        job_id="job",
    )
    prompt = WorkflowCompiler().compile(_spec(), request).backend_payload["prompt"]
    assert prompt["5"]["inputs"]["image"] == str(tmp_path / "start.png")
    assert prompt["7"]["inputs"]["image"] == str(tmp_path / "end.png")
    latent = prompt["12"]["inputs"]
    assert (latent["width"], latent["height"], latent["length"]) == (768, 1344, 49)
    assert prompt["17"]["inputs"]["noise_seed"] == 7


# --- tasks, modes and the picker -----------------------------------------------------------------


def test_it_is_eligible_for_start_and_end_image_and_not_for_prompt_only() -> None:
    records = _records()
    between = [r["workflow_id"] for r in eligible_workflows(TASK_BETWEEN, records)]
    assert sorted(between) == [LTX25_FLF_ID, "wan22_i2v_a14b_flf_v1"]
    for task in (TASK_ANIMATE, TASK_SEQUENCE, TASK_BATCH, TASK_FOLLOW_CLIP):
        assert LTX25_FLF_ID not in [r["workflow_id"] for r in eligible_workflows(task, records)]
    visible = form_visibility(build_ltx25_flf_spec())
    assert visible["end_anchor"] and not visible["mid_anchors"] and not visible["pose_video"]


def test_the_task_never_picks_it_over_the_pinned_or_first_engine() -> None:
    records = _records()
    assert choose_workflow(TASK_BETWEEN, records).workflow_id == "wan22_i2v_a14b_flf_v1"
    # Alone, it is still the only engine for the task, with the opt-in note.
    alone = [r for r in records if r["workflow_id"] == LTX25_FLF_ID]
    assert choose_workflow(TASK_BETWEEN, alone).workflow_id == LTX25_FLF_ID
    pinned = choose_workflow(TASK_BETWEEN, records, LTX25_FLF_ID)
    assert pinned.workflow_id == LTX25_FLF_ID and pinned.needs_opt_in


def test_the_make_modes_table_lists_it_for_between_images_only() -> None:
    records = _records()
    engines = {e.workflow_id: e for e in mm.engines_for("between_images", records)}
    assert sorted(engines) == [LTX25_FLF_ID, "wan22_i2v_a14b_flf_v1"]
    flf = engines[LTX25_FLF_ID]
    assert flf.experimental and not flf.approved and not flf.needs_show_experimental
    for mode in mm.MAKE_MODES:
        if mode.task_id != TASK_BETWEEN:
            assert LTX25_FLF_ID not in [
                e.workflow_id for e in mm.engines_for(mode.task_id, records)
            ]
    record = next(r for r in records if r["workflow_id"] == LTX25_FLF_ID)
    assert mm.phone_supports(record) == ("end_image", "variants")


def test_the_picker_tier_is_default_but_never_recommended() -> None:
    records = _records()
    record = next(r for r in records if r["workflow_id"] == LTX25_FLF_ID)
    tier = picker.picker_tier(record)
    assert tier.tier == picker.TIER_DEFAULT and "licence confirmation" in tier.reason
    assert picker.is_offered(record, show_experimental=False)
    assert picker.recommended_workflow_id(records) != LTX25_FLF_ID
    assert record["experimental"] is True and record["make_video_default"] is False


# --- the licence attestation ---------------------------------------------------------------------


def test_the_licence_attestation_is_declared_and_warned() -> None:
    declared = declared_attestation(LTX25_FLF_ID)
    assert declared is not None and declared.text == LTX25_ATTESTATION_TEXT
    codes = {w.code for w in accepted_workflow_warnings(build_ltx25_flf_spec(), opted_in=True)}
    assert codes == {CODE_VIDEO_EXPERIMENTAL, CODE_VIDEO_LICENCE_RESTRICTION}


def test_queueing_needs_the_attestation_and_a_record_satisfies_it(builder, tmp_path) -> None:
    source = _image(tmp_path / "start.png", (576, 1024))
    end = _image(tmp_path / "end.png", (576, 1024), "maroon")
    _frozen, built = _build(builder, source, _form(end))
    with pytest.raises(ValueError, match="not sexually explicit"):
        require_workflow_admission(built.njr)
    declared = declared_attestation(LTX25_FLF_ID)
    attested = with_attestation(built.njr, attestation_record(declared))
    require_workflow_admission(attested)


# --- the frozen job ------------------------------------------------------------------------------


def test_the_job_freezes_both_images_and_round_trips_through_rerun(builder, tmp_path) -> None:
    source = _image(tmp_path / "start.png", (576, 1024))
    end = _image(tmp_path / "end.png", (1152, 2048), "maroon")
    frozen, built = _build(builder, source, _form(end))
    stage = _stage(built.njr)
    assert stage["workflow_id"] == LTX25_FLF_ID and stage["workflow_version"] == "1.0.0"
    prepared = Path(stage["end_anchor_path"])
    assert prepared != Path(end)
    target = stage["source_preparation"]["target_dimensions"]
    assert Image.open(prepared).size == (target["width"], target["height"]) == (768, 1344)
    assert stage["end_anchor_sha256"] == frozen.end_frame["prepared_sha256"]
    meta = built.njr.extra_metadata["video_workflow"]["end_frame"]
    assert meta["original_path"] == end
    builder.verify_unchanged(frozen)
    snapshot = intent_snapshot(built.njr)
    assert snapshot.end_image_path == end
    state = rerun_form_state(snapshot)
    assert state["end_anchor_path"] == end and state["workflow_id"] == LTX25_FLF_ID


def test_without_an_end_image_the_job_is_refused_with_the_reason(builder, tmp_path) -> None:
    source = _image(tmp_path / "start.png", (576, 1024))
    ok, reason = builder.validate_form_data(_form(""))
    assert not ok and "end anchor image" in reason
    with pytest.raises(ValueError):
        builder.freeze_inputs(source, _form(""))
    ok, reason = builder.validate_form_data(
        _form(_image(tmp_path / "e.png", (64, 64)), experimental_opt_in=False)
    )
    assert not ok and "experimental" in reason
