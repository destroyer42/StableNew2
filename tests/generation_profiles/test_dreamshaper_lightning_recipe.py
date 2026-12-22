"""DreamShaper XL Lightning DPM++ SDE gets its author's low-step recipe, by exact file hash only."""

from dataclasses import replace
from types import SimpleNamespace

from src.generation_profiles.contract import IDENTITY_MODEL, KIND_RESEARCH, ModelIdentity
from src.generation_profiles.evidence_baseline import (
    DREAMSHAPER_XL_LIGHTNING_SETTINGS,
    DREAMSHAPER_XL_LIGHTNING_SHA256,
    baseline_catalog,
)
from src.generation_profiles.service import GenerationProfileService
from src.generation_profiles.store import GenerationProfileStore

IDENTITY = ModelIdentity(
    IDENTITY_MODEL,
    "model:sdxl:dreamshaperxl_lightningdpmsde",
    "sdxl",
    display_name="dreamshaperXL_lightningDPMSDE.safetensors",
    model_key="dreamshaperxl_lightningdpmsde",
    sha256=DREAMSHAPER_XL_LIGHTNING_SHA256,
)


def test_exact_file_gets_the_authors_low_step_recipe():
    profile = baseline_catalog().exact_profile(IDENTITY)
    assert profile is not None and profile.kind == KIND_RESEARCH
    assert profile.settings == {
        "sampler_name": "DPM++ SDE",
        "scheduler": "Karras",
        "steps": 6,
        "cfg_scale": 2.0,
        "width": 1024,
        "height": 1024,
    }
    assert profile.settings == DREAMSHAPER_XL_LIGHTNING_SETTINGS
    assert "vae" in profile.unavailable  # the checkpoint's own VAE stays


def test_recipe_never_attaches_by_name_or_to_other_bytes():
    catalog = baseline_catalog()
    assert catalog.exact_profile(replace(IDENTITY, sha256="b" * 64)) is None
    assert catalog.exact_profile(replace(IDENTITY, sha256=None)) is None


def test_it_is_the_recipe_the_picker_and_batches_apply(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.generation_profiles.evidence_catalog.load_operator_catalog", baseline_catalog
    )
    resolver = SimpleNamespace(verifies_turbo=lambda *a, **k: False)
    service = GenerationProfileService(GenerationProfileStore(tmp_path / "profiles"), resolver)
    preferred, missing = service.preferred_ref(IDENTITY)
    assert missing is None and preferred is not None
    profile = service.get(preferred, IDENTITY)
    assert profile.settings["steps"] == 6 and profile.settings["cfg_scale"] == 2.0
    other, _ = service.preferred_ref(
        replace(IDENTITY, sha256="c" * 64, key="model:sdxl:other", model_key="other")
    )
    assert other is None or not other.profile_id.startswith("research-bytes-")
