"""COMFY-CHOOSER: "Automatic" picks ComfyUI only for proven work, once, at compile time, and saves why."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image

from src.api import webui_runtime_identity as identity
from src.assets.compatibility import (
    CompatibilityProfile,
    CompatibilityStatus,
    ModelFamily,
)
from src.controller.recipe_extras_service import preview_failed
from src.gui_v2.history_compare_model import recipe_differences
from src.image_backends import comfy_klein_graphs, model_policy
from src.image_backends.comfy_klein_profile import KleinComfyProfileError
from src.image_backends.comfy_qwen_image_profile import QWEN_IMAGE_21_PROFILE_V1
from src.image_backends.image_backend_types import configured_image_backend_id
from src.image_backends.operation_compatibility import (
    STAGE_UNSUPPORTED,
    OperationAssessment,
    OperationNotSupportedError,
    OperationProblem,
)
from src.pipeline import image_engine_choice as choice
from src.pipeline import lora_presence
from src.pipeline.cli_njr_builder import build_cli_njr
from src.pipeline.image_admission import require_image_admission
from src.pipeline.image_engine_choice import (
    BASE,
    ENGINE_CHOICE_KEY,
    PROVEN_ON_COMFYUI,
    ProvenFeature,
)
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.njr_compiler import NjrDerivation, derive_njr, with_automatic_engine
from src.pipeline.reprocess_builder import ReprocessJobBuilder
from tests.helpers.klein_comfy_files import install_klein_files
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config
from tests.pipeline.test_animatediff_retirement import _builder, _entry

MODEL = "juggernaut.safetensors"
PLAIN = frozenset({ProvenFeature("sdxl", "txt2img", BASE)})
FORGE = {"image": {"backend_id": "forge_webui"}}


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    monkeypatch.delenv("STABLENEW_WEBUI_RUNTIME_IDENTITY", raising=False)
    values: dict[str, Any] = {"image_backend_default": "automatic"}
    monkeypatch.setattr(identity, "load_backend_settings", lambda config_manager=None: values)
    sdxl = CompatibilityProfile(CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ())
    unknown = CompatibilityProfile(CompatibilityStatus.UNKNOWN, None, ())
    monkeypatch.setattr(
        model_policy.RegistryFamilyLookup,
        "__call__",
        lambda self, name: sdxl if name == MODEL else unknown,
    )
    return values


@pytest.fixture
def plain_is_proven(monkeypatch: pytest.MonkeyPatch, settings: dict[str, Any]) -> dict[str, Any]:
    monkeypatch.setattr(choice, "PROVEN_ON_COMFYUI", PLAIN)
    return settings


def job(**overrides: Any) -> NormalizedJobRecord:
    values: dict[str, Any] = {
        "base_model": MODEL,
        "stage_chain": [make_stage_config(model=MODEL)],
        "backend_options": FORGE,
        "width": 1024,
        "height": 1024,
        **overrides,
    }
    return make_pipeline_njr(**values)


def engine(record: NormalizedJobRecord) -> str:
    return record.workload.backend_options["image"]["backend_id"]


def reason(record: NormalizedJobRecord) -> str:
    saved = record.provenance.metadata[ENGINE_CHOICE_KEY]
    assert saved["mode"] == "automatic" and saved["engine"] == engine(record)
    return saved["reason"]


def cli(**txt2img: Any) -> NormalizedJobRecord:
    base = {"model": MODEL, "steps": 20, "cfg_scale": 6.0, "sampler_name": "Euler a"}
    return build_cli_njr(
        prompt="a cat",
        config={"txt2img": {**base, "width": 1024, "height": 1024, **txt2img}},
        batch_size=1,
    )


def pc_run(**config: Any) -> NormalizedJobRecord:
    base = {
        "model": MODEL,
        "prompt": "a cat",
        "steps": 20,
        "sampler_name": "Euler a",
        "width": 1024,
        "height": 1024,
    }
    return JobBuilderV2().build_jobs(base_config={**base, **config})[0]


# -- the list --------------------------------------------------------------------------------------------------------


def test_the_shipped_list_holds_text_to_image_only(settings: dict) -> None:
    assert PROVEN_ON_COMFYUI == {
        ProvenFeature("flux2_klein", "txt2img", BASE),
        ProvenFeature("flux2_klein", "txt2img", "negative_prompt"),
        ProvenFeature("sdxl", "txt2img", BASE),
        ProvenFeature("sdxl", "txt2img", "negative_prompt"),
        ProvenFeature("sdxl", "txt2img", "lora"),
        ProvenFeature("sdxl", "txt2img", "seed_variation"),
        ProvenFeature("z_image", "txt2img", BASE),
    }
    plain = with_automatic_engine(job(), proven=PROVEN_ON_COMFYUI)
    assert engine(plain) == "comfyui"
    chain = [make_stage_config(model=MODEL), make_stage_config("adetailer", model=MODEL)]
    with_face_pass = with_automatic_engine(job(stage_chain=chain), proven=PROVEN_ON_COMFYUI)
    assert engine(with_face_pass) == "forge_webui"
    assert "not proven" in reason(with_face_pass) and "face pass" in reason(with_face_pass)


def test_a_job_naming_a_lora_that_is_not_on_the_pc_stays_on_forge(
    settings: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ComfyUI fails such a job; Forge leaves the LoRA out and makes the picture."""

    (tmp_path / "detail.safetensors").write_bytes(b"")
    monkeypatch.setattr(lora_presence, "lora_folders", lambda: (tmp_path,))
    here = with_automatic_engine(job(positive_prompt="a cat <lora:detail:0.8>"))
    gone = with_automatic_engine(job(positive_prompt="a cat <lora:detail:0.8> <lora:lost:0.5>"))
    assert engine(here) == "comfyui"
    assert engine(gone) == "forge_webui"
    assert "lost" in reason(gone) and "detail" not in reason(gone)


