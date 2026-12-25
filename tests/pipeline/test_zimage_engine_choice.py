"""COMFY-ZIMAGE-LEG: which engine a Z-Image Turbo job compiles for, and what is refused before the queue."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.api import webui_runtime_identity as identity
from src.gui.models.prompt_pack_model import PromptPackModel, PromptSlot
from src.image_backends import comfy_zimage_graphs
from src.image_backends.comfy_zimage_profile import (
    ZIMAGE_COMFY_FP8_V2,
    ZIMAGE_COMFY_PROFILES,
    ZImageComfyProfileError,
)
from src.image_backends.forge_zimage_profile import zimage_size_allowed
from src.image_backends.model_policy import resolve_model_policy
from src.image_backends.operation_compatibility import OperationNotSupportedError
from src.pipeline.cli_njr_builder import build_cli_njr
from src.pipeline.image_admission import require_image_admission
from src.pipeline.image_engine_choice import ENGINE_CHOICE_KEY, followup_engine
from src.prompting.pack_target_readiness import assess_pack_readiness
from tests.pipeline.test_animatediff_retirement import _builder, _entry

P = ZIMAGE_COMFY_FP8_V2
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


@pytest.mark.parametrize("profile", ZIMAGE_COMFY_PROFILES[-2:], ids=lambda p: p.profile_id)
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


def test_automatic_picks_comfyui_for_a_plain_picture_and_forge_for_the_rest(engine: dict) -> None:
    engine["image_backend_default"] = "automatic"
    record = job()
    require_image_admission(record)
    assert runs_on(record) == (P.model_name, "comfyui")
    choice = record.provenance.metadata[ENGINE_CHOICE_KEY]
    assert choice["model"] == {"chosen": FORGE_NAME, "runs": P.model_name}
    with_lora = job(prompt=f"a lantern <lora:{PIN}:0.6>")
    assert runs_on(with_lora) == (FORGE_NAME, "forge_webui")
    assert "LoRA" in with_lora.provenance.metadata[ENGINE_CHOICE_KEY]["reason"]
    full_precision = ZIMAGE_COMFY_PROFILES[-1].forge.transformer.filename
    not_compared = job(full_precision)
    assert runs_on(not_compared) == (full_precision, "forge_webui")
    assert "file is not proven" in not_compared.provenance.metadata[ENGINE_CHOICE_KEY]["reason"]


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


@pytest.mark.parametrize(
    ("setting", "model", "expected"),
    [
        ("webui", FORGE_NAME, (FORGE_NAME, "forge_webui")),
        ("automatic", FORGE_NAME, (P.model_name, "comfyui")),
        ("comfyui", FORGE_NAME, (P.model_name, "comfyui")),
        ("automatic", P.model_name, (P.model_name, "comfyui")),
    ],
)
def test_a_pack_compiles_to_the_same_words_and_settings_on_both_engines(
    engine: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
    model: str,
    expected: tuple[str, str],
) -> None:
    engine["image_backend_default"] = setting
    picture = {"model": model, "width": 768, "height": 1024, "steps": 30, "cfg_scale": 7}
    builder = _builder(tmp_path, {"txt2img": {**picture, "negative_prompt": "blur"}})
    monkeypatch.setattr(
        builder._config_manager, "get_global_positive_prompt", lambda: "golden hour"
    )
    (record,) = builder.build_jobs([_entry()])
    require_image_admission(record)
    assert runs_on(record) == expected
    assert record.positive_prompt == "golden hour, An angelic knight"
    assert not record.negative_prompt
    (stage,) = [stage for stage in record.stage_chain if stage.enabled]
    assert (record.width, record.height, stage.steps, stage.cfg_scale) == (768, 1024, 9, 1.0)
    assert stage.sampler_name == "Euler"


def test_a_pack_with_a_size_outside_the_range_is_marked_with_the_size_to_use() -> None:
    picture = {"model": P.model_name, "width": 570, "height": 1000}
    pack = PromptPackModel(
        name="lantern",
        slots=[PromptSlot(0, "a lantern")],
        preset_data={"txt2img": picture},
    )
    readiness = assess_pack_readiness(
        pack,
        resolve_model_policy(P.model_name),
        model_name=P.model_name,
        backend_id="comfyui",
        dirty=False,
    )
    assert readiness.size_offer is not None
    asked, use = readiness.size_offer
    assert asked == (570, 1000) and zimage_size_allowed(P.forge, *use)
    assert any("570x1000 is not supported" in line for line in readiness.refusals)


# -- the face pass and picture to picture -----------------------------------------------------------------------------


def with_face_pass(model: str = FORGE_NAME, **face: Any) -> Any:
    config: dict[str, Any] = {
        "txt2img": {"model": model, "seed": 5, "width": 1024, "height": 1024},
        "pipeline": {"txt2img_enabled": True, "adetailer_enabled": True},
        "adetailer": {"enabled": True, "adetailer_model": "face_yolov8n.pt", **face},
    }
    return build_cli_njr(prompt="a lantern", config=config, batch_size=1, run_name="x")


@pytest.mark.parametrize(
    ("setting", "model", "expected"),
    [
        ("automatic", FORGE_NAME, (FORGE_NAME, "forge_webui")),
        ("webui", FORGE_NAME, (FORGE_NAME, "forge_webui")),
        ("comfyui", FORGE_NAME, (P.model_name, "comfyui")),
        ("automatic", P.model_name, (P.model_name, "comfyui")),
    ],
)
def test_a_job_with_a_face_pass_keeps_its_recipe_on_both_engines(
    engine: dict,
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
    model: str,
    expected: tuple[str, str],
) -> None:
    monkeypatch.setattr(
        "src.image_backends.comfy_face_pass.require_detector_files", lambda settings: None
    )
    engine["image_backend_default"] = setting
    record = with_face_pass(model)
    require_image_admission(record)
    assert runs_on(record) == expected
    face = record.stage_chain[-1]
    assert (face.stage_type, face.steps, face.cfg_scale) == ("adetailer", 9, 1.0)


@pytest.mark.parametrize("stages", [("img2img",), ("adetailer",), ("img2img", "adetailer")])
def test_a_rework_named_for_comfyui_stays_there(engine: dict, stages: tuple[str, ...]) -> None:
    for setting in ("automatic", "webui", "comfyui"):
        engine["image_backend_default"] = setting
        options = {"image": {"backend_id": "comfyui", "model_profile": P.reference()}}
        assert followup_engine(options, P.model_name, stages, named=False) is None


def test_an_upscale_is_still_refused_with_the_reason(engine: dict) -> None:
    config = {
        "txt2img": {"model": P.model_name, "seed": 5, "width": 1024, "height": 1024},
        "pipeline": {"txt2img_enabled": True, "upscale_enabled": True},
        "upscale": {"enabled": True, "upscaler": "R-ESRGAN 4x+"},
    }
    with pytest.raises(
        (OperationNotSupportedError, ZImageComfyProfileError), match="upscale.*needs Forge"
    ):
        require_image_admission(
            build_cli_njr(prompt="a lantern", config=config, batch_size=1, run_name="x")
        )
