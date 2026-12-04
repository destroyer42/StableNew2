"""REWORK-ACTIONS (REVIEW_GATEWAY section 30): what a picture's own model cannot rework, as the phone is told.

The greyed actions must be exactly those the compile refuses, they cross only to a gateway that takes them, and
the prompt editor does not offer "Rework this picture" for such a model.
"""

from __future__ import annotations

import pytest

from src.app import review_gateway_lanes
from src.app.review_gateway_actions import ActionInput, ActionRefused, model_choice_id
from src.app.review_gateway_lanes import UNAVAILABLE_FEATURE, LaneSections, LedgerLaneFacts
from src.app.site_media_files import SiteOutputError
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_V2
from src.review.correction_advice import unavailable_rework
from src.review.review_lists import default_lists
from tests.app import test_phone_control_prompt_edit as prompt_edit
from tests.app import test_review_gateway_rework_settings as rework
from tests.app.test_review_gateway_lanes_a import _decide, _sections, env  # noqa: F401 - fixture

ZIMAGE = ZIMAGE_PROFILE_V2.transformer.filename
BASELINE = {**rework.NESTED, "model": ZIMAGE, "config": {"seed": 1234}}
REFUSED = (
    "aspect_ratio",
)  # outpainting is a masked edit; a Z-Image re-work admits img2img without a mask
KLEIN = "flux-2-klein-4b-fp8.safetensors"
FIXES = ("fix_face", "fix_hands", "fix_both")


@pytest.fixture(autouse=True)
def _hermetic(tmp_path, monkeypatch):
    from src.image_backends import masked_inpaint
    from src.pipeline import image_edit_inputs

    monkeypatch.setattr(
        image_edit_inputs, "default_snapshot_root", lambda: tmp_path / "edit_inputs"
    )
    monkeypatch.setattr(masked_inpaint, "RegistryFamilyLookup", lambda: lambda _name: None)


@pytest.fixture
def image(tmp_path):
    from PIL import Image

    path = tmp_path / "source.png"
    Image.new("RGB", (64, 64), "#223344").save(path)
    return path


def test_a_zimage_picture_can_be_fixed_and_prompt_tweaked_but_not_outpainted() -> None:
    assert unavailable_rework(BASELINE) == ("z_image", REFUSED)
    assert unavailable_rework({"model": KLEIN, "config": {}}) == (
        "flux2_klein",
        (*FIXES, "aspect_ratio", "prompt_tweak"),
    )
    # a stored v4 reference predates the img2img mode, so the phone is told it can do neither
    stored = {
        **BASELINE,
        "config": {
            **BASELINE["config"],
            "backend_options": {
                "image": {"model_profile": {"id": "z_image_turbo_fp8_scaled", "version": 4}}
            },
        },
    }
    assert unavailable_rework(stored) == ("z_image", ("aspect_ratio", "prompt_tweak"))
    assert unavailable_rework({"model": "sdxl", "config": {}})[1] == ()
    assert unavailable_rework({}) == ("", ())


@pytest.mark.parametrize("action", REFUSED)
def test_what_is_greyed_is_what_the_compile_refuses(tmp_path, image, action) -> None:
    compiler = rework._compiler(tmp_path, BASELINE)
    options = ActionInput(
        "2x3" if action == "aspect_ratio" else "", "smiling" if action == "prompt_tweak" else "", ()
    )

    with pytest.raises((ActionRefused, SiteOutputError)):
        compiler.compile(action, image, rework._digest(image), (), options)


@pytest.mark.parametrize("action", FIXES)
def test_a_zimage_picture_is_fixed_with_an_adetailer_only_job_under_the_locked_recipe(
    tmp_path, image, action
) -> None:
    compiler = rework._compiler(tmp_path, BASELINE)

    compiled = compiler.compile(action, image, rework._digest(image), (), ActionInput("", "", ()))

    record = compiled.records[0]
    assert record.base_model == ZIMAGE and record.stage_chain_labels == ["adetailer"]
    extra = record.stage_chain[0].extra
    assert (extra["adetailer_steps"], extra["adetailer_cfg"]) == (9, 1.0)
    assert (
        extra["distilled_cfg_scale"] == 9.0
    )  # the phone's Fix face runs at the shift the picture was made at


def test_another_checkpoint_still_reworks_a_zimage_picture(tmp_path, image, monkeypatch) -> None:
    monkeypatch.setattr(rework, "MODELS", [*rework.MODELS, ZIMAGE])
    compiler = rework._compiler(tmp_path, BASELINE)
    options = ActionInput(model_choice_id("other_sdxl"), "", ())

    compiled = compiler.compile("another_model", image, rework._digest(image), (), options)

    assert compiled.records[0].base_model == "other_sdxl"


@pytest.mark.parametrize("taken", [True, False])
def test_only_a_gateway_that_takes_it_is_told_what_a_picture_cannot_do(
    env,  # noqa: F811
    monkeypatch,
    taken,
) -> None:
    env.gateway.features = ["catalog_sections", "review_lanes"]
    if taken:
        env.gateway.features.append(UNAVAILABLE_FEATURE)
    monkeypatch.setattr(
        review_gateway_lanes, "extract_reprocess_baseline", lambda *_a, **_k: dict(BASELINE)
    )
    facts = LedgerLaneFacts(env.ledger, env.root)
    env.sync._lane_sections = LaneSections(
        review_gateway_lanes.lane_section_sources(
            env.applier.lanes, env.records, facts, default_lists
        ),
        facts,
    )
    _decide(env, env.large, "keep", lane={"id": "rework"})

    lanes = {lane["id"]: lane for lane in _sections(env)["lanes"]["body"]["lanes"]}

    [item] = lanes["rework"]["items"]
    expected = {"family": "z_image", "actions": list(REFUSED)} if taken else None
    assert item.get("unavailable") == expected


def test_a_zimage_prompt_tweak_compiles_to_img2img_under_the_locked_recipe(tmp_path, image) -> None:
    compiler = rework._compiler(tmp_path, BASELINE)

    compiled = compiler.compile(
        "prompt_tweak", image, rework._digest(image), (), ActionInput("", "smiling", ())
    )

    record = compiled.records[0]
    assert record.base_model == ZIMAGE and record.stage_chain_labels == ["img2img"]
    stage = record.stage_chain[0]
    assert (stage.steps, stage.cfg_scale, stage.sampler_name, stage.scheduler) == (
        9,
        1.0,
        "Euler",
        "Beta",
    )
    assert stage.extra["distilled_cfg_scale"] == 9.0


def test_the_prompt_editor_offers_a_picture_that_cannot_be_reworked_regenerate_only_and_says_why(
    tmp_path, image, monkeypatch
) -> None:
    prompt_edit._source(monkeypatch)
    from src.app import site_phone_followup

    record = prompt_edit._record()
    monkeypatch.setattr(
        site_phone_followup, "verified_history_source", lambda *_args: (record, "fp")
    )
    compiler = prompt_edit._compiler(tmp_path, baseline={"model": KLEIN, "prompt": "a fox"})

    compiled = prompt_edit._compile(tmp_path, image, compiler)

    editor = prompt_edit._editor(compiled)
    assert editor["modes"] == ["regenerate"]
    assert "can't rework an existing picture yet" in editor["note"]
    assert any("can't rework an existing picture yet" in line for line in compiled.lines)
