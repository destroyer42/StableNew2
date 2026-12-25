"""KLEIN-COMFY-1: the FLUX.2 Klein 4B FP8 Comfy profile, its frozen graph, routing and backend leg.

Everything runs against in-memory fakes: no model, no ComfyUI, no GPU."""

from __future__ import annotations

import json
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
    KLEIN_COMFY_T2I_LORA,
    KLEIN_COMFY_T2I_NAG,
    NAG_NODE_CLASSES,
    SAVE_NODE_ID,
    T2I_NODE_CLASSES,
    build_t2i_graph,
    check_klein_comfy_installation,
    graph_for_klein_comfy_profile,
    template_sha256,
)
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_MODEL_NAME,
    KLEIN_COMFY_PROFILE_V3,
    NAG_MAX_TEXT_CHARS,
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
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_PROFILE_V2 as V2,
)
from src.image_backends.comfy_klein_profile import (
    LATEST_KLEIN_COMFY_PROFILE as LATEST,
)
from src.image_backends.comfy_sdxl_assets import ResolvedModelFile
from src.image_backends.exact_model_profile import (
    model_profile_for_model,
    resolve_model_profile,
    validate_profile_njr,
)
from src.image_backends.forge_klein_lora import KleinLoraDecision, KleinLoraStatus
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V1, is_klein_transformer_name
from src.image_backends.image_backend_types import normalize_image_backend_options
from src.image_backends.model_policy import policy_for_profile, resolve_model_policy
from src.services.runtime_warm_hold import RuntimeWarmHold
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


def make_backend(
    tmp_path: Path, client: FakeComfyClient, *, installed: bool = True, warm_seconds: float = 0.0
):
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
        installation=lambda profile, **_: status,
        clock=lambda: float(next(ticks)),
        sleep=lambda seconds: None,
        rng=random.Random(5),
        temp_root=str(jobs),
        poll_seconds=0,
        warm_hold=RuntimeWarmHold(
            spawn=lambda **kwargs: None,
            shutdown_requested=lambda: False,
            add_shutdown_listener=lambda listener: None,
            interpreter_running=lambda: True,
        ),
        keep_warm_seconds=warm_seconds,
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
    assert klein_comfy_profile_for_model(KLEIN_COMFY_MODEL_NAME.upper()) is LATEST
    assert klein_comfy_profile_for_model(KLEIN_PROFILE_V1.transformer.filename) is None
    assert not is_klein_transformer_name(KLEIN_COMFY_MODEL_NAME)
    assert klein_comfy_profile_for_model("") is None
    assert klein_comfy_profile_for_model(KLEIN_COMFY_MODEL_NAME + "-x") is None


def test_references_routing_and_policy() -> None:
    assert klein_comfy_profile_for_reference(P.reference()) is P
    assert klein_comfy_profile_for_reference({"id": "other", "version": 1}) is None
    with pytest.raises(KleinComfyProfileError):
        klein_comfy_profile_for_reference({"id": P.profile_id, "version": 99})
    assert model_profile_for_model(P.model_name) == LATEST.reference()
    assert resolve_model_profile(options()) is P
    assert model_backend_routing.required_backend_for_model(P.model_name) == "comfyui"
    # Forge stays Forge: its checkpoint is not routed anywhere else.
    assert (
        model_backend_routing.required_backend_for_model(KLEIN_PROFILE_V1.transformer.filename)
        is None
    )
    policy = resolve_model_policy(P.model_name)
    assert policy.required_backend == "comfyui" and policy.profile_ref == LATEST.reference()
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
        ({"width": 1000, "height": 1000}, "size 1000x1000 is not supported"),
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


def klein_client(**stats: Any) -> FakeComfyClient:
    return FakeComfyClient(info=object_info(), stats=system_stats(**stats), image_size=(1024, 1024))


def test_the_next_klein_job_reuses_the_comfy_kept_warm_by_the_last_one(tmp_path: Path) -> None:
    client = klein_client(vram_free=2 * 1024**3)  # the resident model fills the GPU
    backend, manager = make_backend(tmp_path, client, warm_seconds=60)
    first = backend.execute(Pipeline(), request(tmp_path, image_name="p01"))
    second = backend.execute(Pipeline(), request(tmp_path, image_name="p02"))
    assert first is not None and second is not None
    held = first.backend_metadata["runtime_release"]
    assert held["held"] is True and held["idle_release_seconds"] == 60
    assert "runtime_reuse" not in first.backend_metadata
    assert second.backend_metadata["runtime_reuse"]["status"] == "warm"
    assert manager.starts == 1 and manager.stops == 0 and len(client.payloads) == 2


