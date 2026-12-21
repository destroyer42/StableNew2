"""KLEIN-COMFY-1: the FLUX.2 Klein 4B FP8 Comfy profile, its frozen graph, routing and backend leg.

Everything runs against in-memory fakes: no model, no ComfyUI, no GPU."""

from __future__ import annotations

import random
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.image_backends import ImageExecutionRequest, model_backend_routing
from src.image_backends.comfy_image_backend import ComfyImageBackend, ComfyImageUnavailable
from src.image_backends.comfy_image_readiness import ComfyInstallationStatus
from src.image_backends.comfy_klein_graphs import (
    KLEIN_COMFY_T2I,
    SAVE_NODE_ID,
    T2I_NODE_CLASSES,
    build_t2i_graph,
    check_klein_comfy_installation,
    template_sha256,
)
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_MODEL_NAME,
    KleinComfyProfileError,
    klein_comfy_profile_for_model,
    klein_comfy_profile_for_reference,
    resolve_klein_comfy_plan,
    validate_klein_comfy_config,
    validate_klein_comfy_njr,
)
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_PROFILE_V1 as P,
)
from src.image_backends.exact_model_profile import (
    model_profile_for_model,
    resolve_model_profile,
    validate_profile_njr,
)
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V1, is_klein_transformer_name
from src.image_backends.model_policy import resolve_model_policy
from tests.helpers.comfy_image_fakes import (
    FakeComfyClient,
    FakeManager,
    FakeTransition,
    Pipeline,
    Token,
    system_stats,
)

pytestmark = pytest.mark.usefixtures("isolated_cwd")


def options() -> dict[str, Any]:
    return {"image": {"backend_id": "comfyui", "model_profile": P.reference()}}


def object_info(*, missing_class: str = "", drop_scheduler: bool = False) -> dict[str, Any]:
    info: dict[str, Any] = {
        name: {"input": {"required": {}}} for name in T2I_NODE_CLASSES if name != missing_class
    }
    info["UNETLoader"]["input"]["required"] = {"unet_name": [[P.diffusion_model.filename]]}
    info["CLIPLoader"]["input"]["required"] = {
        "clip_name": [[P.text_encoder.filename]],
        "type": [["qwen_image", "flux2"]],
    }
    info["VAELoader"]["input"]["required"] = {"vae_name": [[P.vae.filename]]}
    info["KSamplerSelect"]["input"]["required"] = {"sampler_name": [["euler", "heun"]]}
    info["BasicScheduler"]["input"]["required"] = {
        "scheduler": [[] if drop_scheduler else ["simple", "beta"]]
    }
    return info


def make_backend(tmp_path: Path, client: FakeComfyClient, *, installed: bool = True):
    ticks = iter(range(0, 1_000_000))
    jobs = tmp_path / "jobs"
    jobs.mkdir(exist_ok=True)
    status = (
        ComfyInstallationStatus(True, (), {"x": "y"}, sha256_verified=True)
        if installed
        else ComfyInstallationStatus(False, (f"Model missing: {P.diffusion_model.filename}",))
    )
    manager = FakeManager()
    backend = ComfyImageBackend(
        transition=FakeTransition(),
        process_manager=manager,
        client_factory=lambda base_url: client,
        installation=lambda profile: status,
        clock=lambda: float(next(ticks)),
        sleep=lambda seconds: None,
        rng=random.Random(5),
        temp_root=str(jobs),
        poll_seconds=0,
    )
    return backend, manager


def request(tmp_path: Path, **changes: Any) -> ImageExecutionRequest:
    values: dict[str, Any] = {
        "backend_id": "comfyui",
        "stage_name": "txt2img",
        "stage_config": {"model": P.model_name, "steps": P.steps},
        "output_dir": tmp_path / "run" / "txt2img",
        "image_name": "txt2img_p01",
        "prompt": "A paper lantern floating on a lake.",
        "selected_model": P.model_name,
        "steps": P.steps,
        "width": 1024,
        "height": 1024,
        "seed": 77,
        "image_count": 1,
        "job_id": "job-klein",
        "backend_options": options(),
        "cancel_token": Token(),
    }
    values.update(changes)
    return ImageExecutionRequest(**values)


# -- profile: the recipe is Forge's, locked -----------------------------------------------------------------------