def test_a_job_whose_every_feature_is_listed_goes_to_comfyui(settings: dict) -> None:
    chosen = with_automatic_engine(job(), proven=PLAIN)
    assert engine(chosen) == "comfyui" and reason(chosen).startswith("ComfyUI, because")


@pytest.mark.parametrize(
    ("overrides", "words"),
    [
        ({"positive_prompt": "a cat <lora:detail:0.8>"}, "LoRA"),
        ({"positive_prompt": "a cat <embedding:nice>"}, "embedding"),
        ({"negative_prompt": "blurry"}, "negative prompt"),
        ({"images_per_prompt": 2}, "several images"),
        ({"stages": ("adetailer",)}, "face pass"),
        ({"stages": ("upscale",)}, "upscale"),
        ({"stages": ("img2img",)}, "image to image"),
        ({"extra": {"enable_hr": True}}, "hires fix"),
        ({"extra": {"hires_fix": {"enabled": True}}}, "hires fix"),
        ({"extra": {"refiner_enabled": True}}, "refiner"),
        ({"extra": {"controlnet_units": [{"kind": "pose"}]}}, "ControlNet"),
        ({"config": {"openpose_conditioning": {"image": "x"}}}, "ControlNet"),
        ({"extra": {"subseed_strength": 0.2}}, "seed variation"),
        ({"extra": {"alwayson_scripts": {"x": {}}}}, "extension scripts"),
        ({"extra": {"brand_new_thing_enabled": True}}, "brand new thing"),
        ({"config": {"brand_new_block": {"enabled": True}}}, "brand new block"),
    ],
)
def test_each_unlisted_feature_goes_to_forge_and_is_named(
    settings: dict, overrides: dict[str, Any], words: str
) -> None:
    values = dict(overrides)
    stages = values.pop("stages", ())
    extra = values.pop("extra", {})
    chain = [make_stage_config(model=MODEL, extra=extra)]
    chain += [make_stage_config(name, model=MODEL) for name in stages]
    chosen = with_automatic_engine(job(stage_chain=chain, **values), proven=PLAIN)
    assert engine(chosen) == "forge_webui"
    assert words in reason(chosen) and "text to image" not in reason(chosen)


