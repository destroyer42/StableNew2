"""VIDEO-ADAPT-110 through the desktop Queue, SQLite, snapshot and resolver seams.

Synthetic media and a fake runner only; no backend connection or GPU execution.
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

from src.controller.job_service import JobService
from src.controller.video_workflow_controller import VideoWorkflowController
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.utils.snapshot_builder_v2 import build_job_snapshot, normalized_job_from_snapshot
from src.video.video_admission_contract import CONTRACT_KEY, require_video_request_contract
from src.video.video_backend_registry import VideoBackendRegistry
from src.video.video_backend_types import VideoBackendCapabilities, VideoExecutionRequest
from src.video.video_execution_resolver import VideoContractError, VideoExecutionResolver
from src.video.workflow_registry import build_default_workflow_registry

WF = "wan22_ti2v_5b_i2v_v1"


@pytest.fixture
def stack(tmp_path, monkeypatch):
    monkeypatch.delenv("STABLENEW_RIFE_EXE", raising=False)
    monkeypatch.setenv("PATH", "")
    queue = JobQueue(repository=JobRepository(tmp_path / "jobs.sqlite"))
    runner = SimpleNamespace(is_running=lambda: False, start=lambda: pytest.fail("runner started"))
    service = JobService(queue, runner=runner)
    controller = VideoWorkflowController(
        app_controller=SimpleNamespace(job_service=service, output_dir=str(tmp_path / "output"))
    )
    source = tmp_path / "source.png"
    Image.new("RGB", (48, 48), (10, 40, 90)).save(source)
    return controller, service, source


def _queue(stack, **changes):
    controller, service, source = stack
    form = {
        "workflow_id": WF,
        "workflow_version": "1.7.0",
        "prompt": "A paper boat drifts.",
        "negative_prompt": "camera shake",
        "seed": "1219",
        "frame_count": 17,
        "interpolation": {"enabled": True},
    }
    form.update(changes)
    job_id = controller.submit_video_workflow_job(source_image_path=source, form_data=form)
    job = service.job_queue.get_job(job_id)
    assert job is not None
    njr = normalized_job_from_snapshot(job.snapshot)
    assert njr is not None
    return njr, job


def _stage(njr):
    stage = njr.stages[0].to_dict()
    stage.update(stage.pop("extra"))
    return stage


def _request(njr):
    stage = _stage(njr)
    return VideoExecutionRequest(
        backend_id="comfy",
        stage_name="video_workflow",
        stage_config=stage,
        input_image_path=Path(njr.input_image_paths[0]),
        output_dir=Path(njr.path_output_dir),
        prompt=njr.positive_prompt,
        negative_prompt=njr.negative_prompt,
        job_id=njr.job_id,
        workflow_id=stage["workflow_id"],
        workflow_version=stage["workflow_version"],
    )


def _resolve(njr):
    registry = VideoBackendRegistry()
    registry.register(
        SimpleNamespace(
            backend_id="comfy",
            capabilities=VideoBackendCapabilities(
                backend_id="comfy",
                stage_types=("video_workflow",),
                controls=("source_image", "prompt_text", "negative_prompt"),
                required_controls=("source_image",),
            ),
        )
    )
    resolver = VideoExecutionResolver(registry)
    request = _request(njr)
    intent = resolver.build_intent("video_workflow", request.stage_config, has_source_image=True)
    assert resolver.resolve("video_workflow", intent).backend_id == "comfy"
    resolver.apply(request, intent)
    return request


def _changed(njr, mutate):
    data = njr.to_dict()
    mutate(data)
    return NormalizedJobRecord.from_dict(data)


def _both(data, name, value):
    data["workload"]["config"]["video_workflow"][name] = deepcopy(value)
    data["stages"][0]["extra"][name] = deepcopy(value)


def test_desktop_queue_snapshot_restore_resolver_preserves_semantics(stack):
    njr, job = _queue(stack, finishing={"loop_mode": "ping_pong"})
    before = njr.to_dict()
    snap = json.loads(json.dumps(build_job_snapshot(job, njr)))
    restored = normalized_job_from_snapshot(snap)
    assert restored.to_dict() == before
    request = _resolve(restored)
    contract = request.stage_config["video_execution"][CONTRACT_KEY]
    assert contract["schema"] == "stablenew.video-admission.v1"
    intent = contract["intent"]
    assert (intent["prompt"], intent["negative_prompt"], intent["seed"]) == (
        "A paper boat drifts.",
        "camera shake",
        1219,
    )
    assert intent["fps"] == {"numerator": 24, "denominator": 1}
    assert intent["frame_count"] == 17
    assert intent["output_mode"] == "frames" and intent["output_format"] == "png"
    assert intent["sampling"] == {
        "sampler": "uni_pc",
        "scheduler": "simple",
        "steps": 20,
        "cfg": 5.0,
        "denoise": 1.0,
        "shift": 8.0,
    }
    assert len(intent["models"]) == 3
    assert (
        contract["source"]["original_sha256"] == hashlib.sha256(stack[2].read_bytes()).hexdigest()
    )
    assert contract["postprocessing"]["finishing"]["loop_mode"] == "ping_pong"
    assert contract["target_policy"] == {"version": 1, "mode": "local_only", "backend_id": "comfy"}
    assert len(contract["allowed_implementations"]) == 1
    assert contract["allowed_implementations"][0]["workflow_version"] == "1.7.0"
    assert restored.extra_metadata["accepted_warnings"] == njr.extra_metadata["accepted_warnings"]
    assert restored.extra_metadata["accepted_warnings"]
    assert njr.to_dict() == before
    with pytest.raises(TypeError):
        njr.stages[0].extra["video_execution"][CONTRACT_KEY]["intent"]["seed"] = 1


def test_replay_mints_identity_and_lineage_without_refreezing(stack, monkeypatch):
    njr, _ = _queue(stack)
    monkeypatch.setattr(
        "src.video.video_workflow_njr_builder.secrets.randbelow",
        lambda _n: pytest.fail("replay drew randomness"),
    )
    replay = compile_replay_intent(ReplayIntent(njr), id_fn=lambda: "replayed-video")
    assert replay.job_id != njr.job_id
    assert replay.source.parent_job_id == njr.job_id
    assert replay.source.kind.value == "history_replay"
    assert replay.workload == njr.workload and replay.stages == njr.stages
    assert replay.extra_metadata["accepted_warnings"] == njr.extra_metadata["accepted_warnings"]
    stack[1].submit_njrs([replay])
    assert _resolve(replay).stage_config["seed"] == 1219


def test_randomness_is_frozen_once(stack, monkeypatch):
    draws = []

    def draw(limit):
        draws.append(limit)
        return 99

    monkeypatch.setattr("src.video.video_workflow_njr_builder.secrets.randbelow", draw)
    controller, _, source = stack
    form = {
        "workflow_id": WF,
        "workflow_version": "1.7.0",
        "prompt": "A boat drifts.",
        "seed": "Random",
        "frame_count": 17,
    }
    builder = controller._njr_builder
    frozen = builder.freeze_inputs(source, form)
    first = builder.build_job(form, frozen).njr
    second = builder.build_job(form, frozen).njr
    assert draws == [2**31]
    assert (
        _stage(first)["video_execution"][CONTRACT_KEY]
        == _stage(second)["video_execution"][CONTRACT_KEY]
    )
    assert _resolve(first).stage_config["seed"] == 99


@pytest.mark.parametrize(
    "field,value",
    [
        ("seed", 2**31),
        ("seed", -1),
        ("fps", 16),
        ("frame_count", 18),
        ("prompt", "different"),
        ("negative_prompt", "different"),
        ("workflow_version", "1.6.0"),
        ("backend_id", "remote"),
        ("finishing", {"loop_mode": "off"}),
        ("operator_controls", {"cfg": 4}),
    ],
)
def test_conflicting_fields_refuse_before_any_repository_write(stack, field, value):
    njr, _ = _queue(stack)
    altered = _changed(njr, lambda d: _both(d, field, value))
    altered = replace(altered, job_id="invalid-new-job")
    with pytest.raises((ValueError, KeyError)):
        stack[1].submit_njrs([altered])
    assert stack[1].job_queue.get_job(altered.job_id) is None
    with pytest.raises((VideoContractError, KeyError)):
        _resolve(altered)


def test_workload_stage_and_source_provenance_mirrors_refuse(stack):
    njr, _ = _queue(stack)

    def stage_only(data):
        data["stages"][0]["extra"]["seed"] = 12

    def prompt_only(data):
        data["workload"]["positive_prompt"] = "contradiction"

    def source_only(data):
        data["provenance"]["metadata"]["video_workflow"]["source_identity"]["original_sha256"] = (
            "0" * 64
        )

    for mutate in (stage_only, prompt_only, source_only):
        with pytest.raises(ValueError, match="Conflicting"):
            stack[1].submit_njrs([replace(_changed(njr, mutate), job_id="invalid")])
        assert stack[1].job_queue.get_job("invalid") is None


@pytest.mark.parametrize("side", ["original", "prepared"])
@pytest.mark.parametrize("change", ["missing", "changed"])
def test_source_bytes_are_rechecked_at_admission_and_resolver(stack, side, change):
    njr, _ = _queue(stack)
    path = Path(_stage(njr)["video_execution"][CONTRACT_KEY]["source"][f"{side}_path"])
    if change == "missing":
        path.unlink()
    else:
        path.write_bytes(b"changed bytes")
    with pytest.raises(ValueError, match="input"):
        stack[1].submit_njrs([replace(njr, job_id="changed-input")])
    with pytest.raises(VideoContractError, match="input"):
        _resolve(njr)


def test_changed_defaults_do_not_reinterpret_an_admitted_job(stack, monkeypatch):
    njr, _ = _queue(stack)
    registry = build_default_workflow_registry()
    spec = registry.get(WF, "1.7.0")
    spec.backend_defaults["default_negative_prompt"] = "future default"
    spec.backend_defaults["frame_count_policy"]["default"] = 81
    monkeypatch.setattr(
        "src.video.video_graph_compatibility.build_default_workflow_registry", lambda: registry
    )
    monkeypatch.setattr(
        "src.video.video_workflow_njr_builder.parse_frame_count",
        lambda *_args: pytest.fail("restore consulted form defaults"),
    )
    restored = normalized_job_from_snapshot({"normalized_job": njr.to_dict()})
    assert _resolve(restored).negative_prompt == "camera shake"


@pytest.mark.parametrize("drift", ["graph", "model"])
def test_registered_implementation_drift_refuses(stack, monkeypatch, drift):
    njr, _ = _queue(stack)
    registry = build_default_workflow_registry()
    spec = registry.get(WF, "1.7.0")
    if drift == "graph":
        spec.backend_defaults["prompt_template"]["9"]["inputs"]["steps"] = 21
    else:
        files = spec.backend_defaults["provenance"]["files"]
        files[next(iter(files))] = "0" * 64
    monkeypatch.setattr(
        "src.video.video_graph_compatibility.build_default_workflow_registry", lambda: registry
    )
    with pytest.raises(ValueError, match="changed"):
        stack[1].submit_njrs([replace(njr, job_id="drift")])
    with pytest.raises(VideoContractError, match="changed"):
        _resolve(njr)


def test_legacy_record_without_extension_is_not_migrated(stack):
    njr, _ = _queue(stack)

    def remove(data):
        for stage in (data["workload"]["config"]["video_workflow"], data["stages"][0]["extra"]):
            del stage["video_execution"][CONTRACT_KEY]

    legacy = replace(_changed(njr, remove), job_id="pre-extension")
    restored = normalized_job_from_snapshot({"normalized_job": legacy.to_dict()})
    stack[1].submit_njrs([restored])
    assert CONTRACT_KEY not in _resolve(restored).stage_config["video_execution"]
    assert restored.to_dict() == legacy.to_dict()


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema", "future.v2"),
        ("target_policy", {"version": 1, "mode": "auto"}),
        ("allowed_implementations", []),
        ("endpoint", "https://example.invalid"),
    ],
)
def test_malformed_or_broadened_contract_fails_closed(stack, field, value):
    njr, _ = _queue(stack)
    request = _resolve(njr)
    request.stage_config["video_execution"][CONTRACT_KEY][field] = value
    with pytest.raises(ValueError):
        require_video_request_contract(request)


@pytest.mark.parametrize("side", ["workload", "stage"])
def test_extension_cannot_be_removed_from_only_one_mirror(stack, side):
    njr, _ = _queue(stack)

    def remove(data):
        stage = (
            data["workload"]["config"]["video_workflow"]
            if side == "workload"
            else data["stages"][0]["extra"]
        )
        del stage["video_execution"][CONTRACT_KEY]

    with pytest.raises(ValueError, match="Conflicting"):
        stack[1].submit_njrs([replace(_changed(njr, remove), job_id="one-sided")])
    assert stack[1].job_queue.get_job("one-sided") is None


@pytest.mark.parametrize("version", ["1.6.0", "1.7.0"])
def test_exact_requested_implementation_and_maximum_admitted_seed(stack, version):
    njr, _ = _queue(stack, workflow_version=version, seed=str(2**31 - 1))
    request = _resolve(njr)
    assert request.workflow_version == version
    assert request.stage_config["video_execution"][CONTRACT_KEY]["intent"]["seed"] == 2**31 - 1


@pytest.mark.parametrize("contract", [None, "invalid", {}])
def test_malformed_restored_contract_refuses_admission(stack, contract):
    njr, _ = _queue(stack)

    def mutate(data):
        for stage in (data["workload"]["config"]["video_workflow"], data["stages"][0]["extra"]):
            stage["video_execution"][CONTRACT_KEY] = contract

    malformed = replace(_changed(njr, mutate), job_id="malformed")
    with pytest.raises(ValueError):
        stack[1].submit_njrs([malformed])
    assert stack[1].job_queue.get_job("malformed") is None
    with pytest.raises(VideoContractError):
        _resolve(malformed)
