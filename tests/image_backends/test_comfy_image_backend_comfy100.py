"""PR-IMG-COMFY-100: the Comfy still-image backend's lease, ownership, probe, dispatch, observation, cancellation,
artifact and release contract, and the canonical ``run_njr`` route. Everything runs against in-memory fakes."""

from __future__ import annotations

import hashlib
import json
import math
import random
import struct
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image

from src.api.http_transport import DispatchOutcomeUnknown
from src.assets import AssetRegistry
from src.assets.compatibility import ModelFamily
from src.controller.runtime_state import CancellationError
from src.image_backends import ImageBackendRegistry, ImageExecutionRequest, comfy_image_readiness
from src.image_backends import comfy_qwen_image_profile as qwen
from src.image_backends.comfy_image_backend import (
    REQUIRED_LAUNCH_FLAGS,
    ComfyImageBackend,
    ComfyImageExecutionError,
    ComfyImageUnavailable,
)
from src.image_backends.comfy_image_graphs import (
    QWEN_IMAGE_20B_FP8_T2I,
    QWEN_IMAGE_20B_FP8_T2I_V11,
    QWEN_IMAGE_20B_FP8_T2I_V12,
    QWEN_IMAGE_21_T2I,
    QWEN_IMAGE_21_TURBO_T2I,
)
from src.image_backends.comfy_image_readiness import (
    ComfyImageResourceError,
    ComfyInstallationStatus,
    check_installation,
)
from src.image_backends.comfy_qwen_image_profile import QWEN_IMAGE_20B_FP8_PROFILE_V1 as ORIGINAL
from src.image_backends.comfy_qwen_image_profile import (
    QWEN_IMAGE_20B_FP8_PROFILE_V2 as ORIGINAL_V2,
)
from src.image_backends.comfy_qwen_image_profile import (
    QWEN_IMAGE_20B_FP8_PROFILE_V3 as ORIGINAL_V3,
)
from src.image_backends.comfy_qwen_image_profile import QWEN_IMAGE_21_PROFILE_V1 as BASE
from src.image_backends.comfy_qwen_image_profile import QWEN_IMAGE_21_TURBO_PROFILE_V1 as TURBO
from src.image_backends.comfy_qwen_image_profile import QWEN_IMAGE_PROFILES, QwenImageProfileError
from src.image_backends.diffusers_ideogram4_profile import IDEOGRAM4_PROFILE_V1
from src.image_backends.forge_klein_profile import KleinProfileError
from src.image_backends.model_policy import resolve_model_policy
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.pipeline_runner import PipelineRunner
from src.services.runtime_transition_service import RuntimeTransitionError, RuntimeTransitionStatus
from src.video.comfy_process_manager import ComfyLaunchFailed, ComfyStartupError
from tests.helpers.comfy_image_fakes import (
    GIB,
    FakeComfyClient,
    FakeManager,
    FakeTransition,
    Pipeline,
    Token,
    object_info,
    system_stats,
)

pytestmark = pytest.mark.usefixtures("isolated_cwd")


def options(profile=BASE) -> dict[str, Any]:
    return {"image": {"backend_id": "comfyui", "model_profile": profile.reference()}}


def make_backend(
    tmp_path: Path,
    client: FakeComfyClient | None = None,
    *,
    manager: FakeManager | None = None,
    transition: FakeTransition | None = None,
    installed: bool = True,
    timeout_after: int = 10_000,
) -> tuple[ComfyImageBackend, FakeComfyClient, FakeManager, FakeTransition]:
    client = client or FakeComfyClient()
    manager = manager or FakeManager()
    transition = transition or FakeTransition()
    status = (
        ComfyInstallationStatus(True, (), {"x": "y"}, sha256_verified=True)
        if installed
        else ComfyInstallationStatus(False, (f"Model missing: {BASE.model_name}",))
    )
    ticks = iter(range(0, timeout_after * 10, 1))
    jobs = tmp_path / "jobs"
    jobs.mkdir(exist_ok=True)
    backend = ComfyImageBackend(
        transition=transition,
        process_manager=manager,
        client_factory=lambda base_url: client,
        installation=lambda profile, **_: status,
        clock=lambda: float(next(ticks)),
        sleep=lambda seconds: None,
        rng=random.Random(5),
        temp_root=str(jobs),
        poll_seconds=0,
    )
    return backend, client, manager, transition


