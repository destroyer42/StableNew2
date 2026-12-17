"""FUN-POSE: Fun Control 5B driven by a pose map drawn inside the job graph (offline, CPU only).

The Canny workflow stays pinned (its graph digest is asserted here); the pose workflow is a separate experimental trial
with its own pinned weights, its own driving-frame predicate and its own opt-in at the canonical admission boundary."""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.video.comfy_workflow_backend import ComfyWorkflowVideoBackend
from src.video.driving_frame_consumption import driving_frame_consumption
from src.video.motion_alignment_support import alignment_support
from src.video.motion_conversion.conditioning_preview import (
    PREVIEW_UNAVAILABLE_POSE,
    build_preview,
)
from src.video.motion_source_plan import motion_source_contract
from src.video.motion_source_preparation import fun_control_resize
from src.video.video_backend_types import VideoExecutionRequest
from src.video.workflow_admission import require_workflow_admission
from src.video.workflow_asset_integrity import configured_asset_issues, verify_assets
from src.video.workflow_catalog_fun_control import FUN_ASSETS
from src.video.workflow_catalog_fun_control_pose import (
    FUN_POSE_ID,
    FUN_POSE_VERSION,
    RTDETR_MODEL,
    SDPOSE_ASSETS,
    SDPOSE_LICENCE_NOTE,
    SDPOSE_MODEL,
    SDPOSE_REPOSITORY,
    SDPOSE_REVISION,
)
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_conditioning import (
    MECH_POSE_MAP_THEN_RESIZE,
    REP_POSE_MAP,
    REP_PRECOMPUTED_EDGES,
    REP_RGB_FOOTAGE,
    conditioning_contract,
    trace_driver_path,
)
from src.video.workflow_preflight import PreflightProbes, evaluate_workflow_preflight
from src.video.workflow_registry import WorkflowLookupError, build_default_workflow_registry
from tests.video.test_pr_vid_motion_210_admission import _inputs, _record, _stack

CANNY_ID = "wan22_fun_control_5b_canny_i2v_v1"
# The Canny graph, pinned: the recorded qualified digest of 1.0.0 and 1.1.0 (FUN-POSE must not move it).
CANNY_GRAPH_SHA256 = "42a6f0b6cd3cf61bcbdf80f600253989426341c924d7d91464ff979278c385fd"
SDPOSE_SHA256 = "63d01f9a7494560693b24767f4469d59c9d3266b31ff0a253e74d1e611442721"
RTDETR_SHA256 = "581f9af9bbabb664d1891cbccd823308b176ecd409146f954dfa39af3bec2476"
_PLACEHOLDER = "{{input.pose_video}}"


def _spec(workflow_id: str = FUN_POSE_ID, version: str = FUN_POSE_VERSION):
    return build_default_workflow_registry().get(workflow_id, version, allow_experimental=True)


