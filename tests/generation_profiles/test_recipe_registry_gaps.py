"""Klein base 9B GGUF recipes, Z-Image base recognition and a recipe's optional flow shift."""

import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest

from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.controller.app_controller_services.pack_model_batch_recipes import (
    RecipeContext,
    resolve_recipe,
)
from src.generation_profiles.contract import (
    RECIPE_FLOW_SHIFT,
    GenerationProfile,
    ModelIdentity,
    ProfileError,
)
from src.generation_profiles.evidence_baseline import (
    KLEIN_BASE_9B_Q6_K_GGUF_SHA256,
    KLEIN_BASE_9B_Q8_0_GGUF_SHA256,
    KLEIN_BASE_9B_SETTINGS,
    baseline_catalog,
)
from src.generation_profiles.evidence_catalog import Claim, EvidenceCatalog
from src.generation_profiles.identity import ModelIdentityResolver
from src.generation_profiles.research import research_profiles
from src.generation_profiles.service import GenerationProfileService
from src.generation_profiles.store import GenerationProfileStore
from src.image_backends.forge_zimage_profile import turbo_lock_for
from src.image_backends.image_backend_types import ImageExecutionRequest
from src.image_backends.model_policy import compile_model_policy, resolve_model_policy
from src.image_backends.webui_family_backend import WebUIFamilyImageBackend
from src.image_backends.zimage_base import (
    ZIMAGE_BASE_POLICY_ID,
    ZIMAGE_BASE_REASON,
    is_zimage_base_name,
)
from src.pipeline.njr_core_v26 import StageConfig
from src.pipeline.prompt_pack_job_builder import PromptPackNormalizedJobBuilder
from src.utils.config import ConfigManager

GGUF = (
    ("flux-2-klein-base-9b-Q6_K.gguf", KLEIN_BASE_9B_Q6_K_GGUF_SHA256),
    ("flux-2-klein-base-9b-Q8_0.gguf", KLEIN_BASE_9B_Q8_0_GGUF_SHA256),
)


def _family(family, architecture=None):
    compat = CompatibilityProfile(CompatibilityStatus.RESOLVED, family, ())
    if architecture:
        compat = replace(compat, checkpoint_architecture=architecture)
    return lambda name: compat


def _service(tmp_path, monkeypatch, resolver, catalog=None):
    monkeypatch.setattr(
        "src.generation_profiles.evidence_catalog.load_operator_catalog",
        lambda: catalog or baseline_catalog(),
    )
    return GenerationProfileService(GenerationProfileStore(tmp_path / "profiles"), resolver)


@pytest.mark.parametrize(("name", "sha"), GGUF)
def test_klein_base_9b_gguf_gets_the_base_recipe_under_its_structural_family(
    tmp_path, monkeypatch, name, sha
):
    """The registry records the Klein 9B layout, so the file's family is ``flux2_klein``, not ``flux``."""

    resolver = ModelIdentityResolver(
        family_lookup=_family(ModelFamily.FLUX, "flux2_klein_9b"), sha_lookup=lambda n: sha
    )
    service = _service(tmp_path, monkeypatch, resolver)
    identity = service.resolve(name).identity
    assert identity.family == "flux2_klein"
    preferred, _ = service.preferred_ref(identity)
    assert service.get(preferred, identity).settings == KLEIN_BASE_9B_SETTINGS

    other = replace(identity, sha256="c" * 64)
    assert service.preferred_ref(other)[0] is None


@pytest.mark.parametrize(
    "name", ["z_image_bf16.safetensors", "zImage_base.safetensors", "Z-Image-Base-Q8.gguf"]
)
def test_z_image_base_is_recognised_and_gets_no_recipe(tmp_path, monkeypatch, name):
    lookup = _family(ModelFamily.Z_IMAGE, "z_image_dit")
    policy = resolve_model_policy(name, family_lookup=lookup)
    assert policy.policy_id == ZIMAGE_BASE_POLICY_ID and policy.family == "z_image"
    assert policy.refusal == ZIMAGE_BASE_REASON and not policy.stages
    assert turbo_lock_for(name) is None

    resolver = ModelIdentityResolver(family_lookup=lookup, sha_lookup=lambda n: "d" * 64)
    service = _service(tmp_path, monkeypatch, resolver)
    resolved = service.resolve(name)
    assert resolved.unverified_reason == ZIMAGE_BASE_REASON
    assert service.preferred_ref(resolved.identity)[0] is None


@pytest.mark.parametrize(
    "name",
    [
        "zImageTurbo_turbo.safetensors",
        "zImageTurboQuantized_fp8ScaledE4m3fnKJ.safetensors",
        "juggernautZ_v10ByRundiffusion_pruned_fp8.safetensors",
        "z_image_turbo_bf16.safetensors",
    ],
)
def test_other_z_image_files_are_not_called_base(name):
    assert not is_zimage_base_name(name)


def _shifted_catalog(shift):
    base = next(r for r in baseline_catalog().records if r.record_id.endswith("q8_0_gguf"))
    claim = Claim(
        "flow_shift", shift, "exact_publisher", base.claims[0].source, "2026-12-24", "test", "high"
    )
    return EvidenceCatalog((replace(base, claims=(*base.claims, claim)),))