def request(tmp_path: Path, profile=BASE, **changes: Any) -> ImageExecutionRequest:
    values: dict[str, Any] = {
        "backend_id": "comfyui",
        "stage_name": "txt2img",
        "stage_config": {"model": profile.model_name, "steps": profile.steps},
        "output_dir": tmp_path / "run" / "txt2img",
        "image_name": "txt2img_p01",
        "prompt": "A paper lantern floating on a lake.",
        "selected_model": profile.model_name,
        "steps": profile.steps,
        "cfg_scale": 1.0,
        "width": 1200,
        "height": 896,
        "seed": 1234,
        "image_count": 1,
        "job_id": "job-q1",
        "backend_options": options(profile),
        "cancel_token": Token(),
    }
    values.update(changes)
    return ImageExecutionRequest(**values)


@pytest.mark.parametrize("profile", [BASE, TURBO])
def test_successful_job_dispatches_once_and_publishes_one_provenanced_png(
    tmp_path: Path, profile
) -> None:
    backend, client, manager, transition = make_backend(tmp_path)
    pipeline = Pipeline()

    result = backend.execute(pipeline, request(tmp_path, profile))

    assert result is not None and transition.targets == ["comfy"]
    assert (
        manager.required == [REQUIRED_LAUNCH_FLAGS] and manager.stops == 1 and not manager.running
    )
    assert len(client.payloads) == 1
    payload = client.payloads[0]
    graph = QWEN_IMAGE_21_T2I if profile is BASE else QWEN_IMAGE_21_TURBO_T2I
    assert payload["extra_data"] == {"backend_id": "comfyui", **graph.reference()}
    assert payload["prompt"]["1"]["inputs"]["unet_name"] == profile.model_name
    assert payload["prompt"]["9"]["inputs"]["filename_prefix"] == "stablenew/job-q1/txt2img_p01"
    target = Path(result.primary_path or "")
    assert target.parent == tmp_path / "run" / "txt2img" and target.name == "txt2img_p01.png"
    with Image.open(target) as image:
        assert image.size == (1200, 896)
        assert image.info  # StableNew's embedded metadata contract
    manifest = json.loads(Path(result.manifest_path or "").read_text(encoding="utf-8"))
    assert (
        manifest["image_backend_id"] == "comfyui"
        and manifest["model_profile"] == profile.reference()
    )
    assert manifest["seed"] == 1234 and manifest["config"]["steps"] == profile.steps
    assert manifest["model_identity"]["files"][profile.model_name] == profile.diffusion_model.sha256
    qwen = manifest["qwen_image"]
    assert qwen["graph"] == graph.reference() and qwen["prompt_id"] == client.prompt_id
    assert qwen["actual_runtime"]["comfyui_version"] == "0.38.0"
    assert (
        qwen["floors"]["vram_free_bytes"] == 11 * GIB
        and qwen["installation"]["sha256_verified"] is True
    )
    assert len(qwen["submitted_graph_sha256"]) == 64 and "non-commercial" in qwen["licence"]
    assert result.backend_metadata["runtime_release"] == {
        "policy": "release_owned_runtime_after_job", "ownership": "owned", "pid": 4321, "released": True,
    }  # fmt: skip
    assert result.artifact["primary_path"] == str(target)
    assert not list((tmp_path / "jobs").iterdir())  # the job's download folder is removed


def test_a_random_seed_is_resolved_before_dispatch_and_recorded(tmp_path: Path) -> None:
    backend, client, *_ = make_backend(tmp_path)
    result = backend.execute(Pipeline(), request(tmp_path, seed=-1))
    sent = client.payloads[0]["prompt"]["7"]["inputs"]["seed"]
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert 0 <= sent < 2**32 and manifest["seed"] == sent and manifest["requested_seed"] == -1


@pytest.mark.parametrize(
    ("changes", "fragment"),
    [
        ({"stage_name": "img2img"}, "only txt2img"),
        ({"negative_prompt": "blurry"}, "negative prompt"),
        ({"input_image_path": Path("x.png")}, "no input image"),
        ({"width": 1024, "height": 768}, "supported sizes"),
        ({"steps": 30}, "steps 30"),
        ({"cfg_scale": 7.0}, "cfg_scale"),
        ({"image_count": 2}, "one image per job"),
        ({"prompt": "  "}, "needs a prompt"),
        ({"selected_model": "sdxl.safetensors"}, "exact model selection"),
        ({"backend_options": {"image": {"backend_id": "comfyui"}}}, "ordinary checkpoint"),
        ({"backend_options": {"image": {"backend_id": "comfyui", "model_profile": IDEOGRAM4_PROFILE_V1.reference()}}},
         "requires the 'diffusers' backend"),
    ],
)  # fmt: skip
def test_out_of_envelope_requests_are_refused_before_any_lease_or_runtime(
    tmp_path: Path, changes: dict[str, Any], fragment: str
) -> None:
    backend, client, manager, transition = make_backend(tmp_path)
    with pytest.raises(QwenImageProfileError, match=fragment):
        backend.execute(Pipeline(), request(tmp_path, **changes))
    assert transition.targets == [] and manager.required == [] and client.payloads == []


