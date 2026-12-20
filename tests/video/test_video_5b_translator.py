"""VIDEO-ADAPT-120: registered 5B translation and the ordinary desktop Queue path.

Synthetic PNGs, fake Comfy/process/probes only. No endpoints, models or GPU.
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from src.controller.video_workflow_controller import VideoWorkflowController
from src.queue.job_model import JobStatus
from src.utils.snapshot_builder_v2 import normalized_job_from_snapshot
from src.video.video_5b_translator import validate_5b_dispatch
from src.video.video_admission_contract import freeze_video_contract
from src.video.video_backend_registry import VideoBackendRegistry
from src.video.video_execution_resolver import VideoContractError, VideoExecutionResolver
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_contracts import WorkflowDependencySpec
from src.video.workflow_registry import WorkflowRegistry, build_default_workflow_registry
from tests.integration.test_pr_vid_120_neutral_video_queue import _build_stack
from tests.video.test_pr_vid_wan_324_frames_out import _FramesComfy
from tests.video.test_video_adapter_contract import GOLDEN_GRAPH, KEY, NEGATIVE, PROMPT, _request
from tests.video.test_wan22_experimental_workflow import _backend


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _contract_request(tmp_path, version="1.7.0"):
    request = _request(workflow_version=version)
    request.workflow_version = version
    request.stage_config["video_execution"]["workflow_version"] = version
    source, prepared = tmp_path / "original.png", tmp_path / "prepared.png"
    Image.new("RGB", (768, 768), "navy").save(source)
    Image.new("RGB", (480, 832), "navy").save(prepared)
    request.input_image_path = prepared
    request.output_dir = tmp_path / "output"
    prep = request.stage_config["source_preparation"]
    prep["original_source_path"], prep["prepared_image_path"] = str(source), str(prepared)
    freeze_video_contract(
        request.stage_config,
        {
            "original_path": str(source),
            "prepared_path": str(prepared),
            "original_sha256": _sha(source),
            "prepared_sha256": _sha(prepared),
        },
    )
    return request


def _resolve(backend, request):
    registry = VideoBackendRegistry()
    registry.register(backend)
    resolver = VideoExecutionResolver(registry)
    intent = resolver.build_intent("video_workflow", request.stage_config, has_source_image=True)
    assert resolver.resolve("video_workflow", intent) is backend
    resolver.apply(request, intent)


def _spec():
    return build_default_workflow_registry().get(*KEY)


def _registered_backend(tmp_path, spec):
    client = _FramesComfy(tmp_path, frames=17)
    backend = _backend(client)
    registry = WorkflowRegistry()
    registry.register(spec)
    backend._workflow_registry = registry
    return backend, client


def _reorder(spec):
    graph = spec.backend_defaults["prompt_template"]
    names = {key: f"node-{100 - int(key)}" for key in graph}

    def ports(node):
        return {
            name: [names[value[0]], value[1]] if isinstance(value, list) else value
            for name, value in node["inputs"].items()
        }

    spec.backend_defaults["prompt_template"] = {
        names[key]: {"class_type": node["class_type"], "inputs": ports(node)}
        for key, node in reversed(list(graph.items()))
    }
    return spec


@pytest.mark.parametrize("version", ["1.6.0", "1.7.0"])
@pytest.mark.parametrize("reordered", [False, True])
def test_golden_translator_uses_registered_named_ports(tmp_path, reordered, version):
    request = _contract_request(tmp_path, version)
    spec = build_default_workflow_registry().get(KEY[0], version)
    if reordered:
        spec = _reorder(spec)
    backend, client = _registered_backend(tmp_path, spec)
    before = deepcopy(request)
    _resolve(backend, request)
    compiled = WorkflowCompiler().compile(spec, request)
    if not reordered:
        expected = deepcopy(GOLDEN_GRAPH)
        expected["7"]["inputs"]["image"] = str(request.input_image_path)
        assert compiled.backend_payload["prompt"] == expected
    assert compiled.compiled_inputs == {
        "source_image": str(request.input_image_path),
        "target_width": 480,
        "target_height": 832,
        "frame_count": 17,
        "prompt": PROMPT,
        "negative_prompt": NEGATIVE,
        "seed": 1219,
    }
    assert compiled.compiler_metadata["video_translator"] == "stablenew.local-5b.v1"
    assert request.stage_config == before.stage_config and client.queued == []


@pytest.mark.parametrize(
    "defect",
    [
        "swapped_polarity",
        "missing_port",
        "wrong_type",
        "unknown_node",
        "missing_node",
        "cycle",
        "output_index",
        "extra_port",
        "sampler",
        "fp16",
        "direct_video",
        "dependency",
        "binding",
        "artifact_kind",
        "fps",
    ],
)
def test_bad_registered_graph_refuses_at_resolver_before_dispatch(tmp_path, defect):
    request = _contract_request(tmp_path)
    spec = _spec()
    graph = spec.backend_defaults["prompt_template"]
    if defect == "swapped_polarity":
        graph["9"]["inputs"]["positive"], graph["9"]["inputs"]["negative"] = ["6", 0], ["5", 0]
    elif defect == "missing_port":
        del graph["8"]["inputs"]["start_image"]
    elif defect == "wrong_type":
        graph["8"]["inputs"]["start_image"] = ["3", 0]
    elif defect == "unknown_node":
        graph["8"]["class_type"] = "UnreviewedLatent"
    elif defect == "missing_node":
        del graph["7"]
    elif defect == "cycle":
        graph["4"]["inputs"]["model"] = ["9", 0]
    elif defect == "output_index":
        graph["8"]["inputs"]["start_image"] = ["7", 1]
    elif defect == "extra_port":
        graph["9"]["inputs"]["control"] = "dropped"
    elif defect == "sampler":
        graph["9"]["inputs"]["sampler_name"] = "euler"
    elif defect == "fp16":
        graph["2"]["inputs"]["clip_name"] = "umt5_xxl_fp16.safetensors"
    elif defect == "direct_video":
        graph["11"]["class_type"] = "SaveVideo"
    elif defect == "dependency":
        spec = replace(
            spec,
            dependency_specs=(
                *spec.dependency_specs,
                WorkflowDependencySpec("unknown", "stock_node", "UnreviewedNode"),
            ),
        )
    elif defect == "binding":
        bindings = list(spec.input_bindings)
        bindings[0] = replace(bindings[0], source_field="negative_prompt")
        spec = replace(spec, input_bindings=tuple(bindings))
    elif defect == "artifact_kind":
        bindings = tuple(replace(b, artifact_type="image") for b in spec.output_bindings)
        spec = replace(spec, output_bindings=bindings)
    elif defect == "fps":
        spec.backend_defaults["output_policy"]["fps"] = 16
    backend, client = _registered_backend(tmp_path, spec)
    with pytest.raises(VideoContractError):
        _resolve(backend, request)
    assert client.queued == []


@pytest.mark.parametrize(
    "field,value",
    [
        ("seed", 898471028164125),
        ("fps", 16),
        ("sampler_name", "euler"),
        ("backend_options", {"seed": 1}),
    ],
)
def test_unsupported_request_refuses_before_dispatch(tmp_path, field, value):
    request = _contract_request(tmp_path)
    if field == "backend_options":
        request.backend_options = value
    else:
        request.stage_config[field] = value
    backend, client = _registered_backend(tmp_path, _spec())
    with pytest.raises(VideoContractError):
        _resolve(backend, request)
    assert client.queued == []


def test_changed_input_and_mutated_compiler_output_refuse_before_upload(tmp_path):
    request = _contract_request(tmp_path)
    spec = _spec()
    compiled = WorkflowCompiler().compile(spec, request)
    compiled.backend_payload["prompt"]["9"]["inputs"]["seed"] = 1219 % 100
    with pytest.raises(ValueError, match="rendered graph"):
        validate_5b_dispatch(spec, request, compiled)
    compiled = WorkflowCompiler().compile(spec, request)
    request.input_image_path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="bytes changed"):
        validate_5b_dispatch(spec, request, compiled)


@pytest.mark.parametrize("reordered", [False, True])
def test_desktop_queue_sqlite_runner_frames_encode_manifest_and_replay(
    tmp_path, monkeypatch, reordered
):
    spec = _reorder(_spec()) if reordered else _spec()
    backend, client = _registered_backend(tmp_path, spec)

    # Frames retain the admitted geometry; intentionally return history in reverse order.
    def download(filename, destination, **_kw):
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (480, 832), (int(filename.split("_")[2]) * 10, 40, 90)).save(path)
        return path

    client.download_view = download
    encode_calls = []

    def encode(**kwargs):
        encode_calls.append(kwargs)
        Path(kwargs["output_path"]).write_bytes(b"synthetic mp4")
        return Path(kwargs["output_path"])

    monkeypatch.setattr("src.video.frames_out.export_image_sequence_video", encode)
    monkeypatch.setattr(
        "src.video.comfy_workflow_backend.write_video_container_metadata", lambda *_a, **_k: True
    )
    repo, queue, service, pipeline_controller = _build_stack(tmp_path, [backend])
    source = tmp_path / "source.png"
    Image.new("RGB", (768, 768), "navy").save(source)
    desktop = VideoWorkflowController(
        app_controller=SimpleNamespace(job_service=service, output_dir=str(tmp_path / "output"))
    )
    try:
        job_id = desktop.submit_video_workflow_job(
            source_image_path=source,
            form_data={
                "workflow_id": KEY[0],
                "workflow_version": KEY[1],
                "prompt": PROMPT,
                "negative_prompt": NEGATIVE,
                "seed": "1219",
                "frame_count": 17,
                "interpolation": {"enabled": False},
            },
        )
        queued = queue.get_job(job_id)
        frozen = normalized_job_from_snapshot(queued.snapshot)
        assert frozen is not None
        assert repo.get_job_model(job_id)._normalized_record.to_dict() == frozen.to_dict()
        service.runner.run_once(queued)
        done = repo.get_job(job_id)
        assert done.status is JobStatus.COMPLETED, done.error_message or done.result
        assert len(client.queued) == len(encode_calls) == 1
        call = encode_calls[0]
        assert call["fps"] == 24 and call["require_all_frames"] is True
        assert (call["settings"].crf, call["settings"].pix_fmt) == (16, "yuv420p")
        assert [p.name for p in call["image_paths"]] == client.frame_names
        manifests = list((tmp_path / "output").rglob("*.json"))
        manifest = next(
            data
            for p in manifests
            if "frames_out" in (data := json.loads(p.read_text(encoding="utf-8")))
        )
        frames = manifest["frames_out"]
        assert frames["reconciliation"]["status"] == "match"
        assert frames["frame_count"] == frames["expected_frame_count"] == 17
        assert frames["frame_sha256"] == [_sha(p) for p in call["image_paths"]]
        assert (
            manifest["compiled_workflow"]["compiler_metadata"]["video_translator"]
            == "stablenew.local-5b.v1"
        )
        assert queued._normalized_record.to_dict() == frozen.to_dict()
        assert pipeline_controller.replay_job_from_history(job_id) == 1
        [replay] = queue.list_jobs(JobStatus.QUEUED)
        assert replay._normalized_record.source.parent_job_id == job_id
        service.runner.run_once(replay)
        assert repo.get_job(replay.job_id).status is JobStatus.COMPLETED
        assert len(client.queued) == 2
    finally:
        service.runner.stop()
        repo.close()


@pytest.mark.parametrize("controls", [["source_image"], ["source_image", "camera_intent"]])
def test_unsupported_or_dropped_controls_refuse(tmp_path, controls):
    request = _contract_request(tmp_path)
    request.stage_config["video_execution"]["controls"] = controls
    backend, client = _registered_backend(tmp_path, _spec())
    with pytest.raises(VideoContractError):
        _resolve(backend, request)
    assert client.queued == []


def test_schema_coercion_cannot_change_seed_before_post(tmp_path):
    request = _contract_request(tmp_path)
    backend, client = _registered_backend(tmp_path, _spec())
    client.info["KSampler"]["input"]["required"]["seed"] = ["STRING"]
    compiled = WorkflowCompiler().compile(_spec(), request)
    with pytest.raises(ValueError, match="normalization"):
        backend._build_queue_payload(compiled, request, client=client, object_info=client.info)
    assert client.queued == []


def test_frames_contract_refuses_mp4_disguised_in_history_images(tmp_path, monkeypatch):
    request = _contract_request(tmp_path)
    backend, client = _registered_backend(tmp_path, _spec())
    client.frame_names = ["pretend-frame.mp4"]

    def download(filename, destination, **_kw):
        Path(destination).parent.mkdir(parents=True, exist_ok=True)
        Path(destination).write_bytes(b"fake video")
        return Path(destination)

    client.download_view = download
    monkeypatch.setattr(
        "src.video.comfy_workflow_backend.encode_frames_out",
        lambda **_kw: pytest.fail("wrong artifact reached encoder"),
    )
    with pytest.raises(ValueError, match="artifact kind"):
        backend.execute(None, request)
    assert len(client.queued) == 1  # history is knowable only after the one fake POST


def test_real_local_cpu_encoder_retains_17_ordered_frames(tmp_path):
    from src.pipeline.video import resolve_ffmpeg_executable
    from src.video.video_interpolation import _decode_frames

    if resolve_ffmpeg_executable() is None:
        pytest.skip("FFmpeg is not installed")
    request = _contract_request(tmp_path)
    backend, client = _registered_backend(tmp_path, _spec())

    def download(filename, destination, **_kw):
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (480, 832), (int(filename.split("_")[2]) * 10, 40, 90)).save(path)
        return path

    client.download_view = download
    result = backend.execute(None, request)
    assert result is not None and Path(result.primary_path).is_file()
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert manifest["frames_out"]["frame_count"] == 17
    assert manifest["frames_out"]["fps"] == 24
    decoded = _decode_frames(
        video_path=Path(result.primary_path), work_dir=tmp_path / "decoded", cancel_token=None
    )
    assert len(decoded) == 17
    for index, image in enumerate(decoded, 1):
        with image:
            assert image.size == (480, 832)
            assert abs(image.getpixel((200, 200))[0] - index * 10) <= 4


def test_production_compilation_cannot_use_an_offline_alternate(tmp_path):
    request = _contract_request(tmp_path)
    alternate = build_default_workflow_registry().get(KEY[0], "1.6.0")
    with pytest.raises(ValueError, match="substitute a workflow identity"):
        WorkflowCompiler().compile(alternate, request)