@pytest.mark.parametrize(
    "key", [("comfyui", "sdxl_t2i", "1.0.0"), ("wan22_i2v_a14b_4step_v1", "1.0.0")]
)
def test_a_hold_of_another_model_or_a_clip_is_released_first(tmp_path: Path, key: tuple) -> None:
    backend, manager = make_backend(tmp_path, klein_client(), warm_seconds=60)
    released: list[str] = []
    backend._warm_hold.hold(
        runtime="comfy",
        key=key,
        pid=4321,
        seconds=60,
        release=lambda: released.append("other") or {"released": True},
    )
    result = backend.execute(Pipeline(), request(tmp_path))
    assert result is not None and released == ["other"]
    assert result.backend_metadata["runtime_reuse"]["status"] == "released"


def test_a_failed_klein_job_releases_the_comfy_it_claimed(tmp_path: Path) -> None:
    client = klein_client()
    backend, manager = make_backend(tmp_path, client, warm_seconds=60)
    backend.execute(Pipeline(), request(tmp_path, image_name="p01"))
    client.queue_error = RuntimeError("boom")
    with pytest.raises(RuntimeError, match="boom"):
        backend.execute(Pipeline(), request(tmp_path, image_name="p02"))
    assert manager.stops == 1 and backend._warm_hold.snapshot() is None


def test_another_engine_ends_the_klein_hold_through_the_slot(tmp_path: Path) -> None:
    backend, manager = make_backend(tmp_path, klein_client(), warm_seconds=60)
    backend.execute(Pipeline(), request(tmp_path))
    backend._warm_hold.end(reason="forge_webui")  # what ``prepare_for`` does for every other job
    assert manager.stops == 1 and backend._warm_hold.snapshot() is None


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"negative_prompt": "blurry"}, "negative"),
        ({"width": 1000, "height": 1000}, "size 1000x1000 is not supported"),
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


# -- version 2: a negative prompt through NAG (KLEIN-COMFY-2) ---------------------------------------------------------

NEGATIVE = "candles"


def v2_options() -> dict[str, Any]:
    return {"image": {"backend_id": "comfyui", "model_profile": V2.reference()}}


def build(profile: Any, **changes: Any) -> dict[str, Any]:
    values = {"prompt": "a cake", "width": 768, "height": 1024, "seed": 9, "filename_prefix": "p"}
    return build_t2i_graph(profile, **{**values, **changes})


def nag_info(*, missing_class: str = "") -> dict[str, Any]:
    extra = {k: {"input": {"required": {}}} for k in NAG_NODE_CLASSES if k != missing_class}
    return {**extra, **object_info()}


def test_v2_is_v1_plus_nag_and_a_model_selection_freezes_the_latest() -> None:
    assert (
        replace(
            V2,
            version=1,
            graph_version="1.0.0",
            nag=None,
            qualification_status=P.qualification_status,
        )
        == P
    )
    assert V2.supports_negative_prompt and V2.nag is not None
    assert V2.nag.to_dict() == {"nag_scale": 5.0, "nag_alpha": 0.5, "nag_tau": 1.5}
    assert klein_comfy_profile_for_reference(V2.reference()) is V2
    assert klein_comfy_profile_for_model(KLEIN_COMFY_MODEL_NAME) is LATEST
    assert model_profile_for_model(KLEIN_COMFY_MODEL_NAME) == LATEST.reference()
    assert resolve_model_policy(KLEIN_COMFY_MODEL_NAME).profile_ref == LATEST.reference()
    # An explicit reference survives the normal option step; without one the selection freezes the latest version.
    kept = normalize_image_backend_options(options(), model_name=KLEIN_COMFY_MODEL_NAME)
    assert kept["image"]["model_profile"] == P.reference()
    plain = normalize_image_backend_options({}, model_name=KLEIN_COMFY_MODEL_NAME)
    assert plain["image"]["model_profile"] == LATEST.reference()


def test_the_1_0_0_graph_is_frozen_and_v2_sends_it_when_there_is_no_negative() -> None:
    assert KLEIN_COMFY_T2I.version == "1.0.0"
    assert (
        KLEIN_COMFY_T2I.template_sha256
        == "e2ecacf016f815f9deedffa5e7c81cd33305f90edf43410ab516f14cf54b44a3"
        == template_sha256(P)
        == template_sha256(V2)
    )
    assert build(V2) == build(V2, negative="  ") == build(P)
    assert graph_for_klein_comfy_profile(V2, negative=" ") is KLEIN_COMFY_T2I
    assert graph_for_klein_comfy_profile(P) is KLEIN_COMFY_T2I
    with pytest.raises(KleinComfyProfileError, match="No frozen graph"):
        graph_for_klein_comfy_profile(replace(V2, graph_version="9.9.9"))


