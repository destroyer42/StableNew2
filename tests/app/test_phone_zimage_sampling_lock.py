"""The phone side of the Z-Image Turbo sampling lock: fixed descriptors, and a rework that cannot override it."""

from __future__ import annotations

import pytest

from src.app.review_gateway_actions import ActionInput, model_choice_id
from src.app.review_gateway_settings import descriptors, locked_settings
from src.pipeline.sampling_lock import LOCK_METADATA_KEY
from tests.app import test_review_gateway_rework_settings as rework

TURBO = "zImageTurbo_finetune.safetensors"  # a Turbo checkpoint without an exact profile
OTHER_TURBO = "zImageTurbo_other.safetensors"
BASELINE = {**rework.NESTED, "model": TURBO, "config": {"seed": 1234}}


@pytest.fixture(autouse=True)
def _hermetic(tmp_path, monkeypatch):
    from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
    from src.image_backends import masked_inpaint
    from src.pipeline import image_edit_inputs

    monkeypatch.setattr(
        image_edit_inputs, "default_snapshot_root", lambda: tmp_path / "edit_inputs"
    )
    monkeypatch.setattr(rework, "MODELS", [*rework.MODELS, TURBO, OTHER_TURBO])
    monkeypatch.setattr(
        masked_inpaint,
        "RegistryFamilyLookup",
        lambda: lambda name: CompatibilityProfile(
            CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ()
        )
        if name in rework.MODELS
        else None,
    )


@pytest.fixture
def image(tmp_path):
    from PIL import Image

    path = tmp_path / "source.png"
    Image.new("RGB", (64, 64), "#223344").save(path)
    return path


def _compile(tmp_path, image, action, **settings):
    compiler = rework._compiler(tmp_path, BASELINE)
    choice = model_choice_id(OTHER_TURBO) if action == "another_model" else ""
    if action == "aspect_ratio":
        choice = "2x3"
    options = ActionInput(choice, "", tuple(sorted(settings.items())))
    return compiler.compile(action, image, rework._digest(image), (), options)


def _by_key(compiled):
    return {item["key"]: item for item in compiled.adjustable["settings"]}


@pytest.mark.parametrize(
    "action,locked",
    [
        ("another_model", {"cfg": 1.0, "steps": 9, "sampler": "Euler"}),
        ("fix_face", {"ad_cfg": 1.0, "ad_steps": 9}),
        ("fix_both", {"ad_cfg": 1.0, "ad_steps": 9, "ad_hands_cfg": 1.0, "ad_hands_steps": 9}),
    ],
)
def test_the_phone_is_shown_the_locked_settings_as_fixed(tmp_path, image, action, locked):
    shown = _by_key(_compile(tmp_path, image, action))
    for key, value in locked.items():
        assert shown[key]["kind"] == "fixed", key
        assert shown[key]["default"] == value
        assert shown[key]["help"] == "Locked by the Z-Image Turbo profile."
    editable = {key for key, item in shown.items() if item["kind"] != "fixed"}
    assert editable and not editable & set(locked)
    assert any(key.endswith("denoise") for key in editable)  # the owner's lever


def test_a_stale_phone_asking_for_a_locked_value_is_overridden_not_refused(tmp_path, image):
    compiled = _compile(tmp_path, image, "another_model", cfg=7.0, steps=30, denoise=0.55)
    [job] = compiled.records
    assert (job.steps, job.cfg_scale, job.sampler_name, job.scheduler) == (9, 1.0, "Euler", "Beta")
    assert job.stage_chain[0].denoising_strength == 0.55
    assert [change["key"] for change in compiled.changes] == ["denoise"]
    assert job.negative_prompt == ""
    assert job.extra_metadata[LOCK_METADATA_KEY]["note"] == "locked by the Z-Image Turbo profile"


def test_another_models_settings_stay_editable(tmp_path, image):
    compiler = rework._compiler(tmp_path, rework.NESTED)
    compiled = compiler.compile(
        "fix_face", image, rework._digest(image), (), ActionInput("", "", (("ad_cfg", 8.0),))
    )
    shown = _by_key(compiled)
    assert shown["ad_cfg"]["kind"] == "number"
    assert locked_settings("fix_face", compiled.records[0]) == {}


def test_the_catalog_without_an_image_cannot_lock_anything():
    assert all(item["kind"] != "fixed" for item in descriptors("fix_face")["settings"])