def test_missing_weights_refuse_before_the_lease(tmp_path: Path) -> None:
    backend, client, manager, transition = make_backend(tmp_path, installed=False)
    with pytest.raises(ComfyImageUnavailable, match="not installed: Model missing"):
        backend.execute(Pipeline(), request(tmp_path))
    assert transition.targets == [] and manager.required == []


def test_an_external_webui_occupant_refuses_before_comfy_starts(tmp_path: Path) -> None:
    backend, client, manager, _ = make_backend(
        tmp_path, transition=FakeTransition(RuntimeTransitionStatus.ACTION_REQUIRED)
    )
    with pytest.raises(RuntimeTransitionError):
        backend.execute(Pipeline(), request(tmp_path))
    assert manager.required == [] and client.payloads == [] and manager.stops == 0


def test_an_external_comfy_is_never_adopted_or_stopped(tmp_path: Path) -> None:
    backend, client, manager, _ = make_backend(tmp_path, manager=FakeManager(external=True))
    with pytest.raises(ComfyStartupError, match="refusing to adopt"):
        backend.execute(Pipeline(), request(tmp_path))
    assert client.payloads == [] and manager.stops == 0


def test_autostart_off_refuses_and_an_unhealthy_start_is_released(tmp_path: Path) -> None:
    backend, client, manager, _ = make_backend(tmp_path, manager=FakeManager(autostart=False))
    with pytest.raises(ComfyStartupError, match="automatic ComfyUI start is off"):
        backend.execute(Pipeline(), request(tmp_path))
    backend, client, manager, _ = make_backend(tmp_path, manager=FakeManager(healthy=False))
    # Typed as a failed launch, so the queue gives the job its one return, as for a clip.
    with pytest.raises(ComfyLaunchFailed, match="did not become healthy"):
        backend.execute(Pipeline(), request(tmp_path))
    assert client.payloads == []


@pytest.mark.parametrize(
    ("client", "error", "fragment"),
    [
        (
            FakeComfyClient(info=object_info(missing_class="QwenImage21Cache")),
            ComfyImageUnavailable,
            "QwenImage21Cache",
        ),
        (
            FakeComfyClient(info=object_info(drop_file=BASE.model_name)),
            ComfyImageUnavailable,
            "UNETLoader.unet_name",
        ),
        (
            FakeComfyClient(stats={"system": {}, "devices": []}),
            ComfyImageResourceError,
            "did not report",
        ),
    ],
)
def test_probe_and_floor_failures_queue_nothing_and_release_the_owned_runtime(
    tmp_path: Path, client: FakeComfyClient, error: type[Exception], fragment: str
) -> None:
    backend, client, manager, _ = make_backend(tmp_path, client)
    with pytest.raises(error, match=fragment):
        backend.execute(Pipeline(), request(tmp_path))
    assert client.payloads == [] and manager.stops == 1 and not manager.running


@pytest.mark.parametrize(
    ("stats", "fragment"),
    [
        (system_stats(vram_free=3 * GIB), "Low GPU memory"),
        (system_stats(ram_free=2 * GIB), "Low host RAM"),
    ],
)
def test_low_memory_is_warned_about_recorded_and_the_job_runs(
    tmp_path: Path, stats: dict, fragment: str
) -> None:
    backend, client, manager, _ = make_backend(tmp_path, FakeComfyClient(stats=stats))
    pipeline = Pipeline()
    result = backend.execute(pipeline, request(tmp_path))
    assert result is not None and len(client.payloads) == 1  # warn, don't block (owner, 2026-11-28)
    manifest = json.loads(Path(result.manifest_path or "").read_text(encoding="utf-8"))
    [warning] = manifest["qwen_image"]["floors"]["warnings"]
    assert warning.startswith(fragment) and "The job runs anyway" in warning
    assert any(warning in str(status.get("stage_detail")) for status in pipeline.statuses)


def test_a_real_out_of_memory_failure_after_the_warning_names_it(tmp_path: Path) -> None:
    def failed(prompt_id: str) -> dict:
        error = {
            "exception_type": "torch.OutOfMemoryError",
            "exception_message": "CUDA out of memory",
        }
        status = {
            "status_str": "error",
            "completed": True,
            "messages": [["execution_error", error]],
        }
        return {prompt_id: {"outputs": {}, "status": status}}

    client = FakeComfyClient(stats=system_stats(vram_free=3 * GIB), history=[failed])
    backend, client, manager, _ = make_backend(tmp_path, client)
    with pytest.raises(ComfyImageExecutionError) as caught:
        backend.execute(Pipeline(), request(tmp_path))
    message = str(caught.value)
    assert len(client.payloads) == 1 and "CUDA out of memory" in message
    assert "Before it ran, StableNew had warned: Low GPU memory" in message
    assert caught.value.code == "execution_error" and manager.stops == 1