def _graph_sha256(graph) -> str:
    return hashlib.sha256(
        json.dumps(graph, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


# ------------------------------------------------------------------------------------------------ catalog and graph


def test_pose_is_a_separate_experimental_trial_never_a_default():
    registry = build_default_workflow_registry()
    spec = _spec()
    assert spec.is_experimental and spec.workflow_id != CANNY_ID
    with pytest.raises(WorkflowLookupError, match="experimental"):
        registry.get(FUN_POSE_ID, FUN_POSE_VERSION)
    projection = spec.backend_defaults["operator_projection"]
    assert projection["trial_unqualified"] is True
    assert "admission_block_reason" not in projection
    assert (
        spec.backend_defaults["resource_readiness"]["qualification_status"] == "trial_unqualified"
    )
    assert "NOT QUALIFIED" in spec.governance_notes and "NOT VERIFIED" in spec.governance_notes
    # Offered only with "Show experimental", never recommended or preselected.
    from src.video import workflow_picker as picker

    record = {"workflow_id": FUN_POSE_ID, "experimental": True, "governance_state": "experimental"}
    assert picker.picker_tier(record).tier == picker.TIER_EXPERIMENTAL_ONLY


@pytest.mark.parametrize("version", ["1.0.0", "1.1.0"])
def test_the_canny_workflow_is_byte_for_byte_unchanged(version):
    spec = _spec(CANNY_ID, version)
    graph = spec.backend_defaults["prompt_template"]
    assert _graph_sha256(graph) == CANNY_GRAPH_SHA256
    assert spec.backend_defaults["provenance"]["qualified_graph_sha256"] == CANNY_GRAPH_SHA256
    assert graph["14"]["class_type"] == "Canny"
    assert graph["8"]["inputs"]["control_video"] == ["14", 0]
    assert "additional_sources" not in spec.backend_defaults["asset_integrity"]
    assert "additional_sources" not in spec.backend_defaults["provenance"]
    assert {d.locator for d in spec.dependency_specs} >= {"Canny"}


def test_pose_graph_differs_from_the_canny_trial_only_in_the_control_video_path():
    canny = _spec(CANNY_ID, "1.1.0").backend_defaults
    pose = _spec().backend_defaults
    canny_graph, pose_graph = canny["prompt_template"], pose["prompt_template"]
    changed = {k for k in canny_graph if canny_graph[k] != pose_graph.get(k)}
    assert changed == {"8", "14"}
    assert set(pose_graph) - set(canny_graph) == {"15", "16", "17", "18", "19"}
    assert {k: v for k, v in pose_graph["8"]["inputs"].items() if k != "control_video"} == {
        k: v for k, v in canny_graph["8"]["inputs"].items() if k != "control_video"
    }
    for key in (
        "frame_count_policy",
        "runtime_policy",
        "motion_source_policy",
        "source_preparation",
    ):
        assert pose[key] == canny[key]
    assert pose["resource_readiness"]["min_available_to_comfy_vram_mib"] == 10000
    assert pose["resource_readiness"]["min_available_ram_gb"] == 16.0
    # Same sampler, text encoders, VAE and Fun Control model nodes.
    for node_id in ("1", "2", "3", "4", "5", "6", "7", "9", "10", "11", "12", "13"):
        assert pose_graph[node_id] == canny_graph[node_id]


def test_pose_nodes_sit_between_the_driver_and_control_video_and_canny_is_absent():
    graph = _spec().backend_defaults["prompt_template"]
    classes = {node["class_type"] for node in graph.values()}
    assert "Canny" not in classes
    node = graph["8"]
    assert node["class_type"] == "Wan22FunControlToVideo"
    chain = []
    link = node["inputs"]["control_video"]
    port = {
        "SDPoseDrawKeypoints": "keypoints",
        "SDPoseKeypointExtractor": "image",
        "ResizeImageMaskNode": "input",
        "GetVideoComponents": "video",
        "LoadVideo": "file",
    }
    while isinstance(link, list):
        current = graph[link[0]]
        chain.append(current["class_type"])
        if current["class_type"] == "SDPoseKeypointExtractor":
            # The person boxes read the very same resized frames the extractor does.
            detector = graph[current["inputs"]["bboxes"][0]]
            assert detector["class_type"] == "RTDETR_detect"
            assert detector["inputs"]["image"] == current["inputs"]["image"]
        link = current["inputs"][port[current["class_type"]]]
    assert chain == [
        "SDPoseDrawKeypoints",
        "SDPoseKeypointExtractor",
        "ResizeImageMaskNode",
        "GetVideoComponents",
        "LoadVideo",
    ]
    assert link == _PLACEHOLDER
    # The driver traces forward through the same nodes, in flow order, to the one consumer.
    path, consumers = trace_driver_path(graph)
    assert [c for _i, c in path] == [
        "LoadVideo",
        "GetVideoComponents",
        "ResizeImageMaskNode",
        "RTDETR_detect",
        "SDPoseKeypointExtractor",
        "SDPoseDrawKeypoints",
    ]
    assert [c for _i, c in consumers] == ["Wan22FunControlToVideo"]


def test_pose_map_draws_body_hands_and_face_with_every_required_input_set():
    graph = _spec().backend_defaults["prompt_template"]
    draw = graph["17"]["inputs"]
    assert (draw["draw_body"], draw["draw_hands"], draw["draw_face"]) == (True, True, True)
    # The node's schema has no optional drawing input: an omitted one is a validation error at the runtime.
    assert set(draw) == {
        "keypoints",
        "draw_body",
        "draw_hands",
        "draw_face",
        "draw_feet",
        "stick_width",
        "face_point_size",
        "score_threshold",
        "draw_head",
    }
    assert graph["15"]["inputs"]["class_name"] == "person"
    assert graph["18"]["inputs"] == {"ckpt_name": SDPOSE_MODEL}
    assert graph["19"]["inputs"] == {"unet_name": RTDETR_MODEL, "weight_dtype": "default"}


def test_only_stock_nodes_and_the_launch_flags_are_unchanged():
    spec = _spec()
    canny = _spec(CANNY_ID, "1.1.0")
    stock = {d.locator for d in spec.dependency_specs if d.dependency_kind == "stock_node"}
    assert stock == {n["class_type"] for n in spec.backend_defaults["prompt_template"].values()}
    assert {"RTDETR_detect", "SDPoseKeypointExtractor", "SDPoseDrawKeypoints"} <= stock
    assert spec.backend_defaults["runtime_policy"] == canny.backend_defaults["runtime_policy"]
    models = {
        d.locator: d.version_hint
        for d in spec.dependency_specs
        if d.dependency_kind == "model_file"
    }
    assert models[SDPOSE_MODEL] == "CheckpointLoaderSimple.ckpt_name"
    assert models[RTDETR_MODEL] == "UNETLoader.unet_name"


def test_pinned_runtime_source_has_every_pose_node_when_it_is_installed():
    source = Path.home() / "AppData/Local/StableNew/ManagedComfy/v0.38.0-py313/source/comfy_extras"
    if not source.is_dir():
        pytest.skip("the managed ComfyUI v0.38.0 source is not installed on this host")
    text = "\n".join(p.read_text(encoding="utf8") for p in source.glob("*.py"))
    for node in (
        "RTDETR_detect",
        "SDPoseKeypointExtractor",
        "SDPoseDrawKeypoints",
        "ResizeImageMaskNode",
    ):
        assert f'node_id="{node}"' in text


# ------------------------------------------------------------------------------------------------ asset pins


def test_the_two_new_weights_are_pinned_by_size_sha256_and_a_second_repository():
    assert SDPOSE_ASSETS == {
        SDPOSE_MODEL: {"folder": "checkpoints", "size": 1916645792, "sha256": SDPOSE_SHA256},
        RTDETR_MODEL: {"folder": "diffusion_models", "size": 123968978, "sha256": RTDETR_SHA256},
    }
    defaults = _spec().backend_defaults
    [extra] = defaults["asset_integrity"]["additional_sources"]
    assert (extra["repository"], extra["revision"]) == (SDPOSE_REPOSITORY, SDPOSE_REVISION)
    assert len(SDPOSE_REVISION) == 40
    assert defaults["asset_integrity"]["files"] == FUN_ASSETS  # the Fun Control set is unchanged
    [pinned] = defaults["provenance"]["additional_sources"]
    assert pinned["files"] == {SDPOSE_MODEL: SDPOSE_SHA256, RTDETR_MODEL: RTDETR_SHA256}
    assert "NOT VERIFIED" in defaults["provenance"]["pose_weights_license"]
    assert "SD2" in SDPOSE_LICENCE_NOTE


def _tree(tmp_path: Path, *, with_fun: bool = False) -> dict[str, list[Path]]:
    roots = {
        kind: [tmp_path / kind]
        for kind in ("diffusion_models", "text_encoders", "vae", "checkpoints")
    }
    for root in (r for rs in roots.values() for r in rs):
        root.mkdir()
    return roots


def test_missing_weights_name_the_file_and_the_folder_it_goes_in(tmp_path):
    issues = verify_assets(_spec(), _tree(tmp_path))
    text = "; ".join(issues)
    assert (
        f"Model missing: {SDPOSE_MODEL} (Comfy models/checkpoints; no automatic download)" in text
    )
    assert (
        f"Model missing: {RTDETR_MODEL} (Comfy models/diffusion_models; no automatic download)"
        in text
    )


def test_a_wrong_sized_or_wrong_digest_pose_weight_is_refused_not_loaded(tmp_path):
    roots = _tree(tmp_path)
    (roots["checkpoints"][0] / SDPOSE_MODEL).write_bytes(b"truncated")
    issues = verify_assets(_spec(), roots)
    assert any("size mismatch" in i and SDPOSE_MODEL in i for i in issues)


def test_additional_source_identity_is_checked_against_the_provenance():
    spec = _spec()
    defaults = copy.deepcopy(spec.backend_defaults)
    defaults["provenance"]["additional_sources"][0]["revision"] = "b" * 40
    issues = verify_assets(replace(spec, backend_defaults=defaults), {})
    assert any("upstream revision" in issue for issue in issues)
    defaults = copy.deepcopy(spec.backend_defaults)
    defaults["provenance"]["additional_sources"][0]["files"][SDPOSE_MODEL] = "0" * 64
    issues = verify_assets(replace(spec, backend_defaults=defaults), {})
    assert any(f"manifest identity mismatch: {SDPOSE_MODEL}" in i for i in issues)


def test_configured_check_searches_the_checkpoints_folder_for_pose_but_not_for_canny(tmp_path):
    checkpoints = tmp_path / "models" / "checkpoints"
    checkpoints.mkdir(parents=True)
    (checkpoints / SDPOSE_MODEL).write_bytes(b"not the real weights")
    config = SimpleNamespace(command=["python", "main.py"], working_dir=str(tmp_path))
    pose_issues = configured_asset_issues(_spec(), config)
    assert any("size mismatch" in i and SDPOSE_MODEL in i for i in pose_issues)
    assert any(f"Model missing: {RTDETR_MODEL}" in i for i in pose_issues)
    canny_issues = configured_asset_issues(_spec(CANNY_ID, "1.1.0"), config)
    assert all(SDPOSE_MODEL not in i and RTDETR_MODEL not in i for i in canny_issues)


def test_preflight_blocks_with_the_missing_pose_weights_named(tmp_path):
    probes = PreflightProbes(
        command=(),
        base_url="http://127.0.0.1:8188",
        autostart=False,
        endpoint_state=lambda _: "free",
        fetch_object_info=lambda _: pytest.fail("no runtime"),
        fetch_system_stats=lambda _: pytest.fail("no runtime"),
        ram_probe=lambda: 1000,
        gpu_probe=lambda _: (12282, 11500),
        extras={
            "process_config": SimpleNamespace(
                command=["python", "main.py"], working_dir=str(tmp_path)
            )
        },
    )
    result = evaluate_workflow_preflight(_spec(), probes)
    gate = next(g for g in result.blocking if g.id == "asset_integrity")
    assert (
        SDPOSE_MODEL in gate.detail
        and RTDETR_MODEL in gate.detail
        and "models/checkpoints" in gate.detail
    )
    assert not result.queueable


# ------------------------------------------------------------------------------------------------ admission


def _built(tmp_path: Path):
    source, clip = _inputs(tmp_path)
    record = _record(tmp_path, clip, frames=17, version=FUN_POSE_VERSION, workflow_id=FUN_POSE_ID)
    record["derived"].update(frame_rate="24/1", frames_md5_sha256="a" * 64)
    record["contract"] = motion_source_contract(_spec(), 17).to_record()
    form = {
        "workflow_id": FUN_POSE_ID,
        "workflow_version": FUN_POSE_VERSION,
        "prompt": "walk forward",
        "seed": "424242",
        "frame_count": "17",
        "pose_video_path": str(clip),
        "experimental_opt_in": True,
        "prepared_motion_source": record,
    }
    controller, _service = _stack(tmp_path)
    builder = controller._njr_builder
    njr = builder.build_job(form, builder.freeze_inputs(source, form)).njr
    return njr, form


def test_pose_job_is_admitted_with_its_own_opt_in_and_refused_without_it(tmp_path):
    njr, _form = _built(tmp_path)
    require_workflow_admission(njr)
    stage = copy.deepcopy(njr.config["video_workflow"])
    stage["video_execution"]["experimental_opt_in"] = False
    record = SimpleNamespace(
        config={"video_workflow": stage},
        stage_chain_labels=["video_workflow"],
        input_image_paths=njr.input_image_paths,
    )
    with pytest.raises(ValueError, match="experimental opt-in"):
        require_workflow_admission(record)


def test_a_driver_prepared_for_the_canny_engine_is_not_reused_for_pose(tmp_path):
    source, clip = _inputs(tmp_path)
    record = _record(tmp_path, clip, frames=17, version="1.1.0", workflow_id=CANNY_ID)
    record["derived"].update(frame_rate="24/1", frames_md5_sha256="a" * 64)
    record["contract"] = motion_source_contract(_spec(CANNY_ID, "1.1.0"), 17).to_record()
    form = {
        "workflow_id": FUN_POSE_ID,
        "workflow_version": FUN_POSE_VERSION,
        "prompt": "walk forward",
        "seed": "424242",
        "frame_count": "17",
        "pose_video_path": str(clip),
        "experimental_opt_in": True,
        "prepared_motion_source": record,
    }
    controller, _service = _stack(tmp_path)
    builder = controller._njr_builder
    with pytest.raises(Exception, match="(?i)prepare"):
        builder.build_job(form, builder.freeze_inputs(source, form))


def test_backend_refuses_before_starting_the_runtime_when_the_weights_are_missing(tmp_path):
    njr, _form = _built(tmp_path)
    models = tmp_path / "comfy"
    models.mkdir()
    backend = ComfyWorkflowVideoBackend(
        process_manager=SimpleNamespace(
            config=SimpleNamespace(command=["python", "main.py"], working_dir=str(models)),
            ensure_running=lambda: pytest.fail("runtime start forbidden"),
        )
    )
    with pytest.raises(ValueError) as caught:
        backend.execute(None, _request(njr))
    message = str(caught.value)
    assert f"Model missing: {SDPOSE_MODEL} (Comfy models/checkpoints" in message
    assert f"Model missing: {RTDETR_MODEL} (Comfy models/diffusion_models" in message


# ------------------------------------------------------------------------------------------------ executor payload


def _request(njr) -> VideoExecutionRequest:
    stage = copy.deepcopy(njr.config["video_workflow"])
    return VideoExecutionRequest(
        backend_id="comfy",
        stage_name="video_workflow",
        stage_config=stage,
        output_dir=Path(njr.input_image_paths[0]).parent,
        input_image_path=Path(njr.input_image_paths[0]),
        prompt=stage["prompt"],
        negative_prompt=stage["negative_prompt"],
        workflow_id=FUN_POSE_ID,
        workflow_version=FUN_POSE_VERSION,
        experimental_opt_in=True,
        job_id=njr.job_id,
    )


def test_the_payload_the_runner_would_send_carries_the_pose_graph(tmp_path):
    njr, _form = _built(tmp_path)
    request = _request(njr)
    compiled = WorkflowCompiler().compile(_spec(), request)
    client = Mock()
    client.upload_image.side_effect = lambda path, **_kw: {
        "name": Path(path).name,
        "subfolder": "",
        "type": "input",
    }
    backend = ComfyWorkflowVideoBackend(client=client, process_manager=SimpleNamespace())
    payload = backend._build_queue_payload(compiled, request, client=client, object_info={})
    prompt = payload["prompt"]
    assert payload["extra_data"]["workflow_id"] == FUN_POSE_ID
    assert payload["extra_data"]["workflow_version"] == FUN_POSE_VERSION
    assert "Canny" not in {n["class_type"] for n in prompt.values()}
    # The driver reaches the graph as an uploaded file name, and only through the pose chain.
    assert prompt["12"] == {
        "class_type": "LoadVideo",
        "inputs": {"file": Path(request.stage_config["pose_video_path"]).name},
    }
    assert prompt["14"]["inputs"]["resize_type.longer_size"] == 1024
    assert prompt["15"]["inputs"]["image"] == ["14", 0]
    assert prompt["16"]["inputs"]["bboxes"] == ["15", 0]
    assert prompt["17"]["inputs"]["keypoints"] == ["16", 0]
    assert prompt["8"]["inputs"]["control_video"] == ["17", 0]
    assert prompt["8"]["inputs"]["length"] == 17 and (
        prompt["8"]["inputs"]["width"],
        prompt["8"]["inputs"]["height"],
    ) == (480, 832)
    assert prompt["18"]["inputs"]["ckpt_name"] == SDPOSE_MODEL
    assert prompt["19"]["inputs"]["unet_name"] == RTDETR_MODEL
    assert prompt["9"]["inputs"]["seed"] == 424242
    # Nothing but the reference image and the driver is uploaded; the weights are never sent.
    uploaded = {Path(call.args[0]).name for call in client.upload_image.call_args_list}
    assert uploaded == {
        Path(request.input_image_path).name,
        Path(request.stage_config["pose_video_path"]).name,
    }


# ------------------------------------------------------------------------------------------------ driving frames


def test_the_pose_chain_is_a_verified_one_frame_per_frame_path():
    spec = _spec()
    verdict = driving_frame_consumption(spec)
    assert verdict.verified and verdict.requires_prepared_source
    assert verdict.runtime_revision == "6b747c0428c343e1417219641db93a4fb7cb69ae"
    assert "one pose image per driving frame" in verdict.rule
    # The Canny path keeps its own verdict and wording.
    canny = driving_frame_consumption(_spec(CANNY_ID, "1.1.0"))
    assert canny.verified and "Canny (0.1 / 0.6)" in canny.rule


def _mutated(mutate):
    spec = _spec()
    defaults = copy.deepcopy(spec.backend_defaults)
    mutate(defaults["prompt_template"], defaults)
    return replace(spec, backend_defaults=defaults)


def _insert_frame_selector(graph, _defaults):
    graph["30"] = {
        "class_type": "ImageFromBatch",
        "inputs": {"image": ["13", 0], "batch_index": 4, "length": 17},
    }
    graph["14"]["inputs"]["input"] = ["30", 0]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda g, d: g["8"]["inputs"].update(
            control_video=["16", 0]
        ),  # control video skips the drawing node
        lambda g, d: g["8"]["inputs"].update(control_video=["17", 1]),
        lambda g, d: g["8"]["inputs"].update(start_image=["7", 0]),
        lambda g, d: g["17"]["inputs"].update(draw_hands=False),
        lambda g, d: g["17"]["inputs"].update(draw_face=False),
        lambda g, d: g["17"]["inputs"].update(draw_body=False),
        lambda g, d: g["17"]["inputs"].update(keypoints=["16", 1]),
        lambda g, d: g["16"].update(class_type="CustomPoseExtractor"),
        lambda g, d: g["16"]["inputs"].update(image=["13", 0]),  # extractor reads unresized frames
        lambda g, d: g["16"]["inputs"].update(bboxes=["18", 0]),
        lambda g, d: g["16"]["inputs"].update(
            vae=["3", 0]
        ),  # a VAE that is not the pose checkpoint's
        lambda g, d: g["15"]["inputs"].update(
            image=["13", 0]
        ),  # boxes read other frames than the extractor
        lambda g, d: g["14"]["inputs"].update(resize_type="scale dimensions"),
        lambda g, d: g["14"]["inputs"].update(**{"resize_type.longer_size": "1024"}),
        lambda g, d: g["14"]["inputs"].update(
            input=["13", 1]
        ),  # audio output of the video components
        _insert_frame_selector,
        lambda g, d: g["13"].update(class_type="CustomVideoLoader"),
        lambda g, d: g["12"]["inputs"].update(file="other.mp4"),
        lambda g, d: g["18"].update(class_type="UNETLoader"),
        lambda g, d: d["provenance"].update(comfyui_revision="unknown"),
    ],
)
def test_pose_frame_consumption_recognition_fails_closed(mutate):
    assert not driving_frame_consumption(_mutated(mutate)).verified