def test_a_recipe_may_carry_a_flow_shift_and_a_batch_gets_it(tmp_path, monkeypatch):
    name, sha = GGUF[1]
    resolver = ModelIdentityResolver(
        family_lookup=_family(ModelFamily.FLUX, "flux2_klein_9b"), sha_lookup=lambda n: sha
    )
    for shift, expected in ((3.0, {RECIPE_FLOW_SHIFT: 3.0}), (None, {})):
        catalog = _shifted_catalog(shift) if shift else None
        service = _service(tmp_path, monkeypatch, resolver, catalog)
        recipe = resolve_recipe(RecipeContext(service, {}, {}, {}), name, None)
        assert recipe.values["steps"] == 28
        assert {k: v for k, v in recipe.values.items() if k == RECIPE_FLOW_SHIFT} == expected


def test_flow_shift_round_trips_and_is_checked():
    profile = research_profiles()[0]
    shifted = replace(profile, flow_shift=3)
    assert GenerationProfile.from_dict(shifted.to_dict()).flow_shift == 3.0
    for bad in (0, -1, float("nan"), 101, True, "3"):
        with pytest.raises(ProfileError):
            replace(profile, flow_shift=bad)


def test_no_existing_recipe_changes():
    """None of them carries a shift, so their stored form and every job made from them are as before."""

    catalog = baseline_catalog()
    exact = [
        catalog.exact_profile(
            ModelIdentity(
                kind="model", key="model:m", family=r.family, model_key="m", sha256=r.sha256
            )
        )
        for r in catalog.records
        if r.scope == "exact" and r.asset_kind == "checkpoint"
    ]
    recipes = [p for p in exact if p is not None] + list(research_profiles())
    assert len(recipes) > len(research_profiles())
    for profile in recipes:
        # No shift: nothing is added to the recipe's stored form or, so, to a job made from it.
        assert profile.flow_shift is None and "flow_shift" not in profile.to_dict()


@pytest.mark.parametrize("extra", [{}, {RECIPE_FLOW_SHIFT: 3.0}])
def test_shift_survives_the_config_merge_into_the_stage(tmp_path, extra):
    config = ConfigManager(tmp_path / "presets").resolve_config(
        pack_overrides={}, runtime_params={"txt2img": {"model": "m.safetensors", **extra}}
    )
    merged = compile_model_policy(config).project_nested()
    builder = PromptPackNormalizedJobBuilder.__new__(PromptPackNormalizedJobBuilder)
    chain = builder._build_stage_chain(merged, {"txt2img": True})
    stored = chain[0].to_dict()["extra"]
    assert stored.get(RECIPE_FLOW_SHIFT) == extra.get(RECIPE_FLOW_SHIFT)
    assert (RECIPE_FLOW_SHIFT in stored) == bool(extra)


def _executor_config(extra):
    backend = WebUIFamilyImageBackend.__new__(WebUIFamilyImageBackend)
    request = ImageExecutionRequest(
        backend_id="forge_webui",
        stage_name="txt2img",
        stage_config=StageConfig(stage_type="txt2img", enabled=True, extra=extra).to_dict(),
        output_dir=Path("unused"),
    )
    return backend._txt2img_executor_config(request)


def test_shift_reaches_the_executor_config_only_when_present():
    plain = _executor_config({})
    shifted = _executor_config({RECIPE_FLOW_SHIFT: 3.0})
    assert shifted == {**plain, RECIPE_FLOW_SHIFT: 3.0}


_HEALTHY = {
    "schema": "stablenew.runtime-admission.v1",
    "status": "healthy",
    "reasons": [],
    "cause_codes": [],
}


@pytest.mark.parametrize("extra", [{}, {RECIPE_FLOW_SHIFT: 3.0}])
def test_shift_is_sent_as_distilled_cfg_scale_only_when_present(tmp_path, extra):
    from src.api.client import SDWebUIClient
    from src.pipeline.executor import Pipeline
    from src.utils import StructuredLogger

    with (
        patch.object(Pipeline, "_apply_webui_defaults_once"),
        patch.object(Pipeline, "_ensure_runtime_admissible", return_value=_HEALTHY),
        patch.object(Pipeline, "_ensure_webui_true_ready"),
        patch.object(Pipeline, "_generate_images", return_value=None) as generate,
    ):
        pipeline = Pipeline(SDWebUIClient(base_url="http://127.0.0.1:7860"), StructuredLogger())
        pipeline.client.get_current_model = lambda: "mock-model"
        pipeline.client.get_current_vae = lambda: "Automatic"
        try:
            pipeline.run_txt2img_stage(
                prompt="test prompt",
                negative_prompt="",
                config={"txt2img": {"steps": 20, "width": 512, "height": 512, **extra}},
                output_dir=tmp_path,
                image_name="picture",
            )
        except Exception:  # noqa: BLE001 - no picture comes back; the request is what is checked
            pass
    payload = json.loads(json.dumps(generate.call_args.args[1]))
    assert payload.get("distilled_cfg_scale") == extra.get(RECIPE_FLOW_SHIFT)