def test_a_negative_adds_its_encode_nag_and_a_guider_with_a_negative_half() -> None:
    plain, graph = build(P), build(V2, negative=NEGATIVE)
    assert {n["class_type"] for n in graph.values()} == set(NAG_NODE_CLASSES)
    assert graph["14"] == {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": NEGATIVE, "clip": ["2", 0]},
    }
    assert graph["15"] == {
        "class_type": "NAGuidance",
        "inputs": {"model": ["1", 0], "nag_scale": 5.0, "nag_alpha": 0.5, "nag_tau": 1.5},
    }
    assert graph["6"] == {
        "class_type": "CFGGuider",
        "inputs": {"model": ["15", 0], "positive": ["5", 0], "negative": ["14", 0], "cfg": 1.0},
    }
    assert {k: v for k, v in graph.items() if k not in ("6", "14", "15")} == {
        k: v for k, v in plain.items() if k != "6"
    }
    assert KLEIN_COMFY_T2I_NAG.template_sha256 == template_sha256(V2, negative="x")
    assert graph_for_klein_comfy_profile(V2, negative=NEGATIVE) is KLEIN_COMFY_T2I_NAG
    for refused in (
        lambda: build(P, negative=NEGATIVE),
        lambda: graph_for_klein_comfy_profile(P, negative=NEGATIVE),
    ):
        with pytest.raises(KleinComfyProfileError, match="takes no negative prompt"):
            refused()


def test_v1_says_why_it_refuses_a_negative_and_v2_bounds_one() -> None:
    for refused in (
        lambda: validate_klein_comfy_config(P, {}, negative=NEGATIVE),
        lambda: validate_klein_comfy_config(P, {"txt2img": {"negative_prompt": NEGATIVE}}),
        lambda: validate_klein_comfy_njr(njr(negative_prompt=NEGATIVE), ["txt2img"]),
    ):
        with pytest.raises(KleinComfyProfileError, match="CFG 1, where a negative text has no"):
            refused()
    validate_klein_comfy_config(V2, {"negative_prompt": NEGATIVE}, negative=NEGATIVE)
    record = {"backend_options": v2_options(), "negative_prompt": NEGATIVE}
    validate_klein_comfy_njr(njr(**record), ["txt2img"])
    with pytest.raises(KleinComfyProfileError, match="LoRA"):
        validate_klein_comfy_njr(njr(**{**record, "negative_prompt": "<lora:x:1>"}), ["txt2img"])
    long = "a" * (NAG_MAX_TEXT_CHARS + 1)
    for changes in ({"negative_prompt": long}, {"positive_prompt": long}):
        with pytest.raises(KleinComfyProfileError, match="1800 characters"):
            validate_klein_comfy_njr(njr(**{**record, **changes}), ["txt2img"])
    # A long prompt alone is fine: nothing is compared.
    validate_klein_comfy_njr(njr(backend_options=v2_options(), positive_prompt=long), ["txt2img"])


def test_v2_runs_nag_and_its_receipt_names_the_settings_and_the_negative(tmp_path: Path) -> None:
    client = FakeComfyClient(info=nag_info(), stats=system_stats(), image_size=(1024, 1024))
    backend, _ = make_backend(tmp_path, client)
    changes = {"backend_options": v2_options(), "negative_prompt": f" {NEGATIVE} "}
    result = backend.execute(Pipeline(), request(tmp_path, **changes))
    assert result is not None
    graph = client.payloads[0]["prompt"]
    assert graph["14"]["inputs"]["text"] == NEGATIVE and "15" in graph
    assert V2.nag is not None
    meta = result.backend_metadata
    assert meta["model_profile"] == V2.reference() and meta["nag"] == V2.nag.to_dict()
    assert meta["graph"] == KLEIN_COMFY_T2I_NAG.reference()
    (manifest,) = [
        data
        for path in (tmp_path / "run").rglob("*.json")
        if "comfy_klein" in (data := json.loads(path.read_text(encoding="utf-8")))
    ]
    assert manifest["final_negative_prompt"] == NEGATIVE
    assert manifest["comfy_klein"]["nag"] == V2.nag.to_dict()
    assert manifest["comfy_klein"]["graph"]["version"] == "1.1.0"


