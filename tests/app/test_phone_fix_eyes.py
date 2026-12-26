"""EYE-REPAIR-PASS on the phone: Repair eyes for a finished picture and for a pack run.

Hermetic: the real pack and Review compilers, the real contract, no backend, queue or GPU.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app import review_gateway_actions
from src.app.phone_control import fix_eyes, pack_stages, registry
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.review_gateway_protocol import ActionInput
from src.image_backends.comfy_klein_profile import KLEIN_COMFY_MODEL_NAME
from src.image_backends.model_policy import resolve_model_policy
from src.pipeline import eye_repair, image_engine_choice
from src.pipeline.phone_settings_provenance import PHONE_SETTINGS_KEY
from src.prompting.pack_model_settings import EYE_KEYS, settings_fit
from tests.app.test_phone_card_settings import cards, on_the_pc  # noqa: F401 - the fixture
from tests.app.test_phone_control_packs import compiled, same_job, site  # noqa: F401 - fixtures
from tests.app.test_review_gateway_rework_settings import (  # noqa: F401 - fixtures used by name
    _compiler,
    _digest,
    _hermetic_edits,
    image,
)
from tests.controller.test_site_phone_admission import native  # noqa: F401 - the fixture
from tests.helpers.review_gateway_fakes import validate_def
from tests.image_backends.test_comfy_sdxl_backend_381 import SDXL_LOOKUP
from tests.pipeline.test_image_engine_choice import MODEL, engine, settings  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def ask(tmp_path, image, settings):  # noqa: F811 - the imported fixtures
    def compile_it(model: str = MODEL, **asked: Any) -> Any:
        host = _compiler(tmp_path, {"model": model, "prompt": "a cat"})._host
        options = ActionInput(settings=tuple(asked.items()))
        return fix_eyes.HANDLER.compile_action(
            ControlContext(host=host), "fix_eyes", image, _digest(image), (), options
        )

    return compile_it


# -- one finished picture ----------------------------------------------------------------------------------------------


def test_the_job_repairs_only_the_eyes_with_the_rated_settings(ask) -> None:
    made = ask()
    [job] = made.records
    args = eye_repair.eye_arguments(eye_repair.record_section(job))
    assert engine(job) == "comfyui" and eye_repair.runs_alone(eye_repair.record_section(job))
    assert args["ad_denoising_strength"] == 0.5 and args["ad_prompt"] == eye_repair.DEFAULT_PROMPT
    assert made.reprocess and made.changes == () and made.title == "Repair eyes"
    validate_def({**made.adjustable}, "setting_set")


def test_the_strength_and_both_texts_can_be_changed_and_are_recorded(ask) -> None:
    asked = {"eye_strength": 0.35, "eye_prompt": "green eyes", "eye_negative": "red eyes"}
    made = ask(**asked)
    [job] = made.records
    args = eye_repair.eye_arguments(eye_repair.record_section(job))
    assert args["ad_denoising_strength"] == 0.35
    assert (args["ad_prompt"], args["ad_negative_prompt"]) == ("green eyes", "red eyes")
    assert dict(made.settings) == asked
    assert job.provenance.metadata[PHONE_SETTINGS_KEY] == asked
    assert [change["key"] for change in made.changes] == list(asked)
    assert made.identity != ask().identity


@pytest.mark.parametrize(
    ("asked", "code"),
    [
        ({"eye_strength": "much"}, "setting_invalid"),
        ({"steps": 3}, "setting_unknown"),
        ({"eye_prompt": "<lora:secret:1>"}, "operation_unsupported"),
    ],
)
def test_a_bad_setting_is_refused(ask, asked, code) -> None:
    with pytest.raises(ActionRefused) as refused:
        ask(**asked)
    assert refused.value.detail == code


def test_a_picture_of_another_model_family_is_refused_in_plain_words(ask) -> None:
    with pytest.raises(ActionRefused) as refused:
        ask(KLEIN_COMFY_MODEL_NAME)
    assert refused.value.detail == "operation_unsupported"
    assert eye_repair.NOT_SDXL in refused.value.result["why"]
    validate_def(refused.value.result, "control_result_fix_eyes")


def test_forge_fixed_in_the_settings_is_refused_with_the_way_out(ask, settings) -> None:  # noqa: F811
    settings["image_backend_default"] = "webui"
    with pytest.raises(ActionRefused) as refused:
        ask()
    assert "Set the picture engine to ComfyUI or Automatic" in refused.value.result["why"]


def test_a_clip_is_refused(tmp_path) -> None:
    clip = tmp_path / "clip.mp4"
    with pytest.raises(ActionRefused, match="not_an_image"):
        fix_eyes.HANDLER.compile_action(
            ControlContext(host=SimpleNamespace()), "fix_eyes", clip, "", (), ActionInput()
        )


def test_it_is_registered_and_offered_only_to_a_gateway_that_knows_it() -> None:
    assert registry.ACTIONS["fix_eyes"] is fix_eyes.HANDLER
    [source] = fix_eyes.HANDLER.section_sources(ControlContext())
    assert source.feature == "fix_eyes"
    [section] = source.build()
    validate_def(section.body, "section_body_fix_eyes")


def test_every_list_of_reworks_holds_it() -> None:
    from services.review_gateway.review_gateway.listing import REWORK_ACTIONS

    assert set(REWORK_ACTIONS) == review_gateway_actions.REWORK_ACTIONS
    page = ROOT / "services/review_gateway/review_gateway/static/core/catalog.js"
    line = next(
        one for one in page.read_text(encoding="utf-8").splitlines() if "REWORK = new Set" in one
    )
    assert set(json.loads(line[line.index("[") : line.index("]") + 1])) == set(REWORK_ACTIONS)


# -- a pack run --------------------------------------------------------------------------------------------------------


@pytest.fixture
def eyes_run(cards, monkeypatch):  # noqa: F811 - the imported fixture
    monkeypatch.setattr(image_engine_choice, "_comfy_refusal", lambda record: None)
    cards.saved["adetailer"] = {"enable_face_pass": True, "adetailer_denoise": 0.4}
    return cards


def _section(made: Any) -> Any:
    return eye_repair.record_section(made.records[0])


def test_the_switch_adds_the_repair_after_the_face_pass(eyes_run) -> None:
    made = compiled(eyes_run, settings={"adetailer": True, "eye_repair": True})
    assert eye_repair.eye_repair_on(_section(made)) and not eye_repair.runs_alone(_section(made))
    assert "→ ADetailer → Repair eyes" in "\n".join(made.lines)
    assert {one["key"] for one in made.changes} >= {"adetailer", "eye_repair"}


def test_the_switch_alone_repairs_the_eyes_and_leaves_the_face_pass_off(eyes_run) -> None:
    made = compiled(eyes_run, settings={"eye_repair": True, "eye_strength": 0.35})
    assert eye_repair.runs_alone(_section(made))
    assert eye_repair.eye_arguments(_section(made))["ad_denoising_strength"] == 0.35
    assert pack_stages.face_pass_ran(made.records[0]) is False
    lines = "\n".join(made.lines)
    assert "→ Repair eyes" in lines and "ADetailer" not in lines


def test_a_run_without_it_is_the_run_of_today_and_its_words_alone_say_they_are_unused(
    eyes_run,
) -> None:
    plain = compiled(eyes_run, settings={"adetailer": True})
    asked = compiled(eyes_run, settings={"adetailer": True, "eye_prompt": "green eyes"})
    assert not eye_repair.eye_repair_on(_section(plain))
    assert "Not used: Eye repair words (Repair eyes is off)." in asked.lines
    assert "eye_prompt" not in asked.settings


def test_the_phone_can_switch_off_what_the_pc_has_on(eyes_run) -> None:
    eyes_run.saved["adetailer"][eye_repair.KEY] = True
    made = compiled(eyes_run, settings={"adetailer": True, "eye_repair": False})
    assert not eye_repair.eye_repair_on(_section(made))


def test_only_sdxl_models_show_the_settings() -> None:
    sdxl = resolve_model_policy("sdxl.safetensors", family_lookup=SDXL_LOOKUP)
    klein = resolve_model_policy(KLEIN_COMFY_MODEL_NAME)
    assert settings_fit(sdxl, EYE_KEYS).hidden == ()
    assert settings_fit(klein, EYE_KEYS).hidden == EYE_KEYS