def test_a_second_consumer_or_a_missing_one_is_not_recognised():
    def second(graph, _d):
        graph["40"] = copy.deepcopy(graph["8"])

    assert not driving_frame_consumption(_mutated(second)).verified


def test_the_canny_predicate_does_not_accept_a_pose_graph_and_vice_versa():
    canny = _spec(CANNY_ID, "1.1.0")
    # Canny's control_video pointed at a pose node that is not the verified chain is not rescued by the Canny rule.
    broken = copy.deepcopy(canny.backend_defaults)
    broken["prompt_template"]["8"]["inputs"]["control_video"] = ["99", 0]
    assert not driving_frame_consumption(replace(canny, backend_defaults=broken)).verified
    # And the pose graph with its drawing node swapped for Canny is judged by the Canny rule alone.
    swapped = copy.deepcopy(_spec().backend_defaults)
    swapped["prompt_template"]["17"] = {
        "class_type": "Canny",
        "inputs": {"image": ["16", 0], "low_threshold": 0.1, "high_threshold": 0.6},
    }
    assert not driving_frame_consumption(replace(_spec(), backend_defaults=swapped)).verified


def test_other_workflows_keep_their_driving_frame_verdicts():
    registry = build_default_workflow_registry()
    animate = registry.get("wan_animate2_drive_i2v_v1", "1.2.0", allow_experimental=True)
    verdict = driving_frame_consumption(animate)
    assert verdict.verified and not verdict.requires_prepared_source
    prompt_only = registry.get("wan22_ti2v_5b_i2v_v1", "1.3.0")
    assert not driving_frame_consumption(prompt_only).verified


