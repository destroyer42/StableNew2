"""UXM-05: each "not used" setting really is ignored: the picture engine is sent the same request with it on and off."""

from __future__ import annotations

import copy
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from src.api.webui_runtime_identity import UNKNOWN_RUNTIME_IDENTITY
from src.image_backends.a1111_webui_backend import A1111WebUIImageBackend
from src.image_backends.comfy_klein_profile import KLEIN_COMFY_MODEL_NAME
from src.image_backends.image_backend_types import ImageExecutionRequest
from src.pipeline.executor import Pipeline
from src.pipeline.global_prompt_policy import (
    GLOBAL_NEGATIVE_STAGE_FLAGS,
    GLOBAL_POSITIVE_STAGE_FLAG,
)
from src.pipeline.prompt_pack_builder_parts import note_recipe_values
from src.pipeline.setting_source_lines import PHONE_PAGE, source_lines
from src.pipeline.setting_sources import PROGRAM, RECIPE, Source
from src.pipeline.unread_settings import (
    NOT_CARRIED,
    NOT_CARRIED_KEY,
    UNREAD,
    note_not_carried,
    unread_settings,
)
from src.utils.config import ConfigManager


def _words(img2img: bool) -> dict[str, Any]:
    """The global words as a job carries them, with the picture-to-picture switch on or off."""

    return {
        "global_positive_prompt": "",
        "global_negative_prompt": "GLOBAL BAD",
        "global_prompt_policy_source": "frozen_njr",
        "pipeline": {
            GLOBAL_POSITIVE_STAGE_FLAG: False,
            **dict.fromkeys(GLOBAL_NEGATIVE_STAGE_FLAGS, True),
            "apply_global_negative_img2img": img2img,
        },
    }


#: Entry -> the job settings that say "off" and "on".
_AESTHETIC: tuple[dict[str, Any], dict[str, Any]] = (
    {"aesthetic": {"enabled": False}},
    {"aesthetic": {"enabled": True, "mode": "prompt", "text": "dramatic lighting"}},
)
_BOOST: tuple[dict[str, Any], dict[str, Any]] = (
    {"prompt_optimizer": {"enabled": True, "allow_subject_anchor_boost": False}},
    {
        "prompt_optimizer": {
            "enabled": True,
            "allow_subject_anchor_boost": True,
            "subject_anchor_boost_min_chunk_count": 1,
        }
    },
)
SWITCHED = {
    "aesthetic": _AESTHETIC,
    "aesthetic_img2img": _AESTHETIC,
    "subject_anchor_boost": _BOOST,
    "style_lora": ({"style_lora": {}}, {"style_lora": {"applied": False}}),
}
VARIATION = ({"subseed": 99, "subseed_strength": 0.0}, {"subseed": 99, "subseed_strength": 0.4})


