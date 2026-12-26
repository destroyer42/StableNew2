"""PHONE-CARD-SETTINGS: what the phone sets of the PC's upscale card and hires model, against the job the cards make.

Hermetic, as ``test_phone_control_packs``: the real pack compiler, no backend, queue or GPU.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace

import pytest

from src.app.phone_control import pack_fit, pack_stages, run_pack
from src.app.phone_control.sections import MAX_SECTION_BYTES, _fitted
from src.app.review_gateway_protocol import encode_json
from src.app.site_pack_catalog import SitePackCatalog
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_V1
from src.image_backends.model_policy import resolve_model_policy
from src.pipeline.card_settings import apply_card_choices
from tests.app.test_phone_control_packs import (  # noqa: F401 - the fixture
    compiled,
    refused,
    same_job,
    site,
)
from tests.controller.test_site_phone_admission import native  # noqa: F401 - the fixture

MODEL = "sdxl-fixture.safetensors"
OTHER = "sub\\other-model.safetensors"
#: What the pack saved; every value differs from what the tests ask.
PACK = {
    "txt2img": {
        "model": MODEL,
        "sampler_name": "Euler a",
        "scheduler": "Karras",
        "steps": 20,
        "cfg_scale": 7.0,
        "width": 1024,
        "height": 1024,
        "enable_hr": True,
        "hr_scale": 1.5,
        "hr_upscaler": "Latent",
        "hires_use_base_model": True,
        "hr_checkpoint_name": "Use base model",
    },
    "upscale": {
        "upscaler": "R-ESRGAN 4x+",
        "upscale_mode": "single",
        "upscaling_resize": 2.0,
        "steps": 20,
        "denoising_strength": 0.35,
        "sampler_name": "Euler a",
        "scheduler": "Karras",
        "tile_size": 0,
        "face_restore": False,
        "face_restore_method": "CodeFormer",
    },
}


@pytest.fixture
def cards(site, monkeypatch):  # noqa: F811 - the imported fixture
    """The site with a pack config a test can change as the PC's stage cards would."""

    resources = dict(site.app.app_state.resources)
    site.app.app_state.set_resources({**resources, "upscalers": ["R-ESRGAN 4x+", "4x-UltraSharp"]})
    site.saved = deepcopy(PACK)
    monkeypatch.setattr(
        site.app._config_manager, "load_pack_config", lambda _: deepcopy(site.saved)
    )
    return site


def on_the_pc(cards, section, changed, *, upscale=True):
    """The PC's job with ``changed`` set on its ``section`` card, saved with the pack."""

    before = cards.saved
    cards.saved = deepcopy(before)
    cards.saved[section].update(changed)
    try:
        catalog = SitePackCatalog(cards.pack.parent, list(cards.app.packs))
        command = catalog.prepare(next(iter(catalog.packs)), cards.target["digest"], (0,))
        stages = (("upscale", True),) if upscale else ()
        return cards.host.compile_pack(replace(command, stages=stages)).records[0]
    finally:
        cards.saved = before


def upscale_extra(record):
    """What the job froze for its upscale stage; a pack job lists every stage, the switched-off ones too."""

    [stage] = [one for one in record.stage_chain if one.stage_type == "upscale"]
    return stage.extra


def hires_choice(cards, label):
    [form] = run_pack.HANDLER.setting_sets(cards.context)
    entry = next(one for one in form["settings"] if one["key"] == "hr_second_pass_model")
    return next(choice["id"] for choice in entry["choices"] if choice["label"] == label)


@pytest.mark.parametrize(
    ("asked", "changed", "shown"),
    [
        ({"upscale_mode": "batch"}, {"upscale_mode": "batch"}, "In batches"),
        ({"upscale_mode": "img2img"}, {"upscale_mode": "img2img"}, "Redraw (img2img)"),
        ({"upscaler": "4x-UltraSharp"}, {"upscaler": "4x-UltraSharp"}, "4x-UltraSharp"),
        ({"upscaler_tile_size": 512}, {"tile_size": 512}, "512"),
        (
            {"upscale_face_restorer": "GFPGAN"},
            {"face_restore": True, "face_restore_method": "GFPGAN"},
            "GFPGAN",
        ),
    ],
)
def test_an_upscale_setting_makes_the_job_the_pcs_card_makes(cards, asked, changed, shown):
    phone = compiled(cards, settings={"upscale": True, **asked})
    plain = compiled(cards, settings={"upscale": True})

    same_job(phone.records[0], on_the_pc(cards, "upscale", changed))
    assert upscale_extra(phone.records[0]) != upscale_extra(plain.records[0])
    [key] = asked
    assert {one["key"]: one["to"] for one in phone.changes}[key] == shown
    assert phone.settings == {"upscale": True, **asked}
    assert phone.identity != plain.identity


def test_the_chosen_upscaler_is_also_the_one_of_a_redraw(cards):
    asked = {"upscale": True, "upscale_mode": "img2img", "upscaler": "4x-UltraSharp"}
    phone = compiled(cards, settings=asked)
    changed = {"upscale_mode": "img2img", "upscaler": "4x-UltraSharp"}

    same_job(phone.records[0], on_the_pc(cards, "upscale", changed))
    assert upscale_extra(phone.records[0])["upscale_redraw_upscaler"] == "4x-UltraSharp"


def test_the_restorer_can_be_switched_off(cards):
    cards.saved["upscale"]["face_restore"] = True
    phone = compiled(cards, settings={"upscale": True, "upscale_face_restorer": "off"})

    same_job(phone.records[0], on_the_pc(cards, "upscale", {"face_restore": False}))
    assert phone.settings == {"upscale": True, "upscale_face_restorer": "off"}