def test_an_ambiguous_dispatch_is_never_replayed(tmp_path: Path) -> None:
    ambiguous = DispatchOutcomeUnknown(
        "POST /prompt: connection reset", method="POST", path="/prompt"
    )
    backend, client, manager, _ = make_backend(tmp_path, FakeComfyClient(queue_error=ambiguous))
    with pytest.raises(DispatchOutcomeUnknown):
        backend.execute(Pipeline(), request(tmp_path))
    assert len(client.payloads) == 1 and client.history_calls == 0 and manager.stops == 1


def test_a_missing_prompt_id_fails_without_polling(tmp_path: Path) -> None:
    backend, client, *_ = make_backend(tmp_path, FakeComfyClient(echo_prompt_id=False))
    with pytest.raises(ComfyImageExecutionError, match="no prompt id"):
        backend.execute(Pipeline(), request(tmp_path))
    assert client.history_calls == 0


def test_comfy_execution_errors_keep_their_detail(tmp_path: Path) -> None:
    failed = {
        "status": {
            "status_str": "error",
            "completed": False,
            "messages": [
                [
                    "execution_error",
                    {
                        "exception_type": "torch.OutOfMemoryError",
                        "exception_message": "CUDA out of memory",
                    },
                ]
            ],
        }
    }
    client = FakeComfyClient(history=[lambda pid: {pid: failed}])  # fmt: skip
    backend, client, manager, _ = make_backend(tmp_path, client)
    with pytest.raises(ComfyImageExecutionError, match="CUDA out of memory") as caught:
        backend.execute(Pipeline(), request(tmp_path))
    assert (
        caught.value.code == "execution_error" and manager.stops == 1 and len(client.payloads) == 1
    )


def test_liveness_is_reported_while_the_prompt_runs_without_inventing_progress(
    tmp_path: Path,
) -> None:
    running = {"status": {"status_str": "running", "completed": False}}
    done = FakeComfyClient().get_history  # default completion behaviour
    client = FakeComfyClient(
        history=[lambda pid: {}, lambda pid: {pid: running}, lambda pid: done(pid)]
    )
    backend, client, *_ = make_backend(tmp_path, client)
    pipeline = Pipeline()
    backend.execute(pipeline, request(tmp_path))
    assert pipeline.statuses and all("executing" in s["stage_detail"] for s in pipeline.statuses)
    assert all("progress" not in s and s["job_id"] == "job-q1" for s in pipeline.statuses)


def test_timeout_stops_this_prompt_and_fails(tmp_path: Path) -> None:
    client = FakeComfyClient(history=[lambda pid: {}], queue_state="running")
    backend, client, manager, _ = make_backend(tmp_path, client, timeout_after=100)
    with pytest.raises(ComfyImageExecutionError, match="took longer") as caught:
        backend.execute(Pipeline(), request(tmp_path))
    assert (
        caught.value.code == "timeout"
        and client.interrupted == [client.prompt_id]
        and manager.stops == 1
    )


def _unanswered_poll(_prompt_id: str) -> dict:
    raise DispatchOutcomeUnknown("GET /history: no response before the read timeout", method="GET")


def test_a_status_poll_that_times_out_twice_is_retried_and_the_job_completes(
    tmp_path: Path,
) -> None:
    done = FakeComfyClient().get_history  # default completion behaviour
    client = FakeComfyClient(history=[_unanswered_poll, _unanswered_poll, lambda pid: done(pid)])
    backend, client, manager, _ = make_backend(tmp_path, client)
    result = backend.execute(Pipeline(), request(tmp_path))
    assert result is not None and client.history_calls == 3 and len(client.payloads) == 1


def test_a_status_poll_that_never_answers_fails_at_half_the_history_timeout(tmp_path: Path) -> None:
    client = FakeComfyClient(history=[_unanswered_poll], queue_state="running")
    backend, client, manager, _ = make_backend(tmp_path, client, timeout_after=100)
    with pytest.raises(ComfyImageExecutionError, match="said nothing at all for 45") as caught:
        backend.execute(Pipeline(), request(tmp_path))
    assert caught.value.code == "timeout"
    assert client.history_calls > 2 and client.interrupted == [client.prompt_id]


