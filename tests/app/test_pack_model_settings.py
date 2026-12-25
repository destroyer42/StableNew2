"""PMF-2: a pack run's settings follow the chosen model's policy (design sections 6, 8 and 9).

The rule is ``ModelPolicy`` alone: a control it fixes or does not support, a stage or feature it does not run, is not
shown and never reaches a job; an unidentified model shows everything. SDXL jobs are exactly as before.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from src.app.phone_control import pack_fit, pack_settings, run_pack
from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.image_backends.comfy_ideogram46_profile import LATEST_IDEOGRAM46_PROFILE
from src.image_backends.comfy_klein_profile import LATEST_KLEIN_COMFY_PROFILE
from src.image_backends.diffusers_ideogram4_profile import IDEOGRAM4_PROFILE_LATEST
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V2
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_V1
from src.image_backends.model_policy import (
    ControlMode,
    policy_for_profile,
    resolve_model_policy,
    sdxl_policy_with_evidence,
    unclassified_policy,
)
from src.prompting.pack_model_settings import CONTROLS, hidden_stages, settings_fit
from tests.app.test_phone_control_packs import compiled, same_job, site  # noqa: F401 - the fixture
from tests.controller.test_site_phone_admission import native  # noqa: F401 - the fixture
from tests.helpers.review_gateway_fakes import validate_def

SDXL = "juggernaut.safetensors"
ZIMAGE = ZIMAGE_PROFILE_V1.transformer.filename
_SDXL = CompatibilityProfile(CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ())
KEYS = [item["key"] for item in run_pack.descriptor_set({}, {"negative_enabled": True})["settings"]]

UPSCALE_CARD = {"upscale_mode", "upscaler", "upscaler_tile_size", "upscale_face_restorer"}


def resolve(name: str):
    return resolve_model_policy(name, family_lookup=lambda found: {SDXL: _SDXL}.get(found))


def test_sdxl_and_an_unidentified_model_use_every_setting() -> None:
    only_klein = ("klein_face_pass",)  # its switch does nothing for another model
    assert settings_fit(resolve(SDXL), KEYS).hidden == only_klein
    assert settings_fit(resolve("mystery.safetensors"), KEYS).hidden == only_klein
    assert settings_fit(unclassified_policy(), KEYS).hidden == only_klein
    assert settings_fit(None, KEYS).hidden == only_klein
    assert hidden_stages(resolve(SDXL)) == ()


def test_zimage_hides_what_its_policy_fixes_and_says_the_fixed_values() -> None:
    policy = resolve(ZIMAGE)
    fit = settings_fit(policy, KEYS)
    for key, control in CONTROLS.items():  # the policy table is the only source
        assert (key in fit.hidden) == (policy.control(control).mode is not ControlMode.CONFIGURABLE)
    assert {"global_negative_prompt", "apply_global_negative_txt2img"} <= set(fit.hidden)
    assert {"model", "seed", "loop_count", "global_positive_prompt"}.isdisjoint(fit.hidden)
    # No second pass, so no model for it; it does run the upscale stage, so that card's settings stay.
    assert "hr_second_pass_model" in fit.hidden
    assert UPSCALE_CARD.isdisjoint(fit.hidden)
    fixed = dict(fit.fixed)
    assert fixed["steps"] == policy.control("steps").value
    assert fixed["cfg_scale"] == policy.control("cfg_scale").value


def test_a_stage_the_model_does_not_run_is_hidden() -> None:
    policy = replace(sdxl_policy_with_evidence("registry_evidence"), stages=("txt2img",))
    fit = settings_fit(policy, KEYS)
    assert {"adetailer", "upscale", "face_lora"} | UPSCALE_CARD <= set(fit.hidden)
    assert hidden_stages(policy) == ("img2img", "adetailer", "upscale")


@pytest.mark.parametrize("profile", [IDEOGRAM4_PROFILE_LATEST, LATEST_IDEOGRAM46_PROFILE])
def test_a_model_that_takes_one_seed_hides_the_variation_rows(profile) -> None:
    rows = {"subseed", "subseed_strength"}
    assert rows <= set(settings_fit(policy_for_profile(profile), KEYS).hidden)
    for shown in (LATEST_KLEIN_COMFY_PROFILE, KLEIN_PROFILE_V2, ZIMAGE_PROFILE_V1):
        assert rows.isdisjoint(settings_fit(policy_for_profile(shown), KEYS).hidden)


def test_klein_on_comfyui_offers_the_face_pass_and_klein_on_forge_does_not() -> None:
    keys = ["adetailer", "klein_face_pass", "face_lora"]
    assert settings_fit(policy_for_profile(LATEST_KLEIN_COMFY_PROFILE), keys).hidden == (
        "face_lora",
    )
    assert settings_fit(policy_for_profile(KLEIN_PROFILE_V2), keys).hidden == tuple(keys)


def test_the_klein_switch_reaches_the_job_of_a_klein_run_only(site, monkeypatch) -> None:  # noqa: F811
    for value in (True, False):  # neither switches the face pass of a model that does not use it
        plain = compiled(site, rows=(1,), settings={"klein_face_pass": value})
        assert plain.provenance_extra["not_applied"] == ["klein_face_pass"]
        same_job(plain.records[0], compiled(site, rows=(1,)).records[0])

    klein = policy_for_profile(LATEST_KLEIN_COMFY_PROFILE)
    monkeypatch.setattr(pack_fit, "_resolve", lambda name: klein)
    job = compiled(site, rows=(1,), settings={"klein_face_pass": True}).records[0]
    stage = next(s for s in job.stage_chain if s.stage_type == "adetailer")
    assert stage.extra.get("adetailer_klein_face_pass") is True


def test_the_section_says_per_family_what_is_hidden_and_its_checkpoints(monkeypatch) -> None:
    monkeypatch.setattr(pack_fit, "_resolve", resolve)
    resources = {"models": [SDXL, ZIMAGE, "mystery.safetensors"]}
    form = run_pack.descriptor_set(resources)
    families = pack_fit.family_policies(resources["models"], resolve)
    body = pack_settings.settings_body(form, resources, families=families)
    validate_def(body, "section_body_pack_settings")
    assert body["settings_version"] == run_pack.SETTINGS_VERSION
    models = body["models"]
    assert set(models) == {"sdxl", "z_image"}
    assert models["sdxl"]["hidden"] == ["klein_face_pass"] and models["sdxl"]["fixed"] == []
    assert {"steps", "cfg_scale"} <= set(models["z_image"]["hidden"])
    assert models["sdxl"]["checkpoints"] == [run_pack._choice_id(SDXL)]
    assert models["z_image"]["checkpoints"] == [run_pack._choice_id(ZIMAGE)]


def test_only_a_gateway_with_the_feature_gets_the_section() -> None:
    from types import SimpleNamespace

    context = SimpleNamespace(host=SimpleNamespace(gateway_resources=lambda: {}), app=None)
    sources = run_pack.HANDLER.section_sources(context)
    assert [source.feature for source in sources].count(run_pack.SETTINGS_FEATURE) == 1


@pytest.fixture
def as_zimage(monkeypatch):
    """The site's checkpoint read as Z-Image: the run's model policy, nothing else changed."""

    policy = resolve(ZIMAGE)
    monkeypatch.setattr(pack_fit, "_resolve", lambda name: policy)
    return policy


def test_a_hidden_value_never_reaches_the_job_nor_its_record(site, as_zimage):  # noqa: F811
    plain = compiled(site, rows=(1,))
    phone = compiled(site, rows=(1,), settings={"steps": 40, "cfg_scale": 6.0, "loop_count": 2})

    job = phone.records[0]
    assert (job.steps, job.cfg_scale) == (plain.records[0].steps, plain.records[0].cfg_scale)
    assert phone.settings == {"loop_count": 2}  # nothing false is recorded
    assert phone.provenance_extra["not_applied"] == ["steps", "cfg_scale"]
    assert "2 settings do not apply to this model: Steps, CFG." in phone.lines
    assert {change["key"] for change in phone.changes} == {"loop_count"}


def test_sdxl_jobs_are_exactly_as_before(site, monkeypatch):  # noqa: F811
    """Design section 8: with the SDXL policy every asked setting is used as it was before PMF-2."""

    settings = {"steps": 31, "cfg_scale": 5.5, "loop_count": 2, "adetailer": True}
    before = compiled(site, rows=(1, 2), settings=settings)
    monkeypatch.setattr(
        pack_fit, "_resolve", lambda name: sdxl_policy_with_evidence("registry_evidence")
    )
    after = compiled(site, rows=(1, 2), settings=settings)

    for mine, theirs in zip(after.records, before.records, strict=True):
        same_job(mine, theirs)
    assert after.settings == before.settings == settings
    assert "not_applied" not in after.provenance_extra
    assert after.lines == before.lines


def test_zimage_keeps_the_stages_its_profile_runs_and_leaves_out_the_face_pass_lora() -> None:
    """Its ADetailer and upscale features name the stage they follow (txt2img); that is not "unsupported"."""

    policy = resolve(ZIMAGE)
    assert {"adetailer", "upscale"} <= set(policy.stages)
    assert hidden_stages(policy) == ("img2img",)
    assert (
        "face_lora" in settings_fit(policy, KEYS).hidden
    )  # its LoRAs are admitted in txt2img only