def test_profile_is_forges_files_and_locked_recipe() -> None:
    forge = KLEIN_PROFILE_V1
    assert (P.steps, P.cfg_scale) == (4, 1.0) == (forge.steps, forge.cfg_scale)
    assert (P.sampler, P.scheduler) == ("euler", "beta")
    assert (P.sampler, P.scheduler) == (forge.sampler.lower(), forge.scheduler.lower())
    assert P.geometries == forge.geometries == ((768, 1024), (1024, 1024))
    for comfy, theirs in (
        (P.diffusion_model, forge.transformer),
        (P.text_encoder, forge.text_encoder),
        (P.vae, forge.vae),
    ):
        assert (comfy.filename, comfy.size, comfy.sha256) == (
            theirs.filename,
            theirs.size,
            theirs.sha256,
        )
    assert [a.folder for a in P.assets] == ["diffusion_models", "text_encoders", "vae"]
    assert P.modes == ("txt2img",) and P.max_loras == 0 and P.max_images == 1
    assert not P.supports_negative_prompt and not P.selectable_steps


def test_identity_is_distinct_from_forge_and_exact() -> None:
    assert klein_comfy_profile_for_model(KLEIN_COMFY_MODEL_NAME.upper()) is P
    assert klein_comfy_profile_for_model(KLEIN_PROFILE_V1.transformer.filename) is None
    assert not is_klein_transformer_name(KLEIN_COMFY_MODEL_NAME)
    assert klein_comfy_profile_for_model("") is None
    assert klein_comfy_profile_for_model(KLEIN_COMFY_MODEL_NAME + "-x") is None


def test_references_routing_and_policy() -> None:
    assert klein_comfy_profile_for_reference(P.reference()) is P
    assert klein_comfy_profile_for_reference({"id": "other", "version": 1}) is None
    with pytest.raises(KleinComfyProfileError):
        klein_comfy_profile_for_reference({"id": P.profile_id, "version": 2})
    assert model_profile_for_model(P.model_name) == P.reference()
    assert resolve_model_profile(options()) is P
    assert model_backend_routing.required_backend_for_model(P.model_name) == "comfyui"
    # Forge stays Forge: its checkpoint is not routed anywhere else.
    assert (
        model_backend_routing.required_backend_for_model(KLEIN_PROFILE_V1.transformer.filename)
        is None
    )
    policy = resolve_model_policy(P.model_name)
    assert policy.required_backend == "comfyui" and policy.profile_ref == P.reference()
    assert resolve_model_policy(KLEIN_PROFILE_V1.transformer.filename).required_backend != "comfyui"
    assert "Forge stays the default" in policy.note


def test_the_profile_is_offered_only_when_its_files_are_in_place(
    monkeypatch, tmp_path: Path
) -> None:
    assert "_klein_comfy_offers" in [o.__name__ for o in model_backend_routing._OFFERS]
    folders = {"diffusion_models": [tmp_path], "text_encoders": [tmp_path], "vae": [tmp_path]}
    monkeypatch.setattr(
        "src.image_backends.comfy_image_readiness.comfy_model_folders", lambda *a, **k: folders
    )
    assert model_backend_routing._klein_comfy_offers() == ()
    monkeypatch.setattr(
        "src.image_backends.comfy_klein_graphs.check_klein_comfy_installation",
        lambda profile, *, folders: ComfyInstallationStatus(True, ()),
    )
    assert model_backend_routing._klein_comfy_offers() == ((P.display_name, P.model_name),)


# -- graph ----------------------------------------------------------------------------------------------------------


def test_graph_is_the_trial_graph_with_forges_recipe() -> None:
    g = build_t2i_graph(P, prompt="a lamp", width=768, height=1024, seed=9, filename_prefix="p/x")
    assert {n["class_type"] for n in g.values()} == set(T2I_NODE_CLASSES)
    assert g["1"]["inputs"] == {"unet_name": P.diffusion_model.filename, "weight_dtype": "default"}
    assert g["2"]["inputs"]["type"] == "flux2"
    assert g["2"]["inputs"]["clip_name"] == "qwen_3_4b.safetensors"
    assert g["3"]["inputs"]["vae_name"] == "flux2-vae.safetensors"
    assert g["5"]["inputs"]["text"] == "a lamp"
    assert g["6"] == {
        "class_type": "BasicGuider",
        "inputs": {"model": ["1", 0], "conditioning": ["5", 0]},
    }  # CFG 1: no negative branch
    assert g["7"]["inputs"] == {"sampler_name": "euler"}
    assert g["8"]["inputs"] == {"noise_seed": 9}
    assert g["10"]["inputs"] == {
        "model": ["1", 0],
        "scheduler": "beta",
        "steps": 4,
        "denoise": 1.0,
    }
    assert g["11"]["inputs"] == {"width": 768, "height": 1024, "batch_size": 1}
    assert g[SAVE_NODE_ID]["inputs"] == {"images": ["13", 0], "filename_prefix": "p/x"}
    assert not any("negative" in str(n["inputs"]).lower() for n in g.values())


