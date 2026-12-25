"""COMFY-ZIMAGE-LEG: which engine a Z-Image Turbo job compiles for, and what is refused before the queue."""

from __future__ import annotations

from typing import Any

import pytest

from src.api import webui_runtime_identity as identity
from src.image_backends import comfy_zimage_graphs
from src.image_backends.comfy_zimage_profile import (
    ZIMAGE_COMFY_FP8_V1,
    ZIMAGE_COMFY_PROFILES,
    ZImageComfyProfileError,
)
from src.image_backends.operation_compatibility import OperationNotSupportedError
from src.pipeline.cli_njr_builder import build_cli_njr
from src.pipeline.image_admission import require_image_admission
from src.pipeline.image_engine_choice import ENGINE_CHOICE_KEY

P = ZIMAGE_COMFY_FP8_V1
FORGE_NAME = P.forge.transformer.filename
PIN = P.loras[0].logical_name


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    values = {"image_backend_default": "comfyui"}
    monkeypatch.delenv("STABLENEW_WEBUI_RUNTIME_IDENTITY", raising=False)
    monkeypatch.setattr(identity, "load_backend_settings", lambda config_manager=None: values)
    monkeypatch.setattr(comfy_zimage_graphs, "require_zimage_comfy_files", lambda profile: None)
    return values


def job(
    model: str = FORGE_NAME, prompt: str = "a lantern", backend: str = "", **section: Any
) -> Any:
    config: dict[str, Any] = {
        "txt2img": {
            "model": model,
            "seed": 5,
            "width": 1024,
            "height": 1024,
            "batch_size": 1,
            "n_iter": 1,
            **section,
        },
        "pipeline": {"txt2img_enabled": True},
    }
    if backend:
        config["backend_options"] = {"image": {"backend_id": backend}}
    return build_cli_njr(prompt=prompt, config=config, batch_size=1, run_name="x")


def runs_on(record: Any) -> tuple[str, str]:
    return record.base_model, record.backend_options["image"]["backend_id"]


@pytest.mark.parametrize("profile", ZIMAGE_COMFY_PROFILES, ids=lambda p: p.profile_id)
def test_with_comfyui_fixed_the_forge_name_runs_as_its_comfy_entry(
    engine: dict, profile: Any
) -> None:
    forge_name = profile.forge.transformer.filename
    record = job(forge_name)
    require_image_admission(record)
    assert runs_on(record) == (profile.model_name, "comfyui")
    assert record.backend_options["image"]["model_profile"] == profile.reference()
    choice = record.provenance.metadata[ENGINE_CHOICE_KEY]
    assert choice["mode"] == "fixed" and choice["model"]["chosen"] == forge_name
    (stage,) = record.stage_chain
    assert (stage.steps, stage.cfg_scale) == (9, 1.0) and record.seed == 5


@pytest.mark.parametrize("profile", ZIMAGE_COMFY_PROFILES, ids=lambda p: p.profile_id)
def test_automatic_still_picks_forge(engine: dict, profile: Any) -> None:
    engine["image_backend_default"] = "automatic"
    forge_name = profile.forge.transformer.filename
    record = job(forge_name)
    assert runs_on(record) == (forge_name, "forge_webui")
    choice = record.provenance.metadata[ENGINE_CHOICE_KEY]
    assert choice["reason"] == "Forge, because Z-Image is not proven on ComfyUI yet."


def test_forge_fixed_is_unchanged(engine: dict) -> None:
    engine["image_backend_default"] = "webui"
    assert runs_on(job()) == (FORGE_NAME, "forge_webui")


@pytest.mark.parametrize("setting", ["webui", "automatic", "comfyui"])
def test_the_comfy_entry_chosen_by_hand_runs_on_comfyui(engine: dict, setting: str) -> None:
    engine["image_backend_default"] = setting
    record = job(P.model_name)
    require_image_admission(record)
    assert runs_on(record) == (P.model_name, "comfyui")


def test_a_pinned_lora_goes_along_and_another_one_is_refused_by_name(engine: dict) -> None:
    record = job(prompt=f"a lantern <lora:{PIN}:0.6>")
    require_image_admission(record)
    assert runs_on(record)[1] == "comfyui" and PIN in record.positive_prompt
    with pytest.raises(OperationNotSupportedError, match="not_a_pinned_file.*Forge or Automatic"):
        job(prompt="a lantern <lora:not_a_pinned_file:0.6>")


def test_missing_files_are_named_and_never_fall_back_to_forge(
    engine: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing(profile: Any) -> None:
        raise ZImageComfyProfileError(f"Model missing: {profile.vae.filename}")

    monkeypatch.setattr(comfy_zimage_graphs, "require_zimage_comfy_files", missing)
    with pytest.raises(OperationNotSupportedError, match="Model missing"):
        job()
    with pytest.raises(ZImageComfyProfileError, match="Model missing"):
        require_image_admission(job(P.model_name))


def test_forges_entry_named_for_comfyui_is_refused_before_the_queue(engine: dict) -> None:
    with pytest.raises(ZImageComfyProfileError, match=r"marked \(Comfy\)"):
        require_image_admission(job(backend="comfyui"))