class _CrashableManager(FakeManager):
    """Like the real manager, it still owns the launch session's process after that process exits."""

    crashed = False

    @property
    def owns_process(self) -> bool:
        return self.running or self.crashed


def test_the_owned_comfy_exiting_during_a_poll_fails_the_job_at_once(tmp_path: Path) -> None:
    manager = _CrashableManager()

    def exited(_prompt_id: str) -> dict:
        manager.running, manager.crashed = (
            False,
            True,
        )  # the owned process died; the poll got no answer
        return _unanswered_poll(_prompt_id)

    client = FakeComfyClient(history=[exited])
    backend, client, manager, _ = make_backend(tmp_path, client, manager=manager)
    with pytest.raises(ComfyImageExecutionError, match="ComfyUI exited") as caught:
        backend.execute(Pipeline(), request(tmp_path))
    assert caught.value.code == "runtime_exited" and client.history_calls == 1


@pytest.mark.parametrize(
    ("state", "interrupted", "deleted"), [("running", 1, 0), ("pending", 0, 1), (None, 0, 0)]
)
def test_cancellation_stops_only_this_prompt(
    tmp_path: Path, state, interrupted: int, deleted: int
) -> None:
    client = FakeComfyClient(history=[lambda pid: {}], queue_state=state)
    backend, client, manager, _ = make_backend(tmp_path, client)
    token = Token(
        after_polls=2
    )  # passes the pre-start and pre-dispatch checks, then cancels inside the wait
    with pytest.raises(CancellationError):
        backend.execute(Pipeline(), request(tmp_path, cancel_token=token))
    assert len(client.interrupted) == interrupted and len(client.deleted) == deleted
    if interrupted:
        assert client.interrupted == [client.prompt_id]
    assert manager.stops == 1 and len(client.payloads) == 1


def test_cancellation_before_start_touches_nothing(tmp_path: Path) -> None:
    backend, client, manager, transition = make_backend(tmp_path)
    with pytest.raises(CancellationError):
        backend.execute(Pipeline(), request(tmp_path, cancel_token=Token(cancelled=True)))
    assert transition.targets == [] and manager.required == [] and client.payloads == []


@pytest.mark.parametrize(
    ("client", "code"),
    [
        (FakeComfyClient(output_count=0), "wrong_output_count"),
        (FakeComfyClient(output_count=2), "wrong_output_count"),
        (FakeComfyClient(image_size=(1024, 1024)), "wrong_output_size"),
    ],
)
def test_wrong_outputs_fail_and_publish_nothing(
    tmp_path: Path, client: FakeComfyClient, code: str
) -> None:
    backend, client, manager, _ = make_backend(tmp_path, client)
    with pytest.raises(ComfyImageExecutionError) as caught:
        backend.execute(Pipeline(), request(tmp_path))
    assert caught.value.code == code and manager.stops == 1
    assert not (tmp_path / "run" / "txt2img").exists() or not list(
        (tmp_path / "run" / "txt2img").glob("*.png")
    )


def test_registry_rejects_extra_stages_and_the_backend_rejects_foreign_njr_intent(
    tmp_path: Path,
) -> None:
    backend, *_ = make_backend(tmp_path)
    registry = ImageBackendRegistry()
    registry.register(backend)
    with pytest.raises(ValueError, match="does not support stage chain: adetailer"):
        registry.validate_stage_chain("comfyui", ["txt2img", "adetailer"])
    njr = Mock(base_model="sdxl.safetensors", backend_options={"image": {"backend_id": "comfyui"}})
    # PR-IMG-COMFY-381: an ordinary checkpoint now takes the SDXL path, which admits only registry-classified SDXL.
    with pytest.raises(KleinProfileError, match="not a registry-classified SDXL checkpoint"):
        backend.validate_njr_intent(njr, ["txt2img"])


class _NoWebUIPipeline:
    def __init__(self) -> None:
        self.client = None

    def _begin_run_metrics(self) -> None:
        return None

    def get_run_efficiency_metrics(self, _variant_count: int) -> dict[str, object]:
        return {}


