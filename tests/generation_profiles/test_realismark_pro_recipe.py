"""RealisMark Pro gets its author's LCM low-step recipe, by exact file hash only."""

from dataclasses import replace
from types import SimpleNamespace

from src.generation_profiles.contract import IDENTITY_MODEL, KIND_RESEARCH, ModelIdentity
from src.generation_profiles.evidence_baseline import (
    REALISMARK_PRO_SETTINGS,
    REALISMARK_PRO_SHA256,
    baseline_catalog,
)
from src.generation_profiles.service import GenerationProfileService
from src.generation_profiles.store import GenerationProfileStore
from src.image_backends.comfy_sdxl_mapping import SAMPLER_MAP

IDENTITY = ModelIdentity(
    IDENTITY_MODEL,
    "model:sdxl:realismarkplus_realismarkpro",
    "sdxl",
    display_name="realismarkPlus_realismarkPro.safetensors",
    model_key="realismarkplus_realismarkpro",
    sha256=REALISMARK_PRO_SHA256,
)


def test_exact_file_gets_the_authors_lcm_recipe():
    profile = baseline_catalog().exact_profile(IDENTITY)
    assert profile is not None and profile.kind == KIND_RESEARCH
    assert REALISMARK_PRO_SETTINGS == {
        "sampler_name": "LCM",
        "scheduler": "Karras",
        "steps": 12,
        "cfg_scale": 1.0,
    }
    assert {
        key: profile.settings[key] for key in REALISMARK_PRO_SETTINGS
    } == REALISMARK_PRO_SETTINGS
    # The size is not the author's claim: it stays the SDXL family's.
    assert (profile.settings["width"], profile.settings["height"]) == (1024, 1024)
    assert "vae" in profile.unavailable  # the checkpoint's own VAE stays


def test_the_sampler_is_one_comfyui_can_run_too():
    assert SAMPLER_MAP[REALISMARK_PRO_SETTINGS["sampler_name"]] == "lcm"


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
    assert profile.settings["steps"] == 12 and profile.settings["cfg_scale"] == 1.0
    assert profile.settings["sampler_name"] == "LCM"
