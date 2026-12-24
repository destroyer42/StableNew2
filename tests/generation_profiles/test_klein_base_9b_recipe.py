"""FLUX.2 Klein base 9B FP8 gets the publisher's recipe with our own step count, by exact file hash only."""

from dataclasses import replace
from types import SimpleNamespace

from src.generation_profiles.contract import (
    IDENTITY_MODEL,
    KIND_RESEARCH,
    SOURCE_OFFICIAL,
    SOURCE_STABLENEW_TESTED,
    ModelIdentity,
)
from src.generation_profiles.evidence_baseline import (
    KLEIN_BASE_9B_FP8_SHA256,
    KLEIN_BASE_9B_SETTINGS,
    baseline_catalog,
)
from src.generation_profiles.service import GenerationProfileService
from src.generation_profiles.store import GenerationProfileStore

#: The identity the registry gives this file today: family ``flux``, verified bytes.
IDENTITY = ModelIdentity(
    IDENTITY_MODEL,
    "model:flux:flux-2-klein-base-9b-fp8",
    "flux",
    display_name="flux-2-klein-base-9b-fp8.safetensors",
    model_key="flux-2-klein-base-9b-fp8",
    sha256=KLEIN_BASE_9B_FP8_SHA256,
)


def test_exact_file_gets_the_undistilled_recipe_not_sdxl_settings():
    profile = baseline_catalog().exact_profile(IDENTITY)
    assert profile is not None and profile.kind == KIND_RESEARCH
    assert profile.settings == {
        "sampler_name": "Euler",
        "scheduler": "Flux2",
        "steps": 28,
        "cfg_scale": 4.0,
        "width": 1024,
        "height": 1024,
    }
    assert profile.settings == KLEIN_BASE_9B_SETTINGS
    assert "vae" in profile.unavailable  # Forge's module selection supplies the VAE


def test_steps_are_credited_to_our_comparison_and_the_rest_to_the_publisher():
    profile = baseline_catalog().exact_profile(IDENTITY)
    sources = {note.fields[0]: note.source_class for note in profile.evidence}
    assert sources.pop("steps") == SOURCE_STABLENEW_TESTED
    assert set(sources) == set(KLEIN_BASE_9B_SETTINGS) - {"steps"}
    assert set(sources.values()) == {SOURCE_OFFICIAL}


def test_recipe_never_attaches_by_name_or_to_other_bytes():
    catalog = baseline_catalog()
    assert catalog.exact_profile(replace(IDENTITY, sha256="b" * 64)) is None
    assert catalog.exact_profile(replace(IDENTITY, sha256=None)) is None
    # The same bytes under another family label (e.g. SDXL) get nothing either.
    assert catalog.exact_profile(replace(IDENTITY, family="sdxl")) is None


def test_it_is_the_recipe_the_picker_and_batches_apply(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.generation_profiles.evidence_catalog.load_operator_catalog", baseline_catalog
    )
    resolver = SimpleNamespace(verifies_turbo=lambda *a, **k: False)
    service = GenerationProfileService(GenerationProfileStore(tmp_path / "profiles"), resolver)
    preferred, missing = service.preferred_ref(IDENTITY)
    assert missing is None and preferred is not None
    profile = service.get(preferred, IDENTITY)
    assert profile.settings["steps"] == 28 and profile.settings["scheduler"] == "Flux2"
    other, _ = service.preferred_ref(
        replace(IDENTITY, sha256="c" * 64, key="model:flux:other", model_key="other")
    )
    assert other is None or not other.profile_id.startswith("research-bytes-")