def _sent(
    stage: str, settings: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    """What the real backend and the real stage code send; only the engine and the files are stand-ins."""

    client = Mock()
    client.probe_runtime_identity.return_value = UNKNOWN_RUNTIME_IDENTITY
    manager = Mock()  # no words of this machine's own settings
    manager.get_global_positive_prompt.return_value = ""
    manager.get_global_negative_prompt.return_value = ""
    monkeypatch.setattr("src.pipeline.executor.ConfigManager", lambda: manager)
    pipeline = Pipeline(client, Mock())
    for name in (
        "_apply_webui_defaults_once",
        "_ensure_model_and_vae",
        "_ensure_hypernetwork",
        "_check_model_drift",
        "_mitigate_stage_pressure",
        "_maybe_apply_workload_launch_policy",
        "_ensure_runtime_admissible",
    ):
        monkeypatch.setattr(pipeline, name, Mock(return_value={"status": "healthy"}))
    monkeypatch.setattr(pipeline, "_assess_stage_pressure", Mock(return_value={}))
    monkeypatch.setattr(pipeline, "_load_image_base64", lambda *_a, **_k: "PICTURE")
    sent: list[dict[str, Any]] = []

    def engine(_stage: str, payload: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        sent.append(copy.deepcopy(payload))
        return {"images": [], "info": "{}"}

    monkeypatch.setattr(pipeline, "_generate_images", engine)
    monkeypatch.setattr(pipeline, "_generate_images_with_progress", engine)
    source = tmp_path / "source.png"
    source.write_bytes(b"picture")
    request = ImageExecutionRequest(
        backend_id="a1111_webui",
        stage_name=stage,
        stage_config={"denoising_strength": 0.4, **copy.deepcopy(settings)},
        output_dir=tmp_path,
        input_image_path=source if stage == "img2img" else None,
        image_name="case",
        prompt="a castle",
        negative_prompt="blurry",
        selected_model="model.safetensors",
        sampler="Euler",
        scheduler="Normal",
        steps=20,
        cfg_scale=7.0,
        width=512,
        height=512,
        seed=7,
        execution_config=copy.deepcopy(settings),
    )
    ready = Mock()
    ready.prepare_for.return_value = Mock(ready=True)
    A1111WebUIImageBackend(transition=ready).execute(pipeline, request)
    (payload,) = sent  # the stand-in engine returns no picture; what it was sent is what counts
    return payload


_ON_WEBUI = [item for item in UNREAD if "a1111_webui" in item.engines]


@pytest.mark.parametrize("item", _ON_WEBUI, ids=lambda item: item.name)
def test_the_engine_is_sent_the_same_request_with_the_setting_on_and_off(
    item, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    off, on = SWITCHED[item.name]
    assert item.is_set(on) and not item.is_set(off)

    first = _sent(item.stage, off, tmp_path, monkeypatch)

    assert first["prompt"] == "a castle" and first["steps"] == 20
    assert _sent(item.stage, on, tmp_path, monkeypatch) == first


@pytest.mark.parametrize(
    ("stage", "settings"),
    [
        ("txt2img", VARIATION),
        ("img2img", VARIATION),
        ("img2img", (_words(True), _words(False))),
    ],
    ids=["variation", "variation_img2img", "global_negative_img2img"],
)
def test_the_comparison_sees_a_setting_the_engine_does_read(
    stage, settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    off, on = settings
    assert _sent(stage, on, tmp_path, monkeypatch) != _sent(stage, off, tmp_path, monkeypatch)


def _record(engine: str, stage: str, config: dict[str, Any], enabled: bool = True) -> Any:
    return SimpleNamespace(
        backend_options={"image": {"backend_id": engine}},
        stages=[SimpleNamespace(stage_type=stage, enabled=enabled)],
        config=config,
    )


def test_a_setting_is_marked_only_for_the_engine_and_stage_that_ignore_it() -> None:
    _off, on = SWITCHED["aesthetic_img2img"]

    assert unread_settings(_record("a1111_webui", "img2img", on)) == ("aesthetic_img2img",)
    assert unread_settings(_record("a1111_webui", "txt2img", on)) == ("aesthetic",)
    assert unread_settings(_record("a1111_webui", "upscale", on)) == ()
    assert unread_settings(_record("a1111_webui", "img2img", VARIATION[1])) == ()
    assert unread_settings(_record("a1111_webui", "img2img", _words(False))) == ()
    assert unread_settings(_record("a1111_webui", "img2img", on, enabled=False)) == ()
    assert unread_settings(_record("comfyui", "img2img", on)) == ()


def test_a_fixed_recipe_names_what_it_replaced():
    changes: list[dict] = []
    asked = {
        "txt2img": {"steps": 30, "cfg_scale": 1.0, "sampler_name": "DPM++ 2M", "vae": "Automatic"},
        "pipeline": {"apply_global_positive_txt2img": True},
        "global_positive_prompt": "sharp",
    }
    kept = {
        "txt2img": {"steps": 4, "cfg_scale": 1.0, "sampler_name": "Euler", "vae": "ae"},
        "global_positive_prompt": "",
    }
    note_recipe_values(asked, kept, changes, composed=False)
    assert changes == [
        {"setting": "steps", "from": 30, "to": 4},
        {"setting": "sampler_name", "from": "DPM++ 2M", "to": "Euler"},
        {"setting": "global_positive_left_out", "cleared": True},
    ]
    changes.clear()
    note_recipe_values(asked, {**kept, "txt2img": asked["txt2img"]}, changes, composed=True)
    assert changes == []


#: What only the ComfyUI graph of Klein leaves out: entry -> the job settings that ask for it.
ON_KLEIN: dict[str, dict[str, Any]] = {
    "aesthetic": _AESTHETIC[1],
    "clip_skip": {"clip_skip": 3},
    "restore_faces": {"restore_faces": True},
    "tiling": {"tiling": True},
    "refiner": {"use_refiner": True},
    "global_positive": {
        "global_positive_prompt": "GLOBAL GOOD",
        "pipeline": {GLOBAL_POSITIVE_STAGE_FLAG: True},
    },
}


@pytest.mark.parametrize("name", ON_KLEIN)
def test_klein_on_comfyui_names_what_its_graph_has_no_place_for(name: str) -> None:
    klein = {"model": KLEIN_COMFY_MODEL_NAME, **ON_KLEIN[name]}

    assert unread_settings(_record("comfyui", "txt2img", klein)) == (name,)
    other = {"model": "sdxl.safetensors", **ON_KLEIN[name]}
    assert unread_settings(_record("comfyui", "txt2img", other)) == ()


def test_the_programs_own_clip_skip_is_not_worth_a_line_on_klein() -> None:
    config = {"model": KLEIN_COMFY_MODEL_NAME, "clip_skip": 2}
    assert unread_settings(_record("comfyui", "txt2img", config)) == ()


def test_the_place_of_lora_tags_is_named_on_comfyui_only() -> None:
    config = {"prompt_optimizer": {"enabled": True, "preserve_lora_relative_order": False}}

    assert unread_settings(_record("comfyui", "txt2img", config)) == ("lora_order",)
    assert unread_settings(_record("a1111_webui", "txt2img", config)) == ()


#: Entry -> settings that ask for something the planner never puts in the job.
DROPPED: dict[str, dict[str, Any]] = {
    "randomization": {
        "randomization": {"enabled": True, "matrix": {"enabled": True, "slots": [{"name": "a"}]}}
    },
    "prompt_variants": {"randomization_enabled": True, "max_variants": 2},
    "loop_type": {"pipeline": {"loop_type": "stages"}},
    "variant_mode": {"pipeline": {"variant_mode": "rotate"}},
    "lora_strengths": {"lora_strengths": [{"name": "some_lora", "strength": 0.5}]},
    "hypernetwork": {"txt2img": {"hypernetwork": "some_net"}},
    "styles": {"txt2img": {"styles": ["some style"]}},
    "own_optimizer": {
        "prompt_optimizer": {"enabled": True},
        "txt2img": {"prompt_optimizer": {"enabled": False}},
    },
    "old_refiner": {"txt2img": {"refiner_enabled": True}},
    "refiner_compare_mode": {"pipeline": {"refiner_compare_mode": True}},
}


@pytest.mark.parametrize("name", NOT_CARRIED)
def test_a_setting_the_planner_drops_is_noted_and_named(name: str) -> None:
    metadata: dict[str, Any] = {}
    note_not_carried(DROPPED[name], metadata)

    assert metadata == {NOT_CARRIED_KEY: [name]}
    record = _record("comfyui", "txt2img", {})
    record.extra_metadata = metadata
    assert unread_settings(record) == (name,)


@pytest.mark.parametrize("name", ["randomization", "prompt_variants"])
def test_a_job_from_a_prompt_matrix_does_have_variants(name: str) -> None:
    metadata: dict[str, Any] = {}
    note_not_carried(DROPPED[name], metadata, from_matrix=True)
    assert metadata == {}


def test_the_default_settings_get_no_notice(tmp_path: Path) -> None:
    config = ConfigManager(tmp_path / "presets").get_default_config()
    metadata: dict[str, Any] = {}
    note_not_carried(config, metadata)

    assert metadata == {}
    for engine in ("a1111_webui", "forge_webui", "comfyui"):
        assert unread_settings(_record(engine, "txt2img", {**config, **config["txt2img"]})) == ()


def test_the_refiner_card_of_the_pc_is_not_an_older_refiner() -> None:
    card = {
        "use_refiner": True,
        "refiner_checkpoint": "refiner.safetensors",
        "refiner_model_name": "refiner.safetensors",
        "refiner_enabled": True,
    }
    metadata: dict[str, Any] = {}
    note_not_carried({"txt2img": card}, metadata)
    assert metadata == {}


def test_the_notice_is_in_the_short_list_and_reads_the_same_on_pc_and_phone() -> None:
    replaced = {
        name: Source(1, RECIPE, 2)
        for name in ("steps", "cfg_scale", "sampler", "scheduler", "width", "height", "clip_skip")
    }
    unused = {
        name: Source(True, PROGRAM, unused=True)
        for name in ("hypernetwork", "style_lora", "tiling", "lora_order")
    }
    pc = source_lines([{**replaced, **unused}])
    phone = source_lines([{**replaced, **unused}], page=PHONE_PAGE)

    named = [line for line in pc.short if "not used by" in line]
    assert sorted(named) == [
        "Hypernetwork: not used by StableNew",
        "LoRA tags order (prompt optimizer): not used by this picture engine",
        "Style LoRA (made for another model, or not found): not used by this job",
        "Tiling: not used by this model",
    ]
    assert [line for line in phone.short if "not used by" in line] == named