def test_v2_without_a_negative_sends_and_reports_the_1_0_0_graph(tmp_path: Path) -> None:
    client = FakeComfyClient(info=object_info(), stats=system_stats(), image_size=(1024, 1024))
    backend, _ = make_backend(tmp_path, client)  # this ComfyUI has no NAG node, and needs none
    result = backend.execute(Pipeline(), request(tmp_path, backend_options=v2_options()))
    assert result is not None and "nag" not in result.backend_metadata
    assert result.backend_metadata["graph"] == KLEIN_COMFY_T2I.reference()
    assert client.payloads[0]["prompt"]["6"]["class_type"] == "BasicGuider"


@pytest.mark.parametrize("missing", ["NAGuidance", "CFGGuider"])
def test_a_missing_nag_node_is_named_and_nothing_is_queued(tmp_path: Path, missing: str) -> None:
    client = FakeComfyClient(info=nag_info(missing_class=missing), stats=system_stats())
    backend, _ = make_backend(tmp_path, client)
    changes = {"backend_options": v2_options(), "negative_prompt": NEGATIVE}
    with pytest.raises(ComfyImageUnavailable, match=f"no '{missing}' node"):
        backend.execute(Pipeline(), request(tmp_path, **changes))
    assert client.payloads == []


# -- version 3: one LoRA (COMFY-KLEIN-EDIT) ---------------------------------------------------------------------------

V3 = KLEIN_COMFY_PROFILE_V3
LORA = "klein-ink"
TAGGED = f"A lantern <lora:{LORA}:0.8>"


def v3_options() -> dict[str, Any]:
    return {"image": {"backend_id": "comfyui", "model_profile": V3.reference()}}


def decide(status: KleinLoraStatus = KleinLoraStatus.COMPATIBLE, base: str = "FLUX.2 Klein 4B"):
    return lambda name: KleinLoraDecision(
        name=name, status=status, reason="test", evidence_raw_value=base, sha256="a" * 64
    )


def write_lora(path: Path, layers: dict[str, list[int]]) -> Path:
    header = json.dumps(
        {k: {"dtype": "F32", "shape": s, "data_offsets": [0, 0]} for k, s in layers.items()}
    ).encode()
    path.write_bytes(len(header).to_bytes(8, "little") + header)
    return path


GOOD = {"diffusion_model.double_blocks.0.img_attn.qkv.lora_A.weight": [16, 3072]}


def lora_backend(tmp_path: Path, *, listed: bool = True, layers: Any = None, decision: Any = None):
    file = write_lora(tmp_path / f"{LORA}.safetensors", GOOD if layers is None else layers)
    info = object_info()
    info["LoraLoaderModelOnly"] = {
        "input": {"required": {"lora_name": [[f"{LORA}.safetensors"] if listed else []]}}
    }
    client = FakeComfyClient(info=info, stats=system_stats(), image_size=(1024, 1024))
    backend, _ = make_backend(tmp_path, client)
    backend._lora_resolver = decision or decide()
    found = ResolvedModelFile("lora", LORA, f"{LORA}.safetensors", str(file), "a" * 64)
    backend._sdxl_assets = SimpleNamespace(resolve=lambda kind, name: found)
    return backend, client


def test_v3_is_v1_plus_one_lora_and_only_an_explicit_reference_reaches_it() -> None:
    assert V3.max_loras == 1 and not V3.supports_negative_prompt
    assert (V3.steps, V3.sampler, V3.scheduler, V3.geometries) == (
        P.steps,
        P.sampler,
        P.scheduler,
        P.geometries,
    )
    assert model_profile_for_model(P.model_name) == LATEST.reference()
    assert resolve_model_profile(v3_options()) is V3
    lora = policy_for_profile(V3).feature("lora")
    assert lora.supported and lora.limit == 1
    assert not policy_for_profile(P).feature("lora").supported


def test_the_lora_graph_patches_the_model_of_the_guider_and_the_schedule() -> None:
    plain, graph = build(V3), build(V3, loras=(("ink.safetensors", 0.8),))
    assert plain == build(P)
    loader = graph.pop("16")
    assert loader == {
        "class_type": "LoraLoaderModelOnly",
        "inputs": {"model": ["1", 0], "lora_name": "ink.safetensors", "strength_model": 0.8},
    }
    for node in ("6", "10"):
        assert graph[node]["inputs"].pop("model") == ["16", 0]
        assert plain[node]["inputs"].pop("model") == ["1", 0]
    assert graph == plain
    assert template_sha256(V3, loras=(("x", 1.0),)) == KLEIN_COMFY_T2I_LORA.template_sha256
    for profile, loras in ((P, (("a", 1.0),)), (V3, (("a", 1.0), ("b", 1.0)))):
        with pytest.raises(KleinComfyProfileError, match="at most"):
            build(profile, loras=loras)