def test_pinned_graph_hash_matches_the_built_graph() -> None:
    assert KLEIN_COMFY_T2I.template_sha256 == template_sha256(P)
    assert KLEIN_COMFY_T2I.reference()["id"] == P.graph_id
    changed = replace(P, steps=5)
    assert template_sha256(changed) != KLEIN_COMFY_T2I.template_sha256


# -- validation -----------------------------------------------------------------------------------------------------


def test_validation_refuses_what_the_envelope_excludes() -> None:
    validate_klein_comfy_config(
        P,
        {
            "width": 1024,
            "height": 1024,
            "steps": 4,
            "cfg_scale": 1.0,
            "sampler_name": "Euler",
            "scheduler": "Beta",
            "vae": "",
        },
    )
    for config, match in (
        ({"steps": 20}, "exactly 4 steps"),
        ({"cfg_scale": 3.5}, "CFG"),
        ({"sampler_name": "dpmpp_2m"}, "sampler"),
        ({"scheduler": "karras"}, "scheduler"),
        ({"vae": "sdxl_vae.safetensors"}, "VAE"),
        ({"width": 1000, "height": 1000}, "sizes"),
        ({"enable_hr": True}, "does not support"),
        ({"adetailer": {"enabled": True}}, "does not support"),
        ({"negative_prompt": "blurry"}, "negative"),
    ):
        with pytest.raises(KleinComfyProfileError, match=match):
            validate_klein_comfy_config(P, config)
    with pytest.raises(KleinComfyProfileError, match="negative"):
        validate_klein_comfy_config(P, {}, negative="blurry")
    with pytest.raises(KleinComfyProfileError, match="exact model"):
        validate_klein_comfy_config(P, {}, model_name=KLEIN_PROFILE_V1.transformer.filename)


def test_plan_picks_a_seed_and_the_default_size() -> None:
    plan = resolve_klein_comfy_plan(P, width=None, height=None, seed=-1, rng=random.Random(1))
    assert (plan.width, plan.height) == (768, 1024) and plan.requested_seed is None
    assert resolve_klein_comfy_plan(P, width=1024, height=1024, seed=5).seed == 5
    with pytest.raises(KleinComfyProfileError):
        resolve_klein_comfy_plan(P, width=1024, height=1024, seed=1, images=2)
    with pytest.raises(KleinComfyProfileError):
        resolve_klein_comfy_plan(P, width=512, height=512, seed=1)


def njr(**changes: Any) -> SimpleNamespace:
    base = {
        "backend_options": options(),
        "base_model": P.model_name,
        "lora_tags": [],
        "negative_prompt": "",
        "input_image_paths": [],
        "positive_prompt": "a lantern",
    }
    return SimpleNamespace(**{**base, **changes})


def test_njr_admission_needs_the_frozen_profile_txt2img_and_nothing_else() -> None:
    validate_klein_comfy_njr(njr(), ["txt2img"])
    validate_profile_njr(
        njr(source=None, stage_chain=[SimpleNamespace(stage_type="txt2img", enabled=True)])
    )
    with pytest.raises(KleinComfyProfileError, match="only txt2img"):
        validate_klein_comfy_njr(njr(), ["img2img"])
    with pytest.raises(KleinComfyProfileError, match="only txt2img"):
        validate_klein_comfy_njr(njr(), ["txt2img", "adetailer"])
    with pytest.raises(KleinComfyProfileError, match="LoRAs"):
        validate_klein_comfy_njr(njr(lora_tags=[object()]), ["txt2img"])
    with pytest.raises(KleinComfyProfileError, match="input images"):
        validate_klein_comfy_njr(njr(input_image_paths=["a.png"]), ["txt2img"])
    with pytest.raises(KleinComfyProfileError, match="negative"):
        validate_klein_comfy_njr(njr(negative_prompt="no"), ["txt2img"])
    with pytest.raises(KleinComfyProfileError, match="frozen profile"):
        validate_klein_comfy_njr(njr(backend_options={}), ["txt2img"])
    with pytest.raises(KleinComfyProfileError, match="frozen profile"):
        validate_klein_comfy_njr(
            njr(
                backend_options={
                    "image": {"backend_id": "forge_webui", "model_profile": P.reference()}
                }
            ),
            ["txt2img"],
        )
    # Every other model, including Forge's Klein file, is untouched.
    validate_klein_comfy_njr(SimpleNamespace(backend_options={}, base_model="x.safetensors"), [])
    validate_klein_comfy_njr(
        SimpleNamespace(backend_options={}, base_model=KLEIN_PROFILE_V1.transformer.filename), []
    )


