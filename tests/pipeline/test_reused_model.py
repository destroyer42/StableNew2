"""Settings used again: the PC and the phone start from one model name, the one that was chosen."""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.api import webui_runtime_identity as identity
from src.app.phone_control.item_settings import image_settings
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.recipes import RecipeHandler, _picture
from src.app.review_gateway_protocol import ControlRequest
from src.generation_profiles.identity import ModelIdentityResolver
from src.generation_profiles.service import GenerationProfileService
from src.generation_profiles.store import GenerationProfileStore
from src.gui.controllers.learning_controller import LearningController
from src.image_backends import comfy_klein_graphs
from src.image_backends.image_backend_types import normalize_image_backend_options
from src.pipeline.image_engine_choice import followup_engine
from src.pipeline.reprocess_config import extract_reprocess_baseline
from src.review.workspace_io import load_image_context
from src.utils.image_metadata import extract_embedded_metadata, resolve_model_vae_fields
from tests.helpers.klein_comfy_files import install_klein_files
from tests.image_backends.test_comfy_klein_profile import (
    FakeComfyClient,
    Pipeline,
    make_backend,
    object_info,
    request,
    system_stats,
)

FORGE = "flux-2-klein-4b-fp8.safetensors"
COMFY = "flux-2-klein-4b-fp8-comfy.safetensors"
AUTOMATIC = {
    "image_engine_choice": {
        "mode": "automatic",
        "engine": "comfyui",
        "reason": "x",
        "model": {"chosen": FORGE, "runs": COMFY},
    }
}
ON_FORGE = {"image_engine_choice": {"mode": "automatic", "engine": "forge_webui", "reason": "x"}}


def comfy_picture(tmp_path: Path, provenance: dict[str, Any]) -> Path:
    client = FakeComfyClient(info=object_info(), stats=system_stats(), image_size=(1024, 1024))
    backend, _manager = make_backend(tmp_path, client)
    made = backend.execute(
        Pipeline(), request(tmp_path, context_metadata={"provenance": provenance})
    )
    assert made is not None and made.primary_path
    return Path(made.primary_path)


def recorded(path: Path) -> dict[str, Any]:
    return dict(extract_embedded_metadata(path).payload or {})


@pytest.mark.parametrize(
    ("provenance", "expected"),
    [(AUTOMATIC, FORGE), ({}, COMFY)],
    ids=["automatic", "picked by hand or an old record"],
)
def test_a_comfyui_picture_gives_the_pc_and_the_phone_the_same_model(
    tmp_path: Path, provenance: dict[str, Any], expected: str
) -> None:
    path = comfy_picture(tmp_path, provenance)
    baseline = extract_reprocess_baseline(path, parent_model=lambda job_id: "")
    host = SimpleNamespace(gateway_recorded=recorded)
    recipe = _picture(SimpleNamespace(host=host), path, "another_model")  # type: ignore[arg-type]
    assert baseline["model"] == recipe[1] == expected
    assert load_image_context(path).model == expected
    # What actually ran stays recorded as it was.
    assert resolve_model_vae_fields(recorded(path))[0] == COMFY


@pytest.mark.parametrize(
    ("model", "metadata", "expected"),
    [
        (COMFY, AUTOMATIC, FORGE),
        (COMFY, {}, COMFY),
        (COMFY, {"image_engine_choice": {"model": "unreadable"}}, COMFY),
        (FORGE, ON_FORGE, FORGE),
        (FORGE, {}, FORGE),
    ],
)
def test_the_phone_shows_the_model_to_use_again(
    model: str, metadata: dict[str, Any], expected: str
) -> None:
    job = {
        "stages": [{"stage_type": "txt2img", "enabled": True, "model": model}],
        "workload": {"config": {}, "positive_prompt": "a lantern"},
        "provenance": {"metadata": metadata},
    }
    assert image_settings(job)["model"] == expected.removesuffix(".safetensors")


# -- the picture engine fixed to ComfyUI (KLEIN-REUSE-FIXED-COMFY) -------------------------------------------------------

KLEIN_9B = "flux-2-klein-9b-fp8.safetensors"
RECIPE = {
    "steps": 4,
    "cfg_scale": 1.0,
    "sampler_name": "Euler",
    "scheduler": "Beta",
    "width": 1024,
    "height": 1024,
}


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, str]:
    values = {"image_backend_default": "comfyui"}
    monkeypatch.delenv("STABLENEW_WEBUI_RUNTIME_IDENTITY", raising=False)
    monkeypatch.setattr(identity, "load_backend_settings", lambda config_manager=None: values)
    install_klein_files(monkeypatch, tmp_path / "comfy")
    return values


def made_on_forge(
    model: str = FORGE, *, stage: str = "txt2img", prompt: str = "a lantern", **changed: Any
) -> dict[str, Any]:
    config = {**RECIPE, "model": model, "prompt": prompt, **changed}
    return {
        "generation": {"model": model, **config},
        "stage_manifest": {
            "stage": stage,
            "model": model,
            "final_prompt": prompt,
            "config": config,
        },
    }


def phone_recipe(payload: dict[str, Any], target: str = "run_pack") -> tuple[str, str]:
    host = SimpleNamespace(gateway_recorded=lambda _path: payload)
    context = SimpleNamespace(host=host)
    _values, model, note = _picture(context, Path("p.png"), target)  # type: ignore[arg-type]
    return model, note