def test_a_lora_job_sends_the_lora_at_its_strength_and_the_text_without_its_tag(
    tmp_path: Path,
) -> None:
    backend, client = lora_backend(tmp_path)
    backend.validate_njr_intent(
        njr(
            backend_options=v3_options(),
            positive_prompt=TAGGED,
            lora_tags=[SimpleNamespace(name=LORA, weight=0.8)],
        ),
        ["txt2img"],
    )
    result = backend.execute(
        Pipeline(), request(tmp_path, backend_options=v3_options(), prompt=TAGGED)
    )
    assert result is not None
    graph = client.payloads[0]["prompt"]
    assert graph["16"]["inputs"]["lora_name"] == f"{LORA}.safetensors"
    assert graph["16"]["inputs"]["strength_model"] == 0.8
    assert graph["5"]["inputs"]["text"] == "A lantern"
    assert result.backend_metadata["graph"] == KLEIN_COMFY_T2I_LORA.reference()


def test_v3_without_a_lora_sends_the_1_0_0_graph(tmp_path: Path) -> None:
    backend, client = lora_backend(tmp_path)
    result = backend.execute(Pipeline(), request(tmp_path, backend_options=v3_options()))
    assert result is not None and "16" not in client.payloads[0]["prompt"]
    assert result.backend_metadata["graph"] == KLEIN_COMFY_T2I.reference()


@pytest.mark.parametrize(
    ("prompt", "setup", "match"),
    [
        (f"{TAGGED} <lora:other:1>", {}, "at most 1"),
        (f"A lantern <lora:{LORA}:9>", {}, "supported range"),
        (f"A lantern <lora:{LORA}>", {}, "malformed"),
        (f"<lora:{LORA}:0.8>", {}, "no text besides"),
        (TAGGED, {"decision": decide(KleinLoraStatus.UNVERIFIED)}, "not verified"),
        (TAGGED, {"decision": decide(KleinLoraStatus.INCOMPATIBLE)}, "not verified"),
        (
            TAGGED,
            {"layers": {"diffusion_model.double_blocks.0.img_attn.qkv.lora_A.weight": [16, 4096]}},
            "4096 wide",
        ),
        (TAGGED, {"layers": {"lora_unet_input_blocks_1.lora_down.weight": [16, 320]}}, "no layers"),
        (
            TAGGED,
            {"layers": {**GOOD, "lora_te1_layers_0.lora_down.weight": [16, 2560]}},
            "text encoder",
        ),
    ],
)
def test_an_unfit_lora_or_a_second_one_is_refused_with_the_reason(
    tmp_path: Path, prompt: str, setup: dict[str, Any], match: str
) -> None:
    backend, client = lora_backend(tmp_path, **setup)
    with pytest.raises(KleinComfyProfileError, match=match):
        backend.execute(Pipeline(), request(tmp_path, backend_options=v3_options(), prompt=prompt))
    assert client.payloads == []


def test_a_lora_comfyui_does_not_list_or_the_prompt_lost_stops_the_job(tmp_path: Path) -> None:
    backend, client = lora_backend(tmp_path, listed=False)
    with pytest.raises(ComfyImageUnavailable, match="does not list the LoRA"):
        backend.execute(Pipeline(), request(tmp_path, backend_options=v3_options(), prompt=TAGGED))
    assert client.payloads == []
    lost = njr(backend_options=v3_options(), lora_tags=[SimpleNamespace(name=LORA, weight=0.8)])
    with pytest.raises(KleinComfyProfileError, match="not in the prompt ComfyUI will receive"):
        backend.validate_njr_intent(lost, ["txt2img"])


def test_the_compilers_own_check_admits_a_declared_lora_on_v3_only() -> None:
    job = {
        "positive_prompt": TAGGED,
        "lora_tags": [SimpleNamespace(name=LORA, weight=0.8)],
        "stage_chain": [SimpleNamespace(stage_type="txt2img", enabled=True)],
    }
    validate_profile_njr(njr(backend_options=v3_options(), **job))
    with pytest.raises(KleinComfyProfileError, match="LoRAs"):
        validate_profile_njr(njr(**job))


def test_version_1_still_refuses_every_lora(tmp_path: Path) -> None:
    backend, client = lora_backend(tmp_path)
    with pytest.raises(KleinComfyProfileError, match="takes no LoRA tags"):
        backend.execute(Pipeline(), request(tmp_path, prompt=TAGGED))
    with pytest.raises(KleinComfyProfileError, match="LoRAs or embeddings"):
        backend.validate_njr_intent(
            njr(lora_tags=[SimpleNamespace(name=LORA, weight=1.0)]), ["txt2img"]
        )
    assert client.payloads == []