# -- install check --------------------------------------------------------------------------------------------------


def test_installation_check_names_missing_and_wrong_size_files(tmp_path: Path) -> None:
    folders = {k: [tmp_path / k] for k in ("diffusion_models", "text_encoders", "vae")}
    for folder in folders.values():
        folder[0].mkdir()
    status = check_klein_comfy_installation(P, folders=folders)
    assert not status.ready and len(status.problems) == 3
    (folders["vae"][0] / P.vae.filename).write_bytes(b"short")
    assert any(
        "size mismatch" in p for p in check_klein_comfy_installation(P, folders=folders).problems
    )
    tiny = replace(
        P,
        diffusion_model=replace(P.diffusion_model, size=1, sha256="a"),
        text_encoder=replace(P.text_encoder, size=1, sha256="a"),
        vae=replace(P.vae, size=5, sha256="a"),
    )
    (folders["diffusion_models"][0] / P.diffusion_model.filename).write_bytes(b"x")
    (folders["text_encoders"][0] / P.text_encoder.filename).write_bytes(b"x")
    assert check_klein_comfy_installation(tiny, folders=folders).ready


# -- backend leg ----------------------------------------------------------------------------------------------------


def test_one_graph_is_queued_and_the_runtime_released(tmp_path: Path) -> None:
    client = FakeComfyClient(info=object_info(), stats=system_stats(), image_size=(1024, 1024))
    backend, manager = make_backend(tmp_path, client)
    result = backend.execute(Pipeline(), request(tmp_path))
    assert result is not None and Path(result.primary_path).is_file()
    assert len(client.payloads) == 1
    graph = client.payloads[0]["prompt"]
    assert graph["5"]["inputs"]["text"] == "A paper lantern floating on a lake."
    assert graph["8"]["inputs"]["noise_seed"] == 77
    assert graph["11"]["inputs"]["width"] == 1024
    meta = result.backend_metadata
    assert meta["model_profile"] == P.reference() and meta["graph"]["id"] == P.graph_id
    assert manager.stops == 1


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"negative_prompt": "blurry"}, "negative"),
        ({"width": 1000, "height": 1000}, "sizes"),
        ({"stage_name": "img2img"}, "only txt2img"),
        ({"prompt": "  "}, "needs a prompt"),
        ({"prompt": "a lamp <lora:x:1>"}, "LoRA"),
        ({"selected_model": "other.safetensors"}, "exact model"),
        ({"stage_config": {"steps": 20}}, "exactly 4 steps"),
    ],
)
def test_requests_outside_the_envelope_are_refused(tmp_path: Path, changes, match) -> None:
    client = FakeComfyClient(info=object_info(), stats=system_stats())
    backend, _ = make_backend(tmp_path, client)
    with pytest.raises(KleinComfyProfileError, match=match):
        backend.execute(Pipeline(), request(tmp_path, **changes))
    assert client.payloads == []


def test_missing_files_nodes_or_schedule_stop_the_job_before_queueing(tmp_path: Path) -> None:
    backend, _ = make_backend(tmp_path, FakeComfyClient(info=object_info()), installed=False)
    with pytest.raises(ComfyImageUnavailable, match="not installed"):
        backend.execute(Pipeline(), request(tmp_path))
    for info, match in (
        (object_info(missing_class="EmptyFlux2LatentImage"), "EmptyFlux2LatentImage"),
        (object_info(drop_scheduler=True), "beta"),
    ):
        client = FakeComfyClient(info=info, stats=system_stats())
        backend, _ = make_backend(tmp_path, client)
        with pytest.raises(ComfyImageUnavailable, match=match):
            backend.execute(Pipeline(), request(tmp_path))
        assert client.payloads == []


def test_njr_intent_validation_is_routed_to_the_klein_leg(tmp_path: Path) -> None:
    backend, _ = make_backend(tmp_path, FakeComfyClient(info=object_info()))
    backend.validate_njr_intent(njr(), ["txt2img"])
    with pytest.raises(KleinComfyProfileError):
        backend.validate_njr_intent(njr(), ["txt2img", "upscale"])
    with pytest.raises(KleinComfyProfileError, match="negative"):
        backend.validate_njr_intent(njr(negative_prompt="x"), ["txt2img"])