@pytest.mark.parametrize("profile", QWEN_IMAGE_PROFILES, ids=lambda p: p.profile_id)
def test_canonical_run_njr_dispatches_to_comfy_without_any_webui_call(
    tmp_path: Path, profile
) -> None:
    config = {
        "model": profile.model_name,
        "prompt": "A ceramic teapot on a wooden table.",
        "seed": 5,
        "width": 1024,
        "height": 1024,
        "negative_prompt": "",
        "prompt_optimizer": {"enabled": False},
    }
    record = JobBuilderV2(time_fn=lambda: 1, id_fn=lambda: "qwen-e2e").build_jobs(
        base_config=config
    )[0]
    assert record.backend_options["image"] == {
        "backend_id": "comfyui",
        "model_profile": profile.reference(),
    }

    backend, client, manager, _ = make_backend(tmp_path)
    registry = ImageBackendRegistry()
    registry.register(backend)
    webui = Mock()
    runner = PipelineRunner(
        webui, Mock(), runs_base_dir=str(tmp_path / "runs"), image_backend_registry=registry
    )
    runner._pipeline = _NoWebUIPipeline()

    result = runner.run_njr(record)

    assert result.success is True, result.error
    assert result.metadata["image_backend_id"] == "comfyui"
    assert len(client.payloads) == 1 and Path(result.output_paths[0]).is_file()
    assert client.payloads[0]["prompt"]["7"]["inputs"].get("seed", client.payloads[0]["prompt"]["7"]["inputs"].get(
        "noise_seed")) == 5  # fmt: skip
    assert webui.method_calls == [] and runner._pipeline.client is None
    assert manager.stops == 1


def _write_original_fp8(root: Path) -> Path:
    shapes = {
        "img_in.weight": [3072, 64],
        "txt_in.weight": [3072, 3584],
        "txt_norm.weight": [3584],
        "transformer_blocks.0.attn.add_q_proj.weight": [1],
        **{f"transformer_blocks.{index}.fixture": [1] for index in range(60)},
    }
    descriptors = {}
    offset = 0
    for name, shape in shapes.items():
        end = offset + math.prod(shape)
        descriptors[name] = {"shape": shape, "dtype": "F8_E4M3", "data_offsets": [offset, end]}
        offset = end
    header = json.dumps(descriptors).encode()
    root.mkdir(parents=True)
    path = root / "renamed-original.safetensors"
    path.write_bytes(struct.pack("<Q", len(header)) + header + bytes(offset))
    return path


def _structural_qwen_runner(tmp_path, monkeypatch, *, config_extra=None):
    """A real runner on a fake Comfy with the renamed original 20B file; returns what a test needs to run jobs."""

    folders = {name: [tmp_path / name] for name in ("diffusion_models", "text_encoders", "vae")}
    checkpoint = _write_original_fp8(folders["diffusion_models"][0])
    registry = AssetRegistry(tmp_path, cache_path=tmp_path / "registry.json")
    compatibility = registry.inspect_checkpoint(checkpoint).compatibility
    assert compatibility.family is ModelFamily.QWEN_IMAGE
    policy = resolve_model_policy(checkpoint.name, family_lookup=lambda _: compatibility)
    assert (
        policy.profile_ref == qwen.LATEST_QWEN_IMAGE_20B_FP8_PROFILE.reference()
    )  # fresh work: latest
    assert policy.required_backend == "comfyui"

    monkeypatch.setattr(qwen, "_structural_lookup", lambda name: name == checkpoint.name)
    monkeypatch.setattr(comfy_image_readiness, "comfy_model_folders", lambda *_: folders)
    config = {
        "model": checkpoint.name,
        "prompt": "A ceramic teapot.",
        "negative_prompt": "blurry",  # cfg 4 samples the negative branch
        "seed": 5,
        "width": 1024,
        "height": 1024,
        **(config_extra or {}),
    }
    with pytest.raises(QwenImageProfileError, match="needs the Qwen2.5-VL-7B text encoder"):
        JobBuilderV2().build_jobs(base_config=config)

    def small_asset(asset, content):
        directory = folders[asset.folder][0]
        directory.mkdir()
        (directory / asset.filename).write_bytes(content)
        return replace(asset, size=len(content), sha256=hashlib.sha256(content).hexdigest())

    test_profile = replace(
        ORIGINAL,
        text_encoder=small_asset(ORIGINAL.text_encoder, b"encoder"),
        vae=small_asset(ORIGINAL.vae, b"vae"),
    )
    monkeypatch.setattr(
        comfy_image_readiness,
        "check_installation",
        lambda profile, **kwargs: check_installation(test_profile, **kwargs),
    )
    info = object_info()
    info.update(
        {
            name: {"input": {"required": {}}}
            for name in QWEN_IMAGE_20B_FP8_T2I.required_node_classes
            if name not in info
        }
    )
    info["UNETLoader"]["input"]["required"] = {
        "unet_name": [[checkpoint.name]],
        "weight_dtype": [["fp8_e4m3fn"]],
    }
    info["CLIPLoader"]["input"]["required"]["clip_name"] = [[ORIGINAL.text_encoder.filename]]
    info["VAELoader"]["input"]["required"]["vae_name"] = [[ORIGINAL.vae.filename]]
    client = FakeComfyClient(info=info, stats=system_stats(ram_free=29 * GIB))
    manager = FakeManager()
    backend = ComfyImageBackend(
        transition=FakeTransition(),
        process_manager=manager,
        client_factory=lambda _: client,
        installation=lambda _, **options: check_installation(
            test_profile, model_name=checkpoint.name, verify_sha256=True, **options
        ),
        temp_root=str(tmp_path),
    )
    image_registry = ImageBackendRegistry()
    image_registry.register(backend)
    runner = PipelineRunner(
        Mock(), Mock(), runs_base_dir=str(tmp_path / "runs"), image_backend_registry=image_registry
    )
    runner._pipeline = _NoWebUIPipeline()
    return checkpoint, config, runner, client, manager