def test_switched_off_and_planning_only_settings_are_not_features(settings: dict) -> None:
    config = {
        "matrix": {"enabled": True},
        "hires_fix": {"enabled": False},
        "pipeline": {"txt2img_enabled": True, "upscale_enabled": False},
        "subseed_strength": 0.0,
        "batch_size": 1,
        "hypernetwork": "None",
        "vae": "Automatic",
    }
    assert engine(with_automatic_engine(job(config=config), proven=PLAIN)) == "comfyui"


def test_an_unknown_model_goes_to_forge(settings: dict) -> None:
    unknown = job(
        base_model="mystery.safetensors",
        stage_chain=[make_stage_config(model="mystery.safetensors")],
    )
    chosen = with_automatic_engine(unknown, proven=PLAIN)
    assert engine(chosen) == "forge_webui" and "not known" in reason(chosen)


def test_a_listed_job_comfyui_itself_refuses_goes_to_forge(settings: dict) -> None:
    chosen = with_automatic_engine(job(positive_prompt="a [cat:dog:0.5]"), proven=PLAIN)
    assert engine(chosen) == "forge_webui" and "ComfyUI cannot take this job" in reason(chosen)


def test_a_model_file_set_up_for_forge_stays_there(settings: dict) -> None:
    options = {"image": {"backend_id": "forge_webui", "model_profile": {"id": "x", "version": 1}}}
    chosen = with_automatic_engine(job(backend_options=options), proven=PLAIN)
    assert (
        engine(chosen) == "forge_webui" and reason(chosen) == "This model file runs only on Forge."
    )


# -- Klein 4B: another name on ComfyUI ---------------------------------------------------------------------------------

KLEIN = "flux-2-klein-4b-fp8.safetensors"
KLEIN_COMFY = "flux-2-klein-4b-fp8-comfy.safetensors"
KLEIN_PLAIN = frozenset({ProvenFeature("flux2_klein", "txt2img", BASE)})


@pytest.fixture
def klein_files(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Path]:
    return install_klein_files(monkeypatch, tmp_path / "comfy")


@pytest.fixture
def klein_is_proven(
    monkeypatch: pytest.MonkeyPatch, settings: dict[str, Any], klein_files: dict[str, Path]
) -> dict[str, Any]:
    monkeypatch.setattr(choice, "PROVEN_ON_COMFYUI", KLEIN_PLAIN)
    return settings


def profile_id(record: NormalizedJobRecord) -> str:
    return record.workload.backend_options["image"]["model_profile"]["id"]


def names(record: NormalizedJobRecord) -> Any:
    return record.provenance.metadata[ENGINE_CHOICE_KEY].get("model")


@pytest.mark.parametrize("negative", ["", "thick fog"])
def test_klein_goes_to_comfyui_with_the_shipped_list(
    settings: dict, klein_files: dict[str, Path], tmp_path: Path, negative: str
) -> None:
    pack = {"txt2img": {"model": KLEIN, "width": 1024, "height": 1024, "negative_prompt": negative}}
    (record,) = _builder(tmp_path, pack).build_jobs([_entry()])
    assert (engine(record), record.base_model) == ("comfyui", KLEIN_COMFY), reason(record)
    assert negative in record.negative_prompt
    require_image_admission(record)


def test_klein_9b_stays_on_forge_with_the_shipped_list(
    settings: dict, klein_files: dict[str, Path]
) -> None:
    model = "flux-2-klein-9b-fp8.safetensors"
    built = cli(model=model)
    assert (engine(built), built.base_model) == ("forge_webui", model), reason(built)


@pytest.mark.parametrize("build", [cli, pc_run])
def test_proven_klein_goes_to_comfyui_under_its_name_there(
    klein_is_proven: dict, build: Any
) -> None:
    built = build(model=KLEIN)
    assert engine(built) == "comfyui" and reason(built).startswith("ComfyUI, because")
    assert built.base_model == KLEIN_COMFY and profile_id(built) == "flux2_klein_4b_fp8_comfy"
    assert KLEIN not in str(built.workload.config) + str(built.stages)
    assert names(built) == {"chosen": KLEIN, "runs": KLEIN_COMFY}
    require_image_admission(built)  # the queue takes it: a switched-off optimizer is no obstacle


