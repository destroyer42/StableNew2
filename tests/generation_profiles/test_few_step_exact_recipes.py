"""RealVisXL V5 Lightning and Realistic Vision V5.1 Hyper get their authors' few-step recipes, by file hash only."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from src.generation_profiles.contract import IDENTITY_MODEL, KIND_RESEARCH, ModelIdentity
from src.generation_profiles.evidence_baseline import FEW_STEP_EXACT_RECIPES, baseline_catalog
from src.generation_profiles.service import GenerationProfileService
from src.generation_profiles.store import GenerationProfileStore

EXPECTED = {
    "realvisxl_v50_lightning": ("sdxl", "DPM++ SDE", "Karras", 5, 1.5),
    "realistic_vision_v51_hyper": ("sd1", "DPM++ SDE", "Karras", 6, 2.0),
}


def _identity(key: str, family: str, sha256: str) -> ModelIdentity:
    return ModelIdentity(
        IDENTITY_MODEL,
        f"model:{family}:{key}",
        family,
        display_name=f"{key}.safetensors",
        model_key=key,
        sha256=sha256,
    )


CASES = [
    (key, family, sha, settings) for key, family, sha, _, settings, _ in FEW_STEP_EXACT_RECIPES
]


def test_the_table_is_the_two_reviewed_files():
    assert {
        key: (family, s["sampler_name"], s["scheduler"], s["steps"], s["cfg_scale"])
        for key, family, _, s in CASES
    } == EXPECTED


@pytest.mark.parametrize(("key", "family", "sha", "settings"), CASES)
def test_exact_file_gets_its_authors_recipe(key, family, sha, settings):
    identity = _identity(key, family, sha)
    profile = baseline_catalog().exact_profile(identity)
    assert profile is not None and profile.kind == KIND_RESEARCH
    assert {field: profile.settings[field] for field in settings} == settings
    assert "vae" in profile.unavailable  # the checkpoint's own VAE stays


@pytest.mark.parametrize(("key", "family", "sha", "settings"), CASES)
def test_recipe_never_attaches_by_name_or_to_other_bytes(key, family, sha, settings):
    catalog = baseline_catalog()
    identity = _identity(key, family, sha)
    assert catalog.exact_profile(replace(identity, sha256="b" * 64)) is None
    assert catalog.exact_profile(replace(identity, sha256=None)) is None


@pytest.mark.parametrize(("key", "family", "sha", "settings"), CASES)
def test_it_is_the_recipe_the_picker_and_batches_apply(
    tmp_path, monkeypatch, key, family, sha, settings
):
    monkeypatch.setattr(
        "src.generation_profiles.evidence_catalog.load_operator_catalog", baseline_catalog
    )
    resolver = SimpleNamespace(verifies_turbo=lambda *a, **k: False)
    service = GenerationProfileService(GenerationProfileStore(tmp_path / "profiles"), resolver)
    preferred, missing = service.preferred_ref(_identity(key, family, sha))
    assert missing is None and preferred is not None
    profile = service.get(preferred, _identity(key, family, sha))
    assert profile.settings["steps"] == settings["steps"]
    assert profile.settings["cfg_scale"] == settings["cfg_scale"]
    assert profile.settings["sampler_name"] == settings["sampler_name"]