def test_structural_qwen_v1_replay_and_runner_use_the_selected_file(tmp_path, monkeypatch):
    """A job that froze v1 (stored before v2) keeps its sizes, fixed steps and negative prompt."""

    checkpoint, config, runner, client, manager = _structural_qwen_runner(tmp_path, monkeypatch)
    record = JobBuilderV2().build_jobs(
        base_config={**config, "backend_options": options(ORIGINAL)}
    )[0]
    assert (
        record.base_model == checkpoint.name
        and record.backend_options["image"] == options(ORIGINAL)["image"]
    )
    result = runner.run_njr(record)
    assert result.success, result.error
    assert len(client.payloads) == 1 and manager.stops == 1
    payload = client.payloads[0]
    assert payload["extra_data"]["version"] == "1.0.0"
    assert payload["extra_data"]["template_sha256"] == QWEN_IMAGE_20B_FP8_T2I.template_sha256
    graph = payload["prompt"]
    assert graph["1"]["inputs"] == {"unet_name": checkpoint.name, "weight_dtype": "fp8_e4m3fn"}
    assert graph["7"]["inputs"]["steps"] == 20 and graph["7"]["inputs"]["cfg"] == 4.0
    assert record.negative_prompt == "blurry"
    assert graph["7"]["inputs"]["negative"] == ["10", 0]
    assert graph["10"]["inputs"]["text"] == "blurry"
    manifest = next(Path(result.output_paths[0]).parent.glob("manifests/*.json"))
    identity = json.loads(manifest.read_text(encoding="utf-8"))["model_identity"]
    assert identity["files"][checkpoint.name] == hashlib.sha256(checkpoint.read_bytes()).hexdigest()
    # v1 still refuses the card's own sizes (LIM-QWEN: a new version admits them, this one is untouched).
    with pytest.raises(QwenImageProfileError, match="1328"):
        JobBuilderV2().build_jobs(
            base_config={
                **config,
                "backend_options": options(ORIGINAL),
                "width": 1328,
                "height": 1328,
            }
        )


@pytest.mark.parametrize(
    ("width", "height"),
    [(1328, 1328), (928, 1664), (1664, 928), (1472, 1136), (1136, 1472)],
)
def test_structural_qwen_v3_replay_sends_card_sizes_steps_and_negative(
    tmp_path, monkeypatch, width, height
):
    """The payload the runner sends (not only admission): size, chosen steps and negative text reach the graph."""

    checkpoint, config, runner, client, manager = _structural_qwen_runner(
        tmp_path, monkeypatch, config_extra={"width": width, "height": height, "steps": 32}
    )
    record = JobBuilderV2().build_jobs(
        base_config={**config, "backend_options": options(ORIGINAL_V3)}
    )[0]
    assert record.backend_options["image"] == options(ORIGINAL_V3)["image"]
    assert (record.width, record.height, record.steps) == (width, height, 32)
    result = runner.run_njr(record)
    assert result.success, result.error
    payload = client.payloads[0]
    assert payload["extra_data"]["version"] == "1.2.0"
    assert payload["extra_data"]["template_sha256"] == QWEN_IMAGE_20B_FP8_T2I_V12.template_sha256
    graph = payload["prompt"]
    assert graph["6"]["inputs"] == {"width": width, "height": height, "batch_size": 1}
    assert graph["7"]["inputs"]["steps"] == 32 and graph["7"]["inputs"]["cfg"] == 4.0
    assert (
        graph["7"]["inputs"]["negative"] == ["10", 0] and graph["10"]["inputs"]["text"] == "blurry"
    )
    manifest = next(Path(result.output_paths[0]).parent.glob("manifests/*.json"))
    recorded = json.loads(manifest.read_text(encoding="utf-8"))
    assert recorded["qwen_image"]["steps"] == 32 and recorded["config"]["steps"] == 32
    assert recorded["model_profile"] == ORIGINAL_V3.reference()