def test_a_klein_prompt_pack_job_maps_too(klein_is_proven: dict, tmp_path: Any) -> None:
    pack = {"txt2img": {"model": KLEIN, "width": 1024, "height": 1024}}
    (record,) = _builder(tmp_path, pack).build_jobs([_entry()])
    assert (engine(record), record.base_model) == ("comfyui", KLEIN_COMFY), reason(record)
    require_image_admission(record)


@pytest.mark.parametrize(
    "model", ["flux-2-klein-9b-fp8.safetensors", "flux-2-klein-4b-fp8-mine.safetensors"]
)
def test_other_flux_files_never_map(klein_is_proven: dict, model: str) -> None:
    chosen = with_automatic_engine(
        job(base_model=model, stage_chain=[make_stage_config(model=model)])
    )
    assert engine(chosen) == "forge_webui" and chosen.base_model == model


def test_klein_with_a_lora_or_a_source_picture_stays_on_forge(klein_is_proven: dict) -> None:
    built = cli(model=KLEIN)
    lora = replace(built.workload, positive_prompt="a cat <lora:detail:0.8>")
    edit = replace(built.workload, input_image_paths=("in.png",))
    for workload in (lora, edit):
        # Changed settings start from the model that was chosen, not from its ComfyUI name.
        derived = with_automatic_engine(replace(built, workload=workload))
        assert engine(derived) == "forge_webui" and derived.base_model == KLEIN
        assert profile_id(derived) == "flux2_klein_4b_fp8" and names(derived) is None


def test_klein_on_an_engine_named_by_hand_is_not_mapped(klein_is_proven: dict) -> None:
    built = pc_run(model=KLEIN, backend_options=FORGE)
    assert engine(built) == "forge_webui" and built.base_model == KLEIN
    assert ENGINE_CHOICE_KEY not in built.provenance.metadata


def test_a_klein_replay_keeps_its_engine_and_names(klein_is_proven: dict) -> None:
    on_comfy = NormalizedJobRecord.from_dict(cli(model=KLEIN).to_dict())
    choice.PROVEN_ON_COMFYUI = frozenset()  # the fixture's monkeypatch restores it
    on_forge = NormalizedJobRecord.from_dict(cli(model=KLEIN).to_dict())
    choice.PROVEN_ON_COMFYUI = KLEIN_PLAIN
    for saved in (on_comfy, on_forge):
        again = derive_njr(saved, NjrDerivation(job_id="again"))
        assert again.workload == saved.workload and again.stages == saved.stages
        assert names(again) == names(saved)


@pytest.mark.parametrize(
    ("role", "words"),
    [("diffusion_model", "model"), ("text_encoder", "text encoder"), ("vae", "VAE")],
)
@pytest.mark.parametrize("renamed", [True, False])
def test_a_missing_or_wrong_klein_file_keeps_the_job_on_forge(
    klein_is_proven: dict, klein_files: dict[str, Path], role: str, words: str, renamed: bool
) -> None:
    # ComfyUI chosen by hand, through Klein's own ComfyUI entry in the model list.
    recipe = {"steps": 4, "cfg_scale": 1.0, "sampler_name": "euler", "scheduler": "beta"}
    by_hand = pc_run(model=KLEIN_COMFY, **recipe)
    assert ENGINE_CHOICE_KEY not in by_hand.provenance.metadata or names(by_hand) is None
    require_image_admission(by_hand)
    file = klein_files[role]
    if renamed:
        file.rename(file.with_name("mine-" + file.name))
        problem = f"ComfyUI does not have these Klein files: {words} {file.name}."
    else:
        file.write_bytes(b"cut short")
        problem = f"These Klein files have the wrong size: {words} {file.name}."
    built = cli(model=KLEIN)
    assert engine(built) == "forge_webui" and built.base_model == KLEIN and names(built) is None
    assert reason(built) == f"Forge, because ComfyUI cannot take this job: {problem}"
    with pytest.raises(ValueError) as refused:
        require_image_admission(by_hand)
    assert str(refused.value) == problem


