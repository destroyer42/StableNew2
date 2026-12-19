"""Offline 5B comparison fixtures. No target, client, model or queue is started."""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image

from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.pipeline.pipeline_runner import PipelineRunner
from src.video.video_backend_registry import build_default_video_backend_registry
from src.video.video_backend_types import VideoExecutionRequest
from src.video.video_execution_resolver import VideoExecutionResolver
from src.video.video_graph_compatibility import (
    compile_video_graph,
    require_compatible_graph,
    video_requirements,
)
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from src.video.workflow_catalog import WAN22_WORKFLOW_ID
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_registry import build_default_workflow_registry

WINDOWS = (WAN22_WORKFLOW_ID, "1.7.0")
ALTERNATE = (WAN22_WORKFLOW_ID, "1.6.0")


def _job(tmp_path: Path, size=(64, 48)) -> VideoExecutionRequest:
    source = tmp_path / "source.png"
    Image.new("RGB", size, (25, 40, 70)).save(source)
    builder = VideoWorkflowNjrBuilder(
        workflow_registry=DefaultWorkflowRegistryPort(),
        output_dir_provider=lambda: str(tmp_path / "out"),
    )
    form = {
        "workflow_id": WINDOWS[0],
        "workflow_version": WINDOWS[1],
        "prompt": "slow pan",
        "negative_prompt": "shake",
        "seed": "0",
        "frame_count": 81,
    }
    njr = builder.build_job(form, builder.freeze_inputs(source, form)).njr
    stage = PipelineRunner._stage_config_dict_for_video(njr, "video_workflow")
    resolver = VideoExecutionResolver(build_default_video_backend_registry())
    intent = resolver.build_intent("video_workflow", stage, has_source_image=True)
    backend = resolver.resolve("video_workflow", intent)
    job = VideoExecutionRequest(
        backend_id=backend.backend_id,
        stage_name="video_workflow",
        stage_config=stage,
        output_dir=tmp_path / "out",
        job_id=njr.job_id,
        input_image_path=Path(njr.input_image_paths[0]),
        prompt=stage["prompt"],
        negative_prompt=stage["negative_prompt"],
    )
    resolver.apply(job, intent)
    return job


@pytest.mark.parametrize(
    ("source", "target"), [((64, 48), (832, 480)), ((48, 64), (480, 832)), ((48, 48), (480, 832))]
)
def test_windows_matches_existing_compiler_and_replay(tmp_path, source, target):
    job = _job(tmp_path, source)
    before = deepcopy(job)
    expected = WorkflowCompiler().compile_registered(
        build_default_workflow_registry(),
        workflow_id=WINDOWS[0],
        workflow_version=WINDOWS[1],
        request=job,
    )
    required = video_requirements(job)
    assert required.size == target
    assert required.source_size == source
    assert required.output.frame_count == 81
    assert required.output.fps == 24
    assert required.model == "wan2.2_ti2v_5B_fp16.safetensors"
    assert required.weight_dtype == "default"
    assert len(required.assets) == 3
    compiled = compile_video_graph(job, WINDOWS)
    assert compiled.backend_payload == expected.backend_payload
    assert compiled.compiled_outputs == {"output_dir": str(job.output_dir)}
    graph = compiled.backend_payload["prompt"]
    assert graph["7"]["inputs"]["image"] == required.prepared
    assert graph["5"]["inputs"]["text"] == "slow pan"
    assert graph["6"]["inputs"]["text"] == "shake"
    latent = graph["8"]["inputs"]
    assert (latent["width"], latent["height"], latent["length"]) == (*target, 81)
    sampler = graph["9"]["inputs"]
    assert (sampler["seed"], sampler["sampler_name"], sampler["scheduler"]) == (
        0,
        "uni_pc",
        "simple",
    )
    assert graph["11"]["class_type"] == "SaveImage"
    assert job == before
    assert compile_video_graph(before, WINDOWS) == compiled


def test_alternate_registration_preserves_request_and_distinguishes_implementation(tmp_path):
    job = _job(tmp_path)
    before = deepcopy(job)
    require_compatible_graph(video_requirements(job), ALTERNATE)
    compiled = compile_video_graph(job, ALTERNATE)
    assert compiled.workflow_version == compiled.backend_payload["workflow_version"] == "1.6.0"
    assert compiled.compiler_metadata["requested_workflow_version"] == "1.7.0"
    assert len(compiled.compiler_metadata["implementation_graph_sha256"]) == 64
    assert (
        compiled.backend_payload["prompt"]
        == compile_video_graph(job, WINDOWS).backend_payload["prompt"]
    )
    assert job == before