def test_structural_qwen_v2_replay_keeps_its_graph_and_refuses_the_four_three_sizes(
    tmp_path, monkeypatch
):
    """A job that froze v2 (stored before the 4:3 sizes) runs graph 1.1.0 and still refuses 1472x1136."""

    checkpoint, config, runner, client, manager = _structural_qwen_runner(
        tmp_path, monkeypatch, config_extra={"width": 1328, "height": 1328, "steps": 32}
    )
    record = JobBuilderV2().build_jobs(
        base_config={**config, "backend_options": options(ORIGINAL_V2)}
    )[0]
    assert record.backend_options["image"] == options(ORIGINAL_V2)["image"]
    result = runner.run_njr(record)
    assert result.success, result.error
    payload = client.payloads[0]
    assert payload["extra_data"]["version"] == "1.1.0"
    assert payload["extra_data"]["template_sha256"] == QWEN_IMAGE_20B_FP8_T2I_V11.template_sha256
    assert payload["prompt"]["6"]["inputs"]["width"] == 1328
    with pytest.raises(QwenImageProfileError, match="1472"):
        JobBuilderV2().build_jobs(
            base_config={
                **config,
                "backend_options": options(ORIGINAL_V2),
                "width": 1472,
                "height": 1136,
            }
        )


def test_structural_qwen_v2_same_seed_pair_differs_only_in_the_negative(tmp_path, monkeypatch):
    checkpoint, config, runner, client, manager = _structural_qwen_runner(
        tmp_path, monkeypatch, config_extra={"width": 928, "height": 1664, "steps": 30}
    )
    with_negative = JobBuilderV2().build_jobs(base_config=config)[0]
    without = JobBuilderV2().build_jobs(base_config={**config, "negative_prompt": ""})[0]
    assert (with_negative.seed, without.seed) == (5, 5)
    for record in (with_negative, without):
        result = runner.run_njr(record)
        assert result.success, result.error
    first, second = (p["prompt"] for p in client.payloads)
    for graph in (first, second):  # the per-job output folder is the only other difference
        graph["9"]["inputs"]["filename_prefix"] = ""
    assert first["10"]["inputs"]["text"] == "blurry" and second["10"]["inputs"]["text"] == ""
    first["10"]["inputs"]["text"] = second["10"]["inputs"]["text"] = ""
    assert first == second


def test_the_registered_comfy_owner_wins_and_construction_stays_in_the_video_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import src.video.comfy_process_manager as manager_module
    import src.video.comfy_workflow_backend as video_backend

    remembered, live, constructed = FakeManager(), FakeManager(), FakeManager()
    built: list[str] = []
    monkeypatch.setattr(manager_module, "get_global_comfy_process_manager", lambda: None)
    monkeypatch.setattr(
        video_backend, "shared_comfy_process_manager", lambda: built.append("x") or constructed
    )
    backend = ComfyImageBackend(transition=FakeTransition())
    assert backend._resolve_process_manager() is constructed and built == ["x"]
    backend._process_manager = remembered
    assert backend._resolve_process_manager() is remembered and built == ["x"]
    # Another feature (video) holds the live owner: use it rather than launching a second manager on its port.
    monkeypatch.setattr(manager_module, "get_global_comfy_process_manager", lambda: live)
    assert backend._resolve_process_manager() is live
    monkeypatch.setattr(video_backend, "shared_comfy_process_manager", lambda: None)
    monkeypatch.setattr(manager_module, "get_global_comfy_process_manager", lambda: None)
    with pytest.raises(ComfyImageUnavailable, match="launch configuration"):
        ComfyImageBackend(transition=FakeTransition())._resolve_process_manager()


def test_shared_comfy_process_manager_reuses_the_global_owner_or_builds_from_the_default_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import src.video.comfy_workflow_backend as video_backend

    owner = object()
    monkeypatch.setattr(video_backend, "get_global_comfy_process_manager", lambda: owner)
    assert video_backend.shared_comfy_process_manager() is owner
    monkeypatch.setattr(video_backend, "get_global_comfy_process_manager", lambda: None)
    monkeypatch.setattr(video_backend, "build_default_comfy_process_config", lambda: None)
    assert video_backend.shared_comfy_process_manager() is None
    monkeypatch.setattr(video_backend, "build_default_comfy_process_config", lambda: "config")
    monkeypatch.setattr(video_backend, "ComfyProcessManager", lambda config: ("manager", config))
    assert video_backend.shared_comfy_process_manager() == ("manager", "config")
