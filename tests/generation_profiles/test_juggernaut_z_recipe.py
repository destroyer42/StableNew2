"""Juggernaut Z FP8 (full and Fast) get their author's recipe by exact file hash, though the registry cannot classify them."""

import pytest

from src.generation_profiles.evidence_baseline import (
    JUGGERNAUT_Z_FAST_FP8_SETTINGS,
    JUGGERNAUT_Z_FAST_FP8_SHA256,
    JUGGERNAUT_Z_FP8_SETTINGS,
    JUGGERNAUT_Z_FP8_SHA256,
    baseline_catalog,
)
from src.generation_profiles.identity import ModelIdentityResolver
from src.generation_profiles.service import GenerationProfileService
from src.generation_profiles.store import GenerationProfileStore

FULL = "juggernautZ_v10ByRundiffusion_pruned_fp8.safetensors"
FAST = "juggernautZ_v10FastBy_pruned_fp8.safetensors"
SHAS = {FULL: JUGGERNAUT_Z_FP8_SHA256, FAST: JUGGERNAUT_Z_FAST_FP8_SHA256}
#: What the 72-model batch of 2026-12-21 gave every model without a recipe.
BATCH_DEFAULTS = {
    "sampler_name": "DPM++ 2M",
    "scheduler": "Karras",
    "steps": 30,
    "cfg_scale": 7.0,
    "width": 768,
    "height": 1024,
}
CATALOGS = {"sampler_name": ["DPM++ 2M", "Euler"], "scheduler": ["Karras", "Beta"]}


def _service(tmp_path, monkeypatch, shas=SHAS):
    monkeypatch.setattr(
        "src.generation_profiles.evidence_catalog.load_operator_catalog", baseline_catalog
    )
    # As on the owner's PC: no registry family for these files (a diffusion-model-only file), but the bytes are known.
    resolver = ModelIdentityResolver(family_lookup=lambda name: None, sha_lookup=shas.get)
    return GenerationProfileService(GenerationProfileStore(tmp_path / "profiles"), resolver)


@pytest.mark.parametrize(
    ("name", "expected"),
    [(FULL, JUGGERNAUT_Z_FP8_SETTINGS), (FAST, JUGGERNAUT_Z_FAST_FP8_SETTINGS)],
)
def test_a_batch_gives_each_file_its_own_recipe(tmp_path, monkeypatch, name, expected):
    service = _service(tmp_path, monkeypatch)
    assert service.resolve(name).identity.family == "unknown"
    plan, profile = service.plan_for_model(name, BATCH_DEFAULTS, catalogs=CATALOGS)
    assert profile is not None and profile.settings == expected
    assert {**BATCH_DEFAULTS, **plan.changes} == {**expected, "width": 768, "height": 1024}


def test_the_two_recipes_are_the_authors():
    assert JUGGERNAUT_Z_FP8_SETTINGS == {
        "sampler_name": "Euler",
        "scheduler": "Beta",
        "steps": 35,
        "cfg_scale": 6.0,
    }
    assert JUGGERNAUT_Z_FAST_FP8_SETTINGS == {
        "sampler_name": "Euler",
        "scheduler": "Beta",
        "steps": 8,
        "cfg_scale": 1.0,
    }


def test_other_bytes_or_unknown_bytes_get_nothing(tmp_path, monkeypatch):
    for shas in ({FULL: "b" * 64}, {}):
        service = _service(tmp_path, monkeypatch, shas)
        plan, profile = service.plan_for_model(FULL, BATCH_DEFAULTS, catalogs=CATALOGS)
        assert profile is None and not plan.changes


def test_an_unclassified_file_is_not_offered_another_files_recipe(tmp_path, monkeypatch):
    service = _service(tmp_path, monkeypatch)
    options = service.options_for(service.resolve(FAST).identity)
    assert [o.profile.settings for o in options] == [JUGGERNAUT_Z_FAST_FP8_SETTINGS]