# ------------------------------------------------------------------------------------------------ preparation, display


def test_the_bounded_preparation_applies_to_pose_as_to_canny_and_to_nothing_else():
    assert fun_control_resize(3840, 2160, FUN_POSE_ID) == (832, 468)
    assert fun_control_resize(3840, 2160, CANNY_ID) == (832, 468)
    assert fun_control_resize(800, 600, FUN_POSE_ID) is None
    assert fun_control_resize(3840, 2160, "wan_animate2_drive_i2v_v1") is None


def test_alignment_is_not_offered_and_says_the_pose_map_is_why():
    support = alignment_support(_spec())
    assert not support.supported and "pose map" in support.reason


def test_the_conditioning_contract_describes_a_pose_map_not_canny():
    contract = conditioning_contract(_spec())
    assert contract.mechanism == MECH_POSE_MAP_THEN_RESIZE
    assert not contract.edge_preprocessing and contract.preprocessing_before_resize is None
    assert [s.kind for s in contract.stages] == [
        "decode",
        "decode",
        "pose_prepare",
        "person_detect",
        "pose_extract",
        "pose_draw",
        "vae_encode",
    ]
    assert contract.trial and contract.qualification_status == "trial_unqualified"
    assert "pose map" in contract.mechanism_label.lower()
    assert contract.acceptance(REP_RGB_FOOTAGE).accepted
    assert not contract.acceptance(REP_PRECOMPUTED_EDGES).accepted
    pose = contract.acceptance(REP_POSE_MAP)
    assert not pose.accepted and "second time" in pose.note
    # The Canny engine's contract is untouched.
    canny = conditioning_contract(_spec(CANNY_ID, "1.1.0"))
    assert canny.edge_preprocessing and canny.preprocessing_before_resize is True


