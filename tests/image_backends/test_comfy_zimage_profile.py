"""COMFY-ZIMAGE-LEG: Z-Image Turbo on ComfyUI: recipe, frozen graph, refusals, LoRA pins and the backend leg."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.image_backends import model_backend_routing
from src.image_backends.comfy_image_backend import ComfyImageUnavailable
from src.image_backends.comfy_image_readiness import ComfyInstallationStatus
from src.image_backends.comfy_zimage_graphs import (
    CLIP_TYPE,
    LORA_NODE_CLASSES,
    SAVE_NODE_ID,
    T2I_NODE_CLASSES,
    build_zimage_graph,
    check_zimage_comfy_installation,
    graph_for_zimage_comfy_profile,
    template_sha256,
)
from src.image_backends.comfy_zimage_profile import (
    ZIMAGE_COMFY_FP8_V1,
    ZIMAGE_COMFY_PROFILES,
    ZImageComfyProfileError,
    resolve_zimage_comfy_plan,
    validate_zimage_comfy_config,
    validate_zimage_comfy_njr,
    zimage_comfy_profile_for_model,
    zimage_comfy_profile_for_reference,
    zimage_comfy_twin,
)
from src.image_backends.exact_model_profile import (
    model_profile_for_model,
    profile_prompt_refusal,
    resolve_model_profile,
    validate_profile_intent,
)
from src.image_backends.forge_zimage_profile import is_zimage_transformer_name
from src.image_backends.model_policy import resolve_model_policy
from tests.helpers.comfy_image_fakes import FakeComfyClient, Pipeline, system_stats
from tests.image_backends.test_comfy_klein_profile import make_backend, request

pytestmark = pytest.mark.usefixtures("isolated_cwd")

P = ZIMAGE_COMFY_FP8_V1
PIN, SECOND = P.loras[:2]
LATEST = ZIMAGE_COMFY_PROFILES[-2:]
PROMPT = "A paper lantern floating on a lake."


def options(profile: Any = P) -> dict[str, Any]:
    return {"image": {"backend_id": "comfyui", "model_profile": profile.reference()}}


def info(*, missing_class: str = "", loras: tuple[str, ...] = ()) -> dict[str, Any]:
    found: dict[str, Any] = {
        name: {"input": {"required": {}}} for name in LORA_NODE_CLASSES if name != missing_class
    }
    for kind, field, values in (
        ("UNETLoader", "unet_name", [P.diffusion_model.filename]),
        ("VAELoader", "vae_name", [P.vae.filename]),
        ("KSamplerSelect", "sampler_name", ["euler", "heun"]),
        ("BasicScheduler", "scheduler", ["simple", "beta"]),
        ("LoraLoaderModelOnly", "lora_name", list(loras)),
    ):
        if kind in found:
            found[kind]["input"]["required"] = {field: [values]}
    found["CLIPLoader"]["input"]["required"] = {
        "clip_name": [[P.text_encoder.filename]],
        "type": [["flux2", CLIP_TYPE]],
    }
    return found


def zimage_request(tmp_path: Path, **changes: Any) -> Any:
    values = {
        "stage_config": {"model": P.model_name, "steps": P.steps},
        "selected_model": P.model_name,
        "steps": P.steps,
        "backend_options": options(),
        **changes,
    }
    return request(tmp_path, **values)


def njr(**changes: Any) -> SimpleNamespace:
    base = {
        "backend_options": options(),
        "base_model": P.model_name,
        "lora_tags": [],
        "negative_prompt": "",
        "input_image_paths": [],
        "positive_prompt": PROMPT,
    }
    return SimpleNamespace(**{**base, **changes})


# -- recipe and identity ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("profile", LATEST, ids=lambda p: p.profile_id)
def test_the_profile_is_forges_files_recipe_and_pins(profile: Any) -> None:
    forge = profile.forge
    assert (profile.steps, profile.cfg_scale, profile.shift) == (9, 1.0, 9.0)
    assert (profile.sampler, profile.scheduler) == ("euler", "beta")
    assert profile.loras == forge.loras and profile.size_range == forge.size_range
    assert (profile.diffusion_model.filename, profile.diffusion_model.sha256) == (
        forge.transformer.filename,
        forge.transformer.sha256,
    )
    assert zimage_comfy_twin(forge.transformer.filename, forge.reference()) is profile
    assert zimage_comfy_twin("other.safetensors", forge.reference()) is None


@pytest.mark.parametrize("profile", LATEST, ids=lambda p: p.profile_id)
def test_identity_routing_and_policy(profile: Any) -> None:
    name = profile.model_name
    assert zimage_comfy_profile_for_model(name.upper()) is profile
    assert zimage_comfy_profile_for_model(name + "-x") is None
    assert not is_zimage_transformer_name(name)
    assert model_profile_for_model(name) == profile.reference()
    assert resolve_model_profile(options(profile)) is profile
    assert model_backend_routing.required_backend_for_model(name) == "comfyui"
    forge_name = profile.forge.transformer.filename
    assert model_backend_routing.required_backend_for_model(forge_name) is None
    policy = resolve_model_policy(name)
    assert policy.required_backend == "comfyui" and policy.profile_ref == profile.reference()
    assert policy.stages == ("txt2img", "adetailer") and policy.feature("lora").limit == 2
    assert resolve_model_policy(forge_name).required_backend != "comfyui"


def test_an_unknown_version_is_refused() -> None:
    assert zimage_comfy_profile_for_reference({"id": "other", "version": 1}) is None
    with pytest.raises(ZImageComfyProfileError):
        zimage_comfy_profile_for_reference({"id": P.profile_id, "version": 99})


def test_it_is_offered_only_when_its_files_are_in_place(monkeypatch, tmp_path: Path) -> None:
    folders = {asset.folder: [tmp_path] for asset in P.assets}
    monkeypatch.setattr(
        "src.image_backends.comfy_image_readiness.comfy_model_folders", lambda *a, **k: folders
    )
    assert model_backend_routing._zimage_comfy_offers() == ()
    monkeypatch.setattr(
        "src.image_backends.comfy_zimage_graphs.check_zimage_comfy_installation",
        lambda profile, *, folders: ComfyInstallationStatus(profile is LATEST[0], ()),
    )
    assert model_backend_routing._zimage_comfy_offers() == ((P.display_name, P.model_name),)


def test_the_installation_check_names_every_missing_file(tmp_path: Path) -> None:
    folders = {asset.folder: [tmp_path] for asset in P.assets}
    status = check_zimage_comfy_installation(P, folders=folders)
    assert not status.ready and len(status.problems) == 3
    for asset in P.assets:
        assert any(asset.filename in problem for problem in status.problems)


# -- the frozen graph -------------------------------------------------------------------------------------------------


def test_the_graph_is_forges_recipe() -> None:
    g = build_zimage_graph(
        P, prompt="a lamp", width=768, height=1024, seed=9, filename_prefix="p/x"
    )
    assert {node["class_type"] for node in g.values()} == set(T2I_NODE_CLASSES)
    assert g["2"]["inputs"]["type"] == "lumina2"
    assert g["4"]["inputs"] == {"model": ["1", 0], "shift": 9.0}
    assert g["6"]["inputs"] == {"model": ["4", 0], "conditioning": ["5", 0]}  # CFG 1, no negative
    assert g["10"]["inputs"] == {
        "model": ["4", 0],
        "scheduler": "beta",
        "steps": 9,
        "denoise": 1.0,
    }
    assert g["8"]["inputs"] == {"noise_seed": 9}
    assert g["11"]["inputs"] == {"width": 768, "height": 1024, "batch_size": 1}
    assert g[SAVE_NODE_ID]["inputs"]["filename_prefix"] == "p/x"


def test_loras_chain_between_the_loader_and_the_shift() -> None:
    build = {"prompt": "x", "width": 1024, "height": 1024, "seed": 0, "filename_prefix": "p"}
    g = build_zimage_graph(P, loras=(("a.safetensors", 0.6), ("b.safetensors", 0.5)), **build)
    assert g["20"]["inputs"] == {
        "model": ["1", 0],
        "lora_name": "a.safetensors",
        "strength_model": 0.6,
    }
    assert g["21"]["inputs"]["model"] == ["20", 0] and g["4"]["inputs"]["model"] == ["21", 0]
    with pytest.raises(ZImageComfyProfileError, match="at most 2"):
        build_zimage_graph(P, loras=(("a", 1.0),) * 3, **build)


@pytest.mark.parametrize(
    "profile", ZIMAGE_COMFY_PROFILES, ids=lambda p: f"{p.profile_id}-{p.version}"
)
@pytest.mark.parametrize("loras", [0, 1, 2])
def test_the_pinned_hash_matches_the_built_graph(profile: Any, loras: int) -> None:
    assert graph_for_zimage_comfy_profile(profile, loras).template_sha256 == template_sha256(
        profile, loras
    )


def test_a_changed_version_has_no_frozen_graph() -> None:
    with pytest.raises(ZImageComfyProfileError, match="No frozen graph"):
        graph_for_zimage_comfy_profile(replace(P, version=3))


# -- refusals ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("config", "words"),
    [
        ({"steps": 8}, "exactly 9 steps"),
        ({"cfg_scale": 3.5}, "CFG 1"),
        ({"distilled_cfg_scale": 3.0}, "shift 9"),
        ({"sampler_name": "DPM++ 2M"}, "euler"),
        ({"scheduler": "Karras"}, "beta"),
        ({"vae": "other.safetensors"}, "VAE"),
        ({"width": 1000, "height": 1024}, "cannot make 1000x1024"),
        ({"width": 4096, "height": 4096}, "cannot make"),
        ({"model": "juggernaut.safetensors"}, "cannot run the checkpoint"),
        ({"subseed_strength": 1.4}, "outside 0 to 1"),
        ({"seed_resize_from_h": 512}, "seed_resize_from_h is unsupported"),
    ],
)
def test_settings_outside_the_recipe_are_refused(config: dict[str, Any], words: str) -> None:
    with pytest.raises(ZImageComfyProfileError, match=words):
        validate_zimage_comfy_config(P, config)


def test_the_recipe_in_forges_spelling_and_a_missing_value_pass() -> None:
    validate_zimage_comfy_config(P, {})
    validate_zimage_comfy_config(
        P, {"sampler_name": "Euler", "scheduler": "Beta", "steps": 9, "cfg_scale": 1.0}
    )
    with pytest.raises(ZImageComfyProfileError, match="negative"):
        validate_zimage_comfy_config(P, {}, negative="blur")


@pytest.mark.parametrize("stages", [["img2img"], ["txt2img", "adetailer"], ["txt2img", "upscale"]])
def test_only_a_plain_text_to_image_job_is_admitted(stages: list[str]) -> None:
    validate_zimage_comfy_njr(njr(), ["txt2img"])
    with pytest.raises(ZImageComfyProfileError, match="only txt2img"):
        validate_zimage_comfy_njr(njr(), stages)


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ({"negative_prompt": "blur"}, "negative"),
        ({"input_image_paths": ["a.png"]}, "input images"),
        ({"backend_options": {}}, "frozen profile"),
        ({"base_model": "other.safetensors"}, "frozen profile"),
        ({"lora_tags": [SimpleNamespace(name="ghost", weight=0.6)]}, "does not load it"),
    ],
)
def test_a_record_outside_the_envelope_is_refused(changes: dict[str, Any], words: str) -> None:
    with pytest.raises(ZImageComfyProfileError, match=words):
        validate_zimage_comfy_njr(njr(**changes), ["txt2img"])


def test_other_models_are_left_alone() -> None:
    validate_zimage_comfy_njr(SimpleNamespace(backend_options={}, base_model="x.safetensors"), [])
    forge = SimpleNamespace(
        backend_options={"image": {"model_profile": P.forge.reference()}},
        base_model=P.forge.transformer.filename,
    )
    validate_zimage_comfy_njr(forge, ["txt2img", "adetailer"])


def test_only_the_pinned_loras_in_their_range_are_taken() -> None:
    assert profile_prompt_refusal(P, f"{PROMPT} <lora:{PIN.logical_name}:0.6>") is None
    assert profile_prompt_refusal(P, f"{PROMPT} <lora:not_a_pinned_file:0.6>")
    assert profile_prompt_refusal(P, f"{PROMPT} <lora:{PIN.logical_name}:1.5>")
    both = f"<lora:{PIN.logical_name}:1.0> <lora:{SECOND.logical_name}:1.0>"
    assert profile_prompt_refusal(P, f"{PROMPT} {both}")


def test_the_compiler_check_names_an_unsupported_feature() -> None:
    intent = {
        "backend_id": "comfyui",
        "stage_names": ("txt2img",),
        "model_name": P.model_name,
        "unsupported_features": (),
    }
    assert validate_profile_intent(P, **intent) == "txt2img"
    with pytest.raises(ZImageComfyProfileError, match="hires"):
        validate_profile_intent(P, **{**intent, "unsupported_features": ("hires fix",)})
    with pytest.raises(ZImageComfyProfileError, match="'comfyui' backend"):
        validate_profile_intent(P, **{**intent, "backend_id": "forge_webui"})


def test_the_plan_picks_a_seed_and_one_picture() -> None:
    plan = resolve_zimage_comfy_plan(P, width=None, height=None, seed=-1)
    assert (plan.width, plan.height) == P.geometries[0] and plan.seed >= 0
    assert resolve_zimage_comfy_plan(P, width=768, height=1024, seed=7).seed == 7
    with pytest.raises(ZImageComfyProfileError, match="one image"):
        resolve_zimage_comfy_plan(P, width=1024, height=1024, seed=1, images=2)


# -- the backend leg --------------------------------------------------------------------------------------------------


def client_for(**changes: Any) -> FakeComfyClient:
    return FakeComfyClient(info=info(**changes), stats=system_stats(), image_size=(1024, 1024))


def with_lora_file(backend: Any, sha256: str) -> None:
    evidence = {"comfy_name": f"{PIN.logical_name}.safetensors", "sha256": sha256}
    found = SimpleNamespace(evidence=lambda: dict(evidence))
    backend._sdxl_assets = SimpleNamespace(resolve=lambda kind, name: found)


def test_one_graph_is_sent_and_the_receipt_names_the_profile(tmp_path: Path) -> None:
    client = client_for()
    backend, manager = make_backend(tmp_path, client)
    backend.validate_njr_intent(njr(), ["txt2img"])
    result = backend.execute(Pipeline(), zimage_request(tmp_path))
    assert result is not None and Path(result.primary_path).is_file()
    (payload,) = client.payloads
    assert payload["prompt"]["5"]["inputs"]["text"] == PROMPT
    assert payload["prompt"]["8"]["inputs"]["noise_seed"] == 77
    meta = result.backend_metadata
    assert meta["model_profile"] == P.reference() and meta["graph"]["id"] == P.graph_id
    assert manager.stops == 1


def test_a_pinned_lora_is_sent_at_its_strength_without_its_tag(tmp_path: Path) -> None:
    client = client_for(loras=(f"{PIN.logical_name}.safetensors",))
    backend, _ = make_backend(tmp_path, client)
    with_lora_file(backend, PIN.sha256)
    prompt = f"{PROMPT} <lora:{PIN.logical_name}:0.6>"
    result = backend.execute(Pipeline(), zimage_request(tmp_path, prompt=prompt))
    assert result is not None
    graph = client.payloads[0]["prompt"]
    assert graph["20"]["inputs"]["strength_model"] == 0.6
    assert graph["5"]["inputs"]["text"] == PROMPT
    assert result.backend_metadata["graph"]["id"] == f"{P.graph_id}_lora_1"


def test_a_lora_file_that_is_not_the_pinned_one_sends_nothing(tmp_path: Path) -> None:
    client = client_for(loras=(f"{PIN.logical_name}.safetensors",))
    backend, _ = make_backend(tmp_path, client)
    with_lora_file(backend, "0" * 64)
    with pytest.raises(ZImageComfyProfileError, match="not the pinned file"):
        backend.execute(
            Pipeline(),
            zimage_request(tmp_path, prompt=f"{PROMPT} <lora:{PIN.logical_name}:0.6>"),
        )
    assert client.payloads == []


def test_missing_files_or_nodes_stop_the_job_and_name_what_is_missing(tmp_path: Path) -> None:
    client = client_for()
    backend, _ = make_backend(tmp_path, client, installed=False)
    with pytest.raises(ComfyImageUnavailable, match="not installed"):
        backend.execute(Pipeline(), zimage_request(tmp_path))
    client = client_for(missing_class="ModelSamplingAuraFlow")
    backend, _ = make_backend(tmp_path, client)
    with pytest.raises(ComfyImageUnavailable, match="ModelSamplingAuraFlow"):
        backend.execute(Pipeline(), zimage_request(tmp_path))
    assert client.payloads == []


@pytest.mark.parametrize(
    "changes",
    [{"stage_name": "img2img"}, {"negative_prompt": "blur"}, {"image_count": 2}, {"width": 1000}],
    ids=["stage", "negative", "count", "size"],
)
def test_a_request_outside_the_envelope_sends_nothing(tmp_path: Path, changes: dict) -> None:
    client = client_for()
    backend, _ = make_backend(tmp_path, client)
    with pytest.raises(ZImageComfyProfileError):
        backend.execute(Pipeline(), zimage_request(tmp_path, **changes))
    assert client.payloads == []


def test_the_comfy_profile_takes_no_negative_prompt() -> None:
    assert ZIMAGE_COMFY_FP8_V1.supports_negative_prompt is False