@pytest.mark.parametrize(
    "key",
    [
        ("mac", "unqualified"),
        (WAN22_WORKFLOW_ID, "1.2.0"),
        (WAN22_WORKFLOW_ID, "1.8.0"),
        ("unknown", "1"),
    ],
)
def test_no_target_or_unreviewed_graph_as_implementation(tmp_path, key):
    job = _job(tmp_path)
    with pytest.raises(ValueError, match="No reviewed"):
        compile_video_graph(job, key)
    assert "mac" not in build_default_video_backend_registry().list_backend_ids()


def test_no_substitution(tmp_path):
    job = _job(tmp_path)
    required = video_requirements(job)
    for field, value in {
        "size": (480, 832),
        "preparation": "fit",
        "controls": ("pose",),
        "assets": (),
        "model": "other",
        "weight_dtype": "fp8",
        "sampler": "euler",
        "scheduler": "normal",
        "steps": 15,
        "cfg": 4,
        "shift": 7,
        "denoise": 0.5,
    }.items():
        with pytest.raises(ValueError):
            require_compatible_graph(replace(required, **{field: value}), WINDOWS)
    for field, value in {"fps": 25, "frame_count": 80, "format": "jpeg", "mode": "video"}.items():
        with pytest.raises(ValueError):
            require_compatible_graph(
                replace(required, output=replace(required.output, **{field: value})), ALTERNATE
            )
    for field, value in {
        "seed": -1,
        "frame_count": None,
        "fps": 30,
        "prompt": "changed",
        "workflow_version": "1.6.0",
        "operator_controls": {"cfg": 4},
        "steps": 30,
        "sampler_name": "euler",
        "model": "different",
        "interpolation": {"enabled": True},
        "prompt_template": {},
    }.items():
        with pytest.raises(ValueError, match=field):
            compile_video_graph(
                replace(job, stage_config={**job.stage_config, field: value}), WINDOWS
            )
    with pytest.raises(ValueError, match="prepared"):
        video_requirements(replace(job, input_image_path=tmp_path / "original.png"))
    with pytest.raises(ValueError, match="options"):
        video_requirements(replace(job, backend_options={"prompt": {}}))


def test_modified_registered_template_is_not_trusted(tmp_path, monkeypatch):
    job = _job(tmp_path)
    registry = build_default_workflow_registry()
    registry.get(*ALTERNATE).backend_defaults["prompt_template"]["9"]["inputs"]["steps"] = 1
    monkeypatch.setattr(
        "src.video.video_graph_compatibility.build_default_workflow_registry", lambda: registry
    )
    with pytest.raises(ValueError, match="template changed"):
        compile_video_graph(job, ALTERNATE)


def test_matched_5b_job_cannot_smuggle_mac_routing_or_precision_into_intent(tmp_path):
    job = _job(tmp_path)
    baseline = video_requirements(job)
    require_compatible_graph(baseline, WINDOWS)
    for block, option in [
        ("video_execution", {"target": "mac", "qualified": True}),
        ("video_execution", {"weight_dtype": "fp8"}),
        ("source_preparation", {"crop_box": [1, 2, 3, 4]}),
    ]:
        stage = deepcopy(job.stage_config)
        stage[block].update(option)
        with pytest.raises(ValueError, match="Unsupported"):
            compile_video_graph(replace(job, stage_config=stage), WINDOWS)
    assert video_requirements(job) == baseline


def test_changed_binding_cannot_swap_prompts(tmp_path, monkeypatch):
    job = _job(tmp_path)
    registry = build_default_workflow_registry()
    spec = registry.get(*ALTERNATE)
    bindings = tuple(
        replace(b, source_field="negative_prompt") if b.binding_name == "prompt" else b
        for b in spec.input_bindings
    )
    changed = replace(spec, input_bindings=bindings)
    get = registry.get
    monkeypatch.setattr(registry, "get", lambda *key: changed if key == ALTERNATE else get(*key))
    monkeypatch.setattr(
        "src.video.video_graph_compatibility.build_default_workflow_registry", lambda: registry
    )
    with pytest.raises(ValueError, match="bindings changed"):
        compile_video_graph(job, ALTERNATE)