def test_the_conditioning_preview_says_pose_preview_is_not_available_instead_of_failing():
    contract = conditioning_contract(_spec())
    facts = SimpleNamespace(
        frame_count=40, display_width=640, display_height=360, reported_fps=24.0
    )

    def forbidden(*_a, **_kw):
        pytest.fail("nothing may be decoded for a pose engine")

    preview = build_preview(
        "driver.mp4",
        ffmpeg="no-ffmpeg",
        facts=facts,
        target_size=(480, 832),
        runner=forbidden,
        contract=contract,
    )
    assert not preview.ok and preview.error == PREVIEW_UNAVAILABLE_POSE
    assert PREVIEW_UNAVAILABLE_POSE.startswith("Pose preview not available")
    assert preview.workflow_key == contract.key and not preview.frames


def test_canny_follow_copy_on_comfyui_0482_takes_a_driving_video():
    # VIDEO-0482-CANNY-TIMING: Canny, Wan22FunControlToVideo and common_upscale are identical on v0.38.0 and v0.48.2.
    old = driving_frame_consumption(_spec(CANNY_ID, "1.1.0"))
    new = driving_frame_consumption(_spec(CANNY_ID, "1.2.0"))
    assert new.verified and new.requires_prepared_source
    assert new.runtime_revision == "d17e3b67206f516a278a7b4b22bd312cdb0ec2ca"
    assert new.rule == old.rule


def test_canny_0482_still_refuses_an_unread_revision_or_changed_thresholds():
    spec = _spec(CANNY_ID, "1.2.0")
    defaults = dict(spec.backend_defaults)
    defaults["provenance"] = {**defaults["provenance"], "comfyui_revision": "0" * 40}
    assert not driving_frame_consumption(replace(spec, backend_defaults=defaults)).verified
    template = json.loads(json.dumps(spec.backend_defaults["prompt_template"]))
    for node in template.values():
        if node.get("class_type") == "Canny":
            node["inputs"]["low_threshold"] = 0.4
    defaults = {**spec.backend_defaults, "prompt_template": template}
    assert not driving_frame_consumption(replace(spec, backend_defaults=defaults)).verified