def test_a_hires_model_makes_the_job_the_pcs_card_makes(cards):
    choice = hires_choice(cards, "other-model.safetensors")
    phone = compiled(cards, settings={"hr_second_pass_model": choice})
    changed = {"hires_use_base_model": False, "hr_checkpoint_name": OTHER}

    same_job(phone.records[0], on_the_pc(cards, "txt2img", changed, upscale=False))
    [change] = phone.changes
    assert (change["from"], change["to"]) == ("Use base model", "other-model.safetensors")


def test_use_base_model_makes_the_job_the_pcs_card_makes(cards):
    cards.saved["txt2img"].update({"hires_use_base_model": False, "hr_checkpoint_name": OTHER})
    phone = compiled(cards, settings={"hr_second_pass_model": "base"})

    theirs = on_the_pc(cards, "txt2img", {"hires_use_base_model": True}, upscale=False)
    same_job(phone.records[0], theirs)
    [change] = phone.changes
    assert (change["from"], change["to"]) == ("other-model.safetensors", "Use base model")


def test_the_packs_own_model_as_hires_model_is_the_base_model(cards):
    phone = compiled(cards, settings={"hr_second_pass_model": hires_choice(cards, MODEL)})

    assert phone.settings == {"hr_second_pass_model": "base"}
    assert phone.changes == ()


def test_untouched_card_settings_stay_the_packs(cards):
    cards.saved["upscale"].update({"upscale_mode": "batch", "tile_size": 256, "face_restore": True})
    phone = compiled(cards, settings={"upscale": True})

    same_job(phone.records[0], on_the_pc(cards, "upscale", {}))
    assert [one["key"] for one in phone.changes] == ["upscale"]
    config = {"upscale": {"tile_size": 256}}
    apply_card_choices(config, {})
    assert config == {"upscale": {"tile_size": 256}}


def test_a_setting_without_its_stage_is_said_and_not_recorded(cards):
    cards.saved["txt2img"]["enable_hr"] = False
    choice = hires_choice(cards, "other-model.safetensors")
    asked = {"steps": 25, "upscaler_tile_size": 512, "hr_second_pass_model": choice}
    phone = compiled(cards, settings=asked)

    assert phone.settings == {"steps": 25}
    assert [one["key"] for one in phone.changes] == ["steps"]
    assert (
        pack_stages.unused_line(["hr_second_pass_model", "upscaler_tile_size"])
        == "Not used: Upscale tile size (Upscale is off); Hires model (Hires fix is off)."
    )
    assert any(line.startswith("Not used: Upscale tile size") for line in phone.lines)
    # The eye repair's switch is shown like the other switches; a value it does not use is not.
    assert set(pack_stages.CARD_LABELS) & set(phone.resolved) == {"eye_repair"}
    assert phone.resolved["eye_repair"]["value"] == "off"


def test_a_model_without_a_second_pass_never_gets_a_hires_model(cards, monkeypatch):
    policy = resolve_model_policy(ZIMAGE_PROFILE_V1.transformer.filename)
    monkeypatch.setattr(pack_fit, "_resolve", lambda _: policy)
    choice = hires_choice(cards, "other-model.safetensors")
    phone = compiled(cards, settings={"hr_second_pass_model": choice})

    same_job(phone.records[0], compiled(cards).records[0])
    assert phone.provenance_extra["not_applied"] == ["hr_second_pass_model"]


def test_the_form_lists_by_name_and_presets_nothing(cards):
    [form] = run_pack.HANDLER.setting_sets(cards.context)
    found = {one["key"]: one for one in form["settings"] if one["key"] in pack_stages.CARD_LABELS}

    assert set(found) == set(pack_stages.CARD_LABELS)
    assert all("default" not in one for one in found.values())
    # The eye repair's switch stands with the other switches.
    assert [key for key, one in found.items() if one.get("group") != "advanced"] == ["eye_repair"]
    labels = {key: [one["label"] for one in item.get("choices", ())] for key, item in found.items()}
    assert labels["upscaler"] == ["4x-UltraSharp", "R-ESRGAN 4x+"]
    assert labels["upscale_face_restorer"] == ["Off", "CodeFormer", "GFPGAN"]
    assert labels["hr_second_pass_model"][0] == "Use base model"
    assert refused(cards, settings={"upscaler": "not-listed"}) == "setting_invalid"


def test_the_phone_is_given_the_backends_upscalers(cards):
    assert cards.host.gateway_resources()["upscalers"] == ["R-ESRGAN 4x+", "4x-UltraSharp"]


def test_a_choice_waits_for_the_backends_upscalers(site):  # noqa: F811
    assert refused(site, settings={"upscale": True, "upscaler": "4x-UltraSharp"}) == "app_busy"


def test_a_crowded_section_shortens_the_second_model_list_before_the_first():
    names = [f"{number:03d}-{'x' * 60}.safetensors" for number in range(200)]
    form = run_pack.descriptor_set({"models": names})
    offered = {one["key"]: len(one.get("choices", ())) for one in form["settings"]}
    room = MAX_SECTION_BYTES - len(encode_json({"sets": [form]}))
    filler = {"key": "filler", "settings": [], "hint": "y" * max(room + 3000, 0)}

    sets = _fitted([form, filler]).body["sets"]
    entries = {one["key"]: one for one in sets[0]["settings"]}
    assert len(entries["model"]["choices"]) == offered["model"]
    assert entries["hr_second_pass_model"]["choices"][0]["label"] == "Use base model"
    assert len(entries["hr_second_pass_model"]["choices"]) < offered["hr_second_pass_model"]