def test_without_a_comfyui_setup_klein_stays_on_forge(
    klein_is_proven: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    def none_set() -> Any:
        raise ValueError("no StableNew-managed ComfyUI launch configuration is set")

    monkeypatch.setattr(comfy_klein_graphs, "comfy_model_folders", none_set)
    built = cli(model=KLEIN)
    assert engine(built) == "forge_webui" and "cannot read ComfyUI's model folders" in reason(built)


# -- the submit paths ------------------------------------------------------------------------------------------------


def test_the_setting_is_never_an_engine_identity(settings: dict) -> None:
    assert configured_image_backend_id() == "forge_webui"
    settings["webui_runtime_identity"] = "a1111_webui"
    assert configured_image_backend_id() == "a1111_webui"


@pytest.mark.parametrize("build", [cli, pc_run])
def test_a_built_job_is_stamped_with_the_real_engine(plain_is_proven: dict, build: Any) -> None:
    assert engine(build()) == "comfyui" and reason(build())
    with_hires = build(hires_fix={"enabled": True}, enable_hr=True)
    assert engine(with_hires) == "forge_webui" and "hires fix" in reason(with_hires)


def test_a_prompt_pack_job_is_chosen_from_its_real_default_settings(
    plain_is_proven: dict, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    pack = {"txt2img": {"model": MODEL, "width": 1024, "height": 1024, "negative_prompt": ""}}
    (record,) = _builder(tmp_path, pack).build_jobs([_entry()])
    assert engine(record) == "forge_webui"  # a default negative prompt is not listed here
    assert reason(record).endswith(
        "for this model type: negative prompt."
    )  # the optimizer runs on both

    defaults = {ProvenFeature("sdxl", "txt2img", "negative_prompt")}
    monkeypatch.setattr(choice, "PROVEN_ON_COMFYUI", PLAIN | defaults)
    (record,) = _builder(tmp_path, pack).build_jobs([_entry()])
    assert engine(record) == "comfyui"
    (record,) = _builder(tmp_path, pack).build_jobs([_entry({"txt2img": True, "upscale": True})])
    assert engine(record) == "forge_webui" and "upscale" in reason(record)


@pytest.mark.parametrize("setting", ["webui", "comfyui"])
def test_the_other_settings_choose_nothing_and_record_nothing(
    plain_is_proven: dict, setting: str
) -> None:
    plain_is_proven["image_backend_default"] = setting
    built = cli()
    assert engine(built) == ("comfyui" if setting == "comfyui" else "forge_webui")
    assert ENGINE_CHOICE_KEY not in built.provenance.metadata


def test_an_engine_named_by_hand_wins(plain_is_proven: dict) -> None:
    built = pc_run(backend_options=FORGE)
    assert engine(built) == "forge_webui" and ENGINE_CHOICE_KEY not in built.provenance.metadata


def test_a_model_that_needs_comfyui_keeps_going_there(settings: dict) -> None:
    record = job(
        base_model=QWEN_IMAGE_21_PROFILE_V1.model_name,
        stage_chain=[make_stage_config(model=QWEN_IMAGE_21_PROFILE_V1.model_name)],
        backend_options={"image": {"backend_id": "comfyui"}},
    )
    chosen = with_automatic_engine(record)
    assert engine(chosen) == "comfyui" and reason(chosen) == "This model runs only on ComfyUI."


def test_a_reprocess_job_goes_to_forge_with_its_reason(
    plain_is_proven: dict, tmp_path: Any
) -> None:
    image = tmp_path / "in.png"
    image.write_bytes(b"x")
    record = ReprocessJobBuilder().build_reprocess_job(
        input_image_paths=[str(image)], stages=["upscale"], config={"model": MODEL}
    )
    assert engine(record) == "forge_webui" and "upscale" in reason(record)


# -- saved with the job ----------------------------------------------------------------------------------------------


def test_the_choice_survives_saving_and_a_replay_never_chooses_again(plain_is_proven: dict) -> None:
    built = cli()
    restored = NormalizedJobRecord.from_dict(built.to_dict())
    assert engine(restored) == "comfyui" and reason(restored) == reason(built)
    choice.PROVEN_ON_COMFYUI = frozenset()  # the fixture's monkeypatch restores it
    assert engine(derive_njr(restored, NjrDerivation(job_id="again"))) == "comfyui"


def test_changed_settings_choose_again_only_for_an_automatic_job(plain_is_proven: dict) -> None:
    built = cli()
    changed = replace(built.workload, positive_prompt="a cat <lora:detail:0.8>")
    derived = derive_njr(built, NjrDerivation(job_id="new", workload=changed, fresh=True))
    assert engine(derived) == "forge_webui" and "LoRA" in reason(derived)

    by_hand = job(backend_options={"image": {"backend_id": "comfyui"}})
    kept = derive_njr(by_hand, NjrDerivation(job_id="new", fresh=True))
    assert engine(kept) == "comfyui" and ENGINE_CHOICE_KEY not in kept.provenance.metadata


def test_an_old_job_without_a_reason_loads_and_replays_unchanged(settings: dict) -> None:
    old = NormalizedJobRecord.from_dict(job().to_dict())
    replayed = derive_njr(old, NjrDerivation(job_id="again"))
    assert (
        replayed.workload == old.workload and ENGINE_CHOICE_KEY not in replayed.provenance.metadata
    )


def test_a_video_job_is_left_alone() -> None:
    record = Mock(workload_kind="video")
    assert with_automatic_engine(record) is record


def test_the_job_comparison_shows_the_choice_beside_the_engine(settings: dict) -> None:
    old, new = job().to_dict(), with_automatic_engine(job()).to_dict()
    rows = {row.field: row for row in recipe_differences(old, new)}
    assert rows["Backend chosen by"].child == "automatic"
    assert rows["Why this backend"].child.startswith("ComfyUI, because")


# KLEIN-REUSE-OLD-RECIPES: with ComfyUI fixed in Settings, the Forge Klein name of a recipe, pack or model list.


@pytest.fixture
def comfy_fixed(settings: dict[str, Any], klein_files: dict[str, Path]) -> dict[str, Any]:
    settings["image_backend_default"] = "comfyui"
    return settings


@pytest.mark.parametrize("build", [cli, pc_run])
def test_comfyui_fixed_runs_the_forge_klein_name_on_the_comfyui_entry(
    comfy_fixed: dict, build: Any
) -> None:
    built = build(model=KLEIN)
    assert engine(built) == "comfyui" and built.base_model == KLEIN_COMFY
    assert profile_id(built) == "flux2_klein_4b_fp8_comfy"
    assert KLEIN not in str(built.workload.config) + str(built.stages)
    saved = built.provenance.metadata[ENGINE_CHOICE_KEY]
    assert saved["mode"] == "fixed" and KLEIN in saved["reason"] and KLEIN_COMFY in saved["reason"]
    assert names(built) == {"chosen": KLEIN, "runs": KLEIN_COMFY}
    require_image_admission(built)
    fresh = derive_njr(built, NjrDerivation(job_id="new", fresh=True))
    assert (engine(fresh), fresh.base_model) == ("comfyui", KLEIN_COMFY)


def test_comfyui_fixed_translates_a_klein_prompt_pack_job(
    comfy_fixed: dict, tmp_path: Path
) -> None:
    pack = {"txt2img": {"model": KLEIN, "width": 1024, "height": 1024}}
    (record,) = _builder(tmp_path, pack).build_jobs([_entry()])
    assert (engine(record), record.base_model) == ("comfyui", KLEIN_COMFY)


@pytest.mark.parametrize(
    ("changed", "words"),
    [
        ({"model": "flux-2-klein-9b-fp8.safetensors"}, "no ComfyUI version"),
        ({"model": "flux-2-klein-4b-fp8-mine.safetensors"}, "no ComfyUI version"),
        ({"model": KLEIN, "width": 650, "height": 650}, "size 650x650 is not supported"),
    ],
)
def test_comfyui_fixed_refuses_what_it_cannot_run_and_says_why(
    comfy_fixed: dict, changed: dict, words: str
) -> None:
    with pytest.raises(OperationNotSupportedError, match=words) as refused:
        pc_run(**changed)
    assert "Forge or Automatic. Nothing was queued" in str(refused.value)


def test_comfyui_fixed_refuses_a_klein_lora_that_is_not_proven_to_fit(comfy_fixed: dict) -> None:
    with pytest.raises(KleinComfyProfileError, match="LoRA 'detail' is not verified"):
        pc_run(model=KLEIN, prompt="a cat <lora:detail:0.8>")


def test_comfyui_fixed_refuses_missing_klein_files(
    comfy_fixed: dict, klein_files: dict[str, Path]
) -> None:
    klein_files["vae"].unlink()
    with pytest.raises(OperationNotSupportedError, match="VAE"):
        cli(model=KLEIN)


def test_the_klein_name_is_left_alone_with_forge_fixed(
    settings: dict, klein_files: dict[str, Path]
) -> None:
    settings["image_backend_default"] = "webui"
    built = cli(model=KLEIN)
    assert built.base_model == KLEIN and engine(built) != "comfyui"


@pytest.mark.parametrize("stage", ["img2img", "upscale"])
def test_comfyui_fixed_still_reworks_a_forge_klein_picture_on_forge(
    comfy_fixed: dict, tmp_path: Path, stage: str
) -> None:
    picture = tmp_path / "in.png"
    Image.new("RGB", (1024, 1024)).save(picture)
    reworked = ReprocessJobBuilder().build_reprocess_job(
        [str(picture)], [stage], config={"model": KLEIN}
    )
    assert engine(reworked) == "forge_webui" and reworked.base_model == KLEIN


@pytest.mark.parametrize("from_phone", [True, False])
def test_the_refusal_reaches_a_phone_pack_run_and_leaves_the_pc_preview_empty(
    from_phone: bool,
) -> None:
    error = OperationNotSupportedError(
        OperationAssessment("x", False, (OperationProblem(STAGE_UNSUPPORTED, "why not"),))
    )
    policy = (("recipe_extras", None),) if from_phone else ()
    request = SimpleNamespace(global_policy=policy)
    if not from_phone:
        assert preview_failed(request, error) == []  # the PC shows the build record's error
        return
    with pytest.raises(OperationNotSupportedError, match="why not"):
        preview_failed(request, error)


@pytest.mark.parametrize("setting", ["webui", "comfyui"])
def test_a_forge_klein_name_keeps_negative_words_only_where_comfyui_runs_it(
    settings: dict, klein_files: dict[str, Path], tmp_path: Path, setting: str
) -> None:
    """KLEIN-FORGE-NAME-NEGATIVE: ComfyUI takes a negative prompt; Forge's Klein does not."""

    settings["image_backend_default"] = setting
    pack = {
        "txt2img": {"model": KLEIN, "width": 1024, "height": 1024, "negative_prompt": "thick fog"}
    }
    (record,) = _builder(tmp_path, pack).build_jobs([_entry()])

    assert record.base_model == (KLEIN_COMFY if setting == "comfyui" else KLEIN)
    assert ("thick fog" in record.negative_prompt) is (setting == "comfyui")


@pytest.mark.parametrize("proven", ["nothing", "plain", "negative"])
def test_automatic_keeps_the_negative_words_of_a_forge_klein_name_when_comfyui_is_picked(
    settings: dict,
    klein_files: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    proven: str,
) -> None:
    """LORA-FITS-LEFT: the engine is picked after the words are written, so both must agree in the end."""

    words = ProvenFeature("flux2_klein", "txt2img", "negative_prompt")
    lists = {"nothing": frozenset(), "plain": KLEIN_PLAIN, "negative": KLEIN_PLAIN | {words}}
    monkeypatch.setattr(choice, "PROVEN_ON_COMFYUI", lists[proven])
    pack = {
        "txt2img": {"model": KLEIN, "width": 1024, "height": 1024, "negative_prompt": "thick fog"}
    }
    (record,) = _builder(tmp_path, pack).build_jobs([_entry()])

    on_comfy = engine(record) == "comfyui"
    assert on_comfy is (record.base_model == KLEIN_COMFY)
    assert on_comfy or proven != "negative"
    assert ("thick fog" in record.negative_prompt) is (proven == "negative")