@pytest.mark.parametrize("target", ["txt2img", "prompt_edit", "run_pack"])
def test_with_comfyui_fixed_a_new_picture_uses_the_comfyui_entry(engine: dict, target: str) -> None:
    assert phone_recipe(made_on_forge(), target) == (COMFY, "")
    # The ComfyUI entry itself is what a picture made there records: nothing to translate.
    assert phone_recipe(made_on_forge(COMFY), target) == (COMFY, "")


@pytest.mark.parametrize("setting", ["webui", "automatic"])
def test_with_forge_or_automatic_the_forge_name_is_kept(engine: dict, setting: str) -> None:
    engine["image_backend_default"] = setting
    assert phone_recipe(made_on_forge()) == (FORGE, "")
    assert phone_recipe(made_on_forge(KLEIN_9B, steps=30)) == (KLEIN_9B, "")


@pytest.mark.parametrize(
    ("payload", "words"),
    [
        (made_on_forge(KLEIN_9B), "no ComfyUI version of this Klein model"),
        (made_on_forge(steps=8), "runs exactly 4 steps"),
        (made_on_forge(cfg_scale=3.5), "runs exactly CFG 1"),
        (made_on_forge(width=830), "size 830x1024 is not supported"),
        (made_on_forge(stage="img2img"), "cannot edit a picture"),
    ],
    ids=["9b", "steps", "cfg", "size", "edit"],
)
def test_what_comfyui_cannot_take_keeps_the_name_and_says_why(
    engine: dict, payload: dict[str, Any], words: str
) -> None:
    model, note = phone_recipe(payload)
    assert model == payload["stage_manifest"]["model"]
    assert words in note and "picture engine" in note and note.count(". ") == 0


def test_a_recorded_lora_goes_to_the_comfyui_entry(engine: dict) -> None:
    # KLEIN-V8-PROOF: selecting Klein on ComfyUI freezes the version that takes a LoRA.
    assert phone_recipe(made_on_forge(prompt="a lantern <lora:glow:0.8>")) == (COMFY, "")


def test_a_recorded_negative_prompt_goes_to_the_comfyui_entry(engine: dict) -> None:
    # KLEIN-NAG-DEFAULT: ComfyUI's Klein takes a negative prompt, so a recorded one no longer keeps the Forge name.
    assert phone_recipe(made_on_forge(negative_prompt="blur")) == (COMFY, "")


def test_missing_comfyui_files_keep_the_name_and_say_why(
    engine: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def none_set() -> Any:
        raise ValueError("no StableNew-managed ComfyUI launch configuration is set")

    monkeypatch.setattr(comfy_klein_graphs, "comfy_model_folders", none_set)
    model, note = phone_recipe(made_on_forge())
    assert model == FORGE and "model folders" in note


def test_another_model_family_is_left_alone(engine: dict) -> None:
    assert phone_recipe(made_on_forge("sdxl_base.safetensors", steps=30)) == (
        "sdxl_base.safetensors",
        "",
    )


def test_work_on_an_existing_picture_keeps_the_forge_name(engine: dict, tmp_path: Path) -> None:
    """Those passes move to Forge by themselves; ComfyUI's Klein entry only makes new pictures."""

    payload = made_on_forge()
    assert phone_recipe(payload, "another_model") == (FORGE, "")
    job = {
        "stages": [{"stage_type": "txt2img", "enabled": True, "model": FORGE}],
        "workload": {"config": {}, "positive_prompt": "a lantern"},
        "provenance": {"metadata": {}},
    }
    assert image_settings(job)["model"] == FORGE.removesuffix(".safetensors")
    path = comfy_picture(tmp_path, AUTOMATIC)  # recorded under the ComfyUI name, chosen as Forge
    assert extract_reprocess_baseline(path, parent_model=lambda _job: "")["model"] == FORGE
    assert load_image_context(path).model == FORGE
    learning = LearningController._extract_reprocess_baseline_from_image(None, path)  # type: ignore[arg-type]
    assert learning["model"] == FORGE
    options = normalize_image_backend_options(None, model_name=FORGE)
    assert options["image"]["backend_id"] == "comfyui"
    moved = followup_engine(options, FORGE, ("img2img",), named=False)
    assert moved is not None and moved.engine == "forge_webui"


def test_the_recipe_preview_tells_the_phone_why(engine: dict, tmp_path: Path) -> None:
    root = tmp_path / "output"
    root.mkdir()
    Image.new("RGB", (8, 8)).save(root / "pic.png")
    digest = hashlib.sha256((root / "pic.png").read_bytes()).hexdigest()
    ledger = SimpleNamespace(
        published=lambda _id: {"rel_path": "pic.png", "state": "published", "sha256": digest},
        file_digest=lambda _id, _sha: digest,
    )
    payload = made_on_forge(steps=8)
    # This bare host offers no sampler lists, so the picture records none.
    del (
        payload["stage_manifest"]["config"]["sampler_name"],
        payload["stage_manifest"]["config"]["scheduler"],
    )
    host = SimpleNamespace(gateway_recorded=lambda _path: payload)
    context = ControlContext(host=host, output_root=root, ledger=ledger)  # type: ignore[arg-type]
    service = GenerationProfileService(
        GenerationProfileStore(tmp_path / "profiles"), ModelIdentityResolver()
    )
    request = ControlRequest(
        "recipe_save",
        "prepare",
        {"recipe": None},
        {
            "name": "Lantern",
            "for": "run_pack",
            "values": {"steps": 8},
            "item": {"library_id": "l", "sha256": digest},
        },
        settings_version=1,
    )
    compiled = RecipeHandler(service=lambda _context: service).compile(
        context, request, None, lambda: 7
    )
    assert any("runs exactly 4 steps" in line for line in compiled.lines)
