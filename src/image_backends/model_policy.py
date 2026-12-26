"""Model-family capability / operator-policy registry (PR-IMG-130A).

One pure, GUI-free answer to "what may StableNew present and accept for this image model?". It keeps four
concepts distinct and is none of them:

* **backend/runtime identity** (``forge_webui`` / ``a1111_webui``): configuration, never inferred here;
* **model family** (``sdxl``, ``flux2_klein``, ``unknown`` ...): from the exact qualified profile first, else from
  ``AssetRegistry`` compatibility evidence (the single local family-evidence authority). Unknown and conflicting
  evidence stay unknown/conflicting; nothing is guessed, in particular nothing unclassified is labelled SDXL;
* **exact qualified executable profile** (``flux2_klein_4b_fp8@v2``): the immutable, versioned profile in
  ``forge_klein_profile``. A persisted reference resolves to the version it froze; this module only *projects* it;
* **capability / operator policy** (``ModelPolicy``): which controls are configurable, supported-but-fixed or
  unsupported, which optional features are supported, and read-only hooks for prompt dialect and Learning.

This is not a second executor, compiler, scanner or hash authority. The compiler still freezes and rejects exact
semantics through the profile (``apply_model_compile_policy`` dispatches to the existing Klein compile policy); the GUI
projects the same policy but is advisory. Nothing here performs I/O at import; the optional family lookup reads only
the registry's persisted snapshot (no scan, no hashing, no network). ``src/learning/model_profiles.py`` is a different,
older concept (learning/style priors) and is deliberately not merged with this one.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

# Names importers of this module could already take before the split.
from src.assets.flux_variant import VARIANT_FLUX1_SCHNELL as VARIANT_FLUX1_SCHNELL
from src.assets.flux_variant import (
    variant_from_architecture,
)
from src.assets.presence import records_with_present_file as records_with_present_file
from src.image_backends.comfy_ideogram46_profile import Ideogram46Profile as Ideogram46Profile
from src.image_backends.comfy_ideogram46_profile import (
    ideogram46_policy_note as ideogram46_policy_note,
)
from src.image_backends.comfy_ideogram46_profile import (
    ideogram46_profile_for_model,
)
from src.image_backends.comfy_klein_profile import (
    KLEIN_NEGATIVE_COST_NOTE as KLEIN_NEGATIVE_COST_NOTE,
)
from src.image_backends.comfy_klein_profile import KleinComfyProfile as KleinComfyProfile
from src.image_backends.comfy_klein_profile import (
    klein_comfy_profile_for_model,
)
from src.image_backends.comfy_qwen_edit import QwenEditProfile as QwenEditProfile
from src.image_backends.comfy_qwen_image_profile import (
    LATEST_QWEN_IMAGE_20B_FP8_PROFILE,
    apply_qwen_image_compile_policy,
    frozen_qwen_image_profile,
    qwen_image_profile_for_model,
    qwen_image_selected,
)
from src.image_backends.comfy_qwen_image_profile import QwenImageProfile as QwenImageProfile
from src.image_backends.comfy_zimage_profile import zimage_comfy_profile_for_model
from src.image_backends.diffusers_ideogram4_profile import (
    IDEOGRAM4_PROFILE_LATEST,
    apply_ideogram4_compile_policy,
    frozen_profile_is_ideogram4,
    ideogram4_selected,
    is_ideogram4_model_name,
)
from src.image_backends.diffusers_ideogram4_profile import Ideogram4Profile as Ideogram4Profile
from src.image_backends.exact_model_profile import (
    ExactModelProfile,
    model_profile_for_model,
    resolve_model_profile,
)
from src.image_backends.forge_flux1_profile import Flux1Profile as Flux1Profile
from src.image_backends.forge_flux1_profile import (
    apply_flux1_compile_policy,
    flux1_profile_for_variant,
    flux1_selected,
    frozen_profile_is_flux1,
)
from src.image_backends.forge_klein_profile import (
    KLEIN_PROFILE_ID,
    apply_klein_compile_policy,
    is_klein_transformer_name,
    klein_selected,
    latest_klein_profile,
)
from src.image_backends.forge_zimage_profile import (
    FIXED_CLIP_SKIP,
    ZImageProfile,
    apply_zimage_compile_policy,
    drop_seed_variation,
    is_zimage_transformer_name,
    latest_zimage_profile,
    override_locked_values,
    project_shared_baseline,
    require_zimage_options,
    reset_zimage_inapplicable,
    snap_zimage_size,
    turbo_lock_for,
    turbo_lock_selected,
    validate_zimage_config,
    zimage_selected,
    zimage_selected_profile,
)
from src.image_backends.forge_zimage_profile import ZIMAGE_TURBO_LOCK as ZIMAGE_TURBO_LOCK
from src.image_backends.forge_zimage_profile import SamplingLock as SamplingLock
from src.image_backends.image_backend_types import A1111_IMAGE_BACKEND_ID as A1111_IMAGE_BACKEND_ID
from src.image_backends.image_backend_types import (
    COMFY_IMAGE_BACKEND_ID,
    FORGE_IMAGE_BACKEND_ID,
    normalize_image_backend_options,
    resolve_image_backend_id,
)
from src.image_backends.model_policy_builders import (
    _flux1_policy as _flux1_policy,
)
from src.image_backends.model_policy_builders import (
    _ideogram4_policy as _ideogram4_policy,
)
from src.image_backends.model_policy_builders import (
    _ideogram46_policy as _ideogram46_policy,
)
from src.image_backends.model_policy_builders import (
    _klein_comfy_policy as _klein_comfy_policy,
)
from src.image_backends.model_policy_builders import (
    _locked_controls as _locked_controls,
)
from src.image_backends.model_policy_builders import (
    _qwen_image_policy as _qwen_image_policy,
)
from src.image_backends.model_policy_builders import (
    _qwen_steps_policy as _qwen_steps_policy,
)
from src.image_backends.model_policy_builders import (
    _sdxl_policy as _sdxl_policy,
)
from src.image_backends.model_policy_builders import (
    _size_control as _size_control,
)
from src.image_backends.model_policy_builders import (
    _size_list as _size_list,
)
from src.image_backends.model_policy_builders import (
    _unverified_policy as _unverified_policy,
)
from src.image_backends.model_policy_builders import (
    _with_sampling_lock as _with_sampling_lock,
)
from src.image_backends.model_policy_builders import (
    _zimage_lora_note as _zimage_lora_note,
)
from src.image_backends.model_policy_builders import (
    _zimage_size_note as _zimage_size_note,
)
from src.image_backends.model_policy_builders import (
    policy_for_profile as policy_for_profile,
)
from src.image_backends.model_policy_builders import (
    sdxl_policy_with_evidence as sdxl_policy_with_evidence,
)
from src.image_backends.model_policy_builders import (
    unclassified_policy as unclassified_policy,
)
from src.image_backends.model_policy_lookup import (
    RegistryFamilyLookup as RegistryFamilyLookup,
)
from src.image_backends.model_policy_lookup import (
    _model_key as _model_key,
)
from src.image_backends.model_policy_lookup import (
    registry_variant_lookup as registry_variant_lookup,
)
from src.image_backends.model_policy_types import (
    _CONFIGURABLE as _CONFIGURABLE,
)
from src.image_backends.model_policy_types import (
    _NAMED_POLICIES as _NAMED_POLICIES,
)
from src.image_backends.model_policy_types import (
    _SUPPORTED as _SUPPORTED,
)
from src.image_backends.model_policy_types import (
    _UNSUPPORTED as _UNSUPPORTED,
)
from src.image_backends.model_policy_types import (
    _UNVERIFIED as _UNVERIFIED,
)
from src.image_backends.model_policy_types import (
    CONTROL_CFG as CONTROL_CFG,
)
from src.image_backends.model_policy_types import (
    CONTROL_GEOMETRY as CONTROL_GEOMETRY,
)
from src.image_backends.model_policy_types import (
    CONTROL_SAMPLER as CONTROL_SAMPLER,
)
from src.image_backends.model_policy_types import (
    CONTROL_SCHEDULER as CONTROL_SCHEDULER,
)
from src.image_backends.model_policy_types import (
    CONTROL_STEPS as CONTROL_STEPS,
)
from src.image_backends.model_policy_types import (
    CONTROL_VAE as CONTROL_VAE,
)
from src.image_backends.model_policy_types import (
    DIALECT_NATURAL_LANGUAGE as DIALECT_NATURAL_LANGUAGE,
)
from src.image_backends.model_policy_types import (
    DIALECT_UNSPECIFIED as DIALECT_UNSPECIFIED,
)
from src.image_backends.model_policy_types import (
    DIALECT_WEIGHTED_TAGS as DIALECT_WEIGHTED_TAGS,
)
from src.image_backends.model_policy_types import (
    EVIDENCE_ACCEPTED_UNVERIFIED as EVIDENCE_ACCEPTED_UNVERIFIED,
)
from src.image_backends.model_policy_types import (
    EVIDENCE_CONFLICTING as EVIDENCE_CONFLICTING,
)
from src.image_backends.model_policy_types import (
    EVIDENCE_NONE as EVIDENCE_NONE,
)
from src.image_backends.model_policy_types import (
    EVIDENCE_OBSERVED as EVIDENCE_OBSERVED,
)
from src.image_backends.model_policy_types import (
    EVIDENCE_PROFILE as EVIDENCE_PROFILE,
)
from src.image_backends.model_policy_types import (
    EVIDENCE_REGISTRY as EVIDENCE_REGISTRY,
)
from src.image_backends.model_policy_types import (
    EVIDENCE_STRUCTURAL as EVIDENCE_STRUCTURAL,
)
from src.image_backends.model_policy_types import (
    EVIDENCE_UNKNOWN as EVIDENCE_UNKNOWN,
)
from src.image_backends.model_policy_types import (
    FAMILY_FLUX as FAMILY_FLUX,
)
from src.image_backends.model_policy_types import (
    FAMILY_FLUX1 as FAMILY_FLUX1,
)
from src.image_backends.model_policy_types import (
    FAMILY_FLUX2_KLEIN as FAMILY_FLUX2_KLEIN,
)
from src.image_backends.model_policy_types import (
    FAMILY_IDEOGRAM4 as FAMILY_IDEOGRAM4,
)
from src.image_backends.model_policy_types import (
    FAMILY_QWEN_IMAGE as FAMILY_QWEN_IMAGE,
)
from src.image_backends.model_policy_types import (
    FAMILY_SDXL as FAMILY_SDXL,
)
from src.image_backends.model_policy_types import (
    FAMILY_UNKNOWN as FAMILY_UNKNOWN,
)
from src.image_backends.model_policy_types import (
    FEATURES as FEATURES,
)
from src.image_backends.model_policy_types import (
    GENERIC_IMAGE_STAGES as GENERIC_IMAGE_STAGES,
)
from src.image_backends.model_policy_types import (
    LORA_POLICIES_NEVER_TRIMMED as LORA_POLICIES_NEVER_TRIMMED,
)
from src.image_backends.model_policy_types import (
    LORA_POLICIES_UNPROVEN_LEFT_OUT as LORA_POLICIES_UNPROVEN_LEFT_OUT,
)
from src.image_backends.model_policy_types import (
    LORA_POLICY_FLUX1_NAMED as LORA_POLICY_FLUX1_NAMED,
)
from src.image_backends.model_policy_types import (
    LORA_POLICY_IDEOGRAM4_NAMED as LORA_POLICY_IDEOGRAM4_NAMED,
)
from src.image_backends.model_policy_types import (
    LORA_POLICY_IDEOGRAM46_NAMED as LORA_POLICY_IDEOGRAM46_NAMED,
)
from src.image_backends.model_policy_types import (
    LORA_POLICY_KLEIN_4B_EXPLICIT as LORA_POLICY_KLEIN_4B_EXPLICIT,
)
from src.image_backends.model_policy_types import (
    LORA_POLICY_QWEN_20B_NAMED as LORA_POLICY_QWEN_20B_NAMED,
)
from src.image_backends.model_policy_types import (
    LORA_POLICY_QWEN_21_NAMED as LORA_POLICY_QWEN_21_NAMED,
)
from src.image_backends.model_policy_types import (
    LORA_POLICY_ZIMAGE_NAMED as LORA_POLICY_ZIMAGE_NAMED,
)
from src.image_backends.model_policy_types import (
    LORA_POLICY_ZIMAGE_PINNED as LORA_POLICY_ZIMAGE_PINNED,
)
from src.image_backends.model_policy_types import (
    POLICY_ID_SDXL as POLICY_ID_SDXL,
)
from src.image_backends.model_policy_types import (
    POLICY_ID_UNVERIFIED as POLICY_ID_UNVERIFIED,
)
from src.image_backends.model_policy_types import (
    QUALIFIED_REGISTRY_POLICY_IDS as QUALIFIED_REGISTRY_POLICY_IDS,
)
from src.image_backends.model_policy_types import (
    SDXL_RUN_EVIDENCE as SDXL_RUN_EVIDENCE,
)
from src.image_backends.model_policy_types import (
    STAGE_ADETAILER as STAGE_ADETAILER,
)
from src.image_backends.model_policy_types import (
    STAGE_IMG2IMG as STAGE_IMG2IMG,
)
from src.image_backends.model_policy_types import (
    STAGE_TXT2IMG as STAGE_TXT2IMG,
)
from src.image_backends.model_policy_types import (
    STAGE_UPSCALE as STAGE_UPSCALE,
)
from src.image_backends.model_policy_types import (
    VALUE_CONTROLS as VALUE_CONTROLS,
)
from src.image_backends.model_policy_types import (
    ControlMode as ControlMode,
)
from src.image_backends.model_policy_types import (
    ControlPolicy as ControlPolicy,
)
from src.image_backends.model_policy_types import (
    FamilyLookup as FamilyLookup,
)
from src.image_backends.model_policy_types import (
    FeaturePolicy as FeaturePolicy,
)
from src.image_backends.model_policy_types import (
    ModelPolicy as ModelPolicy,
)
from src.image_backends.model_policy_types import (
    Support as Support,
)
from src.image_backends.model_policy_types import (
    _controls as _controls,
)
from src.image_backends.model_policy_types import (
    _features as _features,
)
from src.image_backends.seed_variation_settings import has_seed_variation, reset_seed_variation
from src.image_backends.zimage_base import unproven_zimage

# -- resolution -------------------------------------------------------------------------------------------------


def policy_for_model_profile_reference(backend_options: Any) -> ModelPolicy | None:
    """The policy of the exact profile version a persisted NJR froze (``None`` without a profile reference).

    A malformed/unknown reference raises ``KleinProfileError`` exactly as before: it is never reinterpreted.
    """

    profile = resolve_model_profile(backend_options)
    return None if profile is None else policy_for_profile(profile)


def resolve_model_profile_for_policy(policy: ModelPolicy) -> ExactModelProfile | None:
    """The immutable exact profile a policy projects (``None`` for an ordinary or unverified target)."""

    if policy.profile_ref is None:
        return None
    return resolve_model_profile({"image": {"model_profile": dict(policy.profile_ref)}})


def resolve_model_policy(
    model_name: str | None, *, family_lookup: FamilyLookup | None = None
) -> ModelPolicy:
    """The checkpoint's policy, with its family's sampling lock projected onto it (Z-Image Turbo)."""

    policy = _resolve_checkpoint_policy(model_name, family_lookup=family_lookup)
    lock = turbo_lock_for(model_name)
    if (
        lock is None or policy.profile_ref is not None
    ):  # the exact profile states its fixed values itself
        return policy
    return _with_sampling_lock(policy, lock)


def _resolve_checkpoint_policy(
    model_name: str | None, *, family_lookup: FamilyLookup | None = None
) -> ModelPolicy:
    """The policy for a selected checkpoint: exact qualified profile, else registry evidence, else unverified.

    The exact Klein identity (whole-name match, never a substring) is consulted before any family inference.
    ``family_lookup`` is optional and must be cheap and non-scanning (the registry's persisted snapshot).
    """

    if is_klein_transformer_name(model_name):
        return policy_for_profile(latest_klein_profile())
    if is_zimage_transformer_name(model_name):
        return policy_for_profile(latest_zimage_profile(model_name))
    klein_comfy = klein_comfy_profile_for_model(model_name)
    if klein_comfy is not None:
        return policy_for_profile(klein_comfy)
    zimage_comfy = zimage_comfy_profile_for_model(model_name)
    if zimage_comfy is not None:
        return policy_for_profile(zimage_comfy)
    ideogram46 = ideogram46_profile_for_model(model_name)
    if ideogram46 is not None:
        return policy_for_profile(ideogram46)
    if is_ideogram4_model_name(model_name):
        return policy_for_profile(IDEOGRAM4_PROFILE_LATEST)
    qwen = qwen_image_profile_for_model(model_name, structural=False)
    if qwen is not None:
        return policy_for_profile(qwen)
    if not str(model_name or "").strip() or family_lookup is None:
        return _unverified_policy(FAMILY_UNKNOWN, EVIDENCE_NONE)
    try:
        compat = family_lookup(str(model_name))
    except Exception:  # noqa: BLE001 - an unreadable cache is absent evidence, never a guess
        compat = None
    if compat is None:
        return _unverified_policy(FAMILY_UNKNOWN, EVIDENCE_NONE)
    status = getattr(getattr(compat, "status", None), "value", "")
    if status == "conflicting":
        return _unverified_policy(FAMILY_UNKNOWN, EVIDENCE_CONFLICTING)
    if getattr(compat, "structural_error", None) or getattr(
        compat, "checkpoint_architecture", None
    ) in ("sdxl_refiner", "sdxl_inpaint"):
        return _unverified_policy(FAMILY_UNKNOWN, EVIDENCE_UNKNOWN)
    family = getattr(compat, "family", None)
    if status != "resolved" or family is None:
        return _unverified_policy(FAMILY_UNKNOWN, EVIDENCE_UNKNOWN)
    family_value = str(getattr(family, "value", family))
    architecture = getattr(compat, "checkpoint_architecture", None)
    if family_value == FAMILY_QWEN_IMAGE and architecture == "qwen_image_20b_fp8":
        return policy_for_profile(LATEST_QWEN_IMAGE_20B_FP8_PROFILE)
    if family_value == "z_image":
        policy_id, display_name, refusal = unproven_zimage(model_name)
        return ModelPolicy(
            policy_id=policy_id,
            family=family_value,
            display_name=display_name,
            evidence=EVIDENCE_STRUCTURAL,
            allowed_backends=(FORGE_IMAGE_BACKEND_ID,),
            controls=_controls(),
            features=_features(_UNSUPPORTED),
            stages=(),
            modes=(),
            prompt_dialect=DIALECT_NATURAL_LANGUAGE,
            note=refusal,
            refusal=refusal,
        )
    if family_value == FAMILY_SDXL:
        return _sdxl_policy(EVIDENCE_REGISTRY)
    if family_value == FAMILY_FLUX:
        # PR-IMG-FLUX-130: a transformer-only FLUX layout class recorded from structure. A bundled (all-in-one) FLUX
        # checkpoint and a filename/metadata-only FLUX label keep the previous labelled-but-unverified projection.
        layout = variant_from_architecture(architecture)
        executable = flux1_profile_for_variant(layout)
        if executable is not None:
            return policy_for_profile(executable)
        if layout is not None and not layout[1]:
            from src.image_backends.flux_refused_policy import flux_refused_policy_for

            return flux_refused_policy_for(layout[0], str(model_name), family_lookup)
    return _unverified_policy(
        family_value, EVIDENCE_REGISTRY
    )  # sd1/sd2/sd3/flux: labelled, never qualified


# -- compiler seam ----------------------------------------------------------------------------------------------

_COMPILE_POLICIES: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    KLEIN_PROFILE_ID: apply_klein_compile_policy,
}


def normalize_profile_owned_values(
    config: dict[str, Any], changes: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Replace inherited values the selected exact profile itself owns with the profile's own (in place).

    The one effective-configuration normalization (PR-IMG-MODELS-159): sampling, VAE, CLIP skip, prompt optimizer and
    global prompt terms/flags, plus what Z-Image cannot apply (seed resize; hires fix, refiner, restore faces,
    tiling, styles and a diffusion upscale: ``reset_zimage_inapplicable``) and a size it does not admit (swapped for
    the nearest admitted one). Counts, the main seed, the other stages, assets, other optional features and every other
    model's geometry are never touched, so ``apply_model_compile_policy`` still refuses a genuine conflict. A no-op
    for every other model. ``changes`` optionally receives content-free records of what changed.
    """

    if zimage_selected(config):
        drop_seed_variation(config, changes)
        reset_zimage_inapplicable(config, changes)
        snap_zimage_size(config, changes)
        return project_shared_baseline(config, changes)
    lock = turbo_lock_selected(config)
    if lock is not None:
        override_locked_values(config, lock)
    return config


def _variation_support(config: Mapping[str, Any]) -> str:
    """What of the variation seed this configuration's engine applies: ``all``, ``subseed`` (no seed resize) or ``none``.

    Ideogram 4 and 4.6 take one seed, and so does a checkpoint on ComfyUI that is not SDXL. Klein, Z-Image and
    Qwen-Image on ComfyUI mix a second seed (``comfy_seed_variation``) but draw no noise of another size. Forge, A1111
    and SDXL on ComfyUI apply everything; Z-Image on Forge has its own rule (``drop_seed_variation``).
    """

    from src.image_backends.forge_flux1_profile import selected_model_name

    model, given = selected_model_name(config), config.get("backend_options")
    if (
        ideogram4_selected(config)
        or frozen_profile_is_ideogram4(given)
        or ideogram46_profile_for_model(model)
    ):
        return "none"
    if (
        qwen_image_selected(config)
        or frozen_qwen_image_profile(given)
        or klein_comfy_profile_for_model(model)
        or zimage_comfy_profile_for_model(model)
    ):
        return "subseed"
    if model_profile_for_model(model) is not None:  # Klein, Z-Image and FLUX.1 on Forge
        return "all"
    options = normalize_image_backend_options(given, model_name=model or None)
    if resolve_image_backend_id(options) != COMFY_IMAGE_BACKEND_ID:
        return "all"
    policy = resolve_model_policy(model, family_lookup=RegistryFamilyLookup()) if model else None
    return "all" if policy is not None and policy.family == FAMILY_SDXL else "none"


def drop_unsupported_seed_variation(
    config: dict[str, Any], changes: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Switch off the seed-variation settings a fresh run carries that its model or engine cannot apply (in place).

    A working subseed, strength or seed resize left on by another model no longer refuses the job. Each change is
    recorded as ``profile_value_normalized`` (``changes``) and shown in Preview. A frozen job is never passed here, so
    its validator still refuses the value, and a controlled comparison arm (``prepare_candidate_baseline``) does not
    call it either: arms share one seed request.
    """

    if has_seed_variation(config) and (support := _variation_support(config)) != "all":
        reset_seed_variation(config, changes, keep_subseed=support == "subseed")
    return config


def prepare_candidate_baseline(config: dict[str, Any]) -> dict[str, Any]:
    """Independently prepare one candidate's run config from a *shared* comparison baseline (in place).

    Model Comparison starts every arm from one baseline that was authored for some other model. This step replaces
    only the values the exact profile itself owns (sampling, VAE, prompt optimizer, global prompt terms) with the
    profile's own, via the profile's projection; Klein's compile policy already owns those, and an ordinary model is
    untouched. It never changes geometry, counts, seed policy, stages or optional features, so
    ``apply_model_compile_policy`` (run next, unchanged) still refuses a genuine conflict. Unlike an ordinary run, a
    Z-Image arm keeps the study's seed variation and size: changing either for one arm alone would unbalance the
    comparison.
    """

    if zimage_selected(config):
        return project_shared_baseline(config)
    return normalize_profile_owned_values(config)


def apply_model_compile_policy(config: dict[str, Any]) -> dict[str, Any]:
    """Freeze the exact qualified profile semantics of the selected model into a merged run config (in place).

    The compiler consumes the same exact-profile authority the GUI projects and never trusts the GUI: this is the
    one compile-time entry point, a no-op for every model that has no qualified profile (ordinary SDXL work is
    untouched). The per-profile rules live with the immutable profile and are unchanged.
    """

    lock = turbo_lock_selected(config)
    if (
        lock is not None
    ):  # before any profile validator: a conflicting locked value is replaced, never refused
        override_locked_values(config, lock)
    if zimage_selected(config):
        return apply_zimage_compile_policy(config)
    if isinstance(resolve_model_profile(config.get("backend_options")), ZImageProfile):
        raise ValueError("The frozen Z-Image profile requires its exact selected checkpoint")
    if ideogram4_selected(config) or frozen_profile_is_ideogram4(config.get("backend_options")):
        return apply_ideogram4_compile_policy(config)
    if qwen_image_selected(config) or frozen_qwen_image_profile(config.get("backend_options")):
        return apply_qwen_image_compile_policy(config)
    if klein_selected(config):
        return _COMPILE_POLICIES[KLEIN_PROFILE_ID](config)
    if frozen_profile_is_flux1(config.get("backend_options")) or flux1_selected(config):
        return apply_flux1_compile_policy(config)
    return config


# -- one policy result, two configuration shapes (P4-2G) --------------------------------------------------------
@dataclass(frozen=True, slots=True)
class ModelPolicyResult:
    """The one model compile-policy evaluation of a prepared configuration, and its two projections.

    The PromptPack route needs the exact profile's values in two shapes: on the nested resolved configuration (stage
    chain, ADetailer, randomizer and batch inputs, and the exact-profile refusals that precede the Klein review) and on
    the flat payload a record freezes (``workload.config``), whose flattening drops the profile's ``backend_options``,
    its ``txt2img`` section and some keys. ``compile_model_policy`` evaluates the policy once (the nested application,
    unchanged); the flat shape is a projection of that result onto the payload, not a second application. A result
    exists only after the evaluation passed, so a projection can never run before the refusals the evaluation raises.

    ``project_flat`` follows the payload's own checkpoint selection, exactly as the application it replaces did, and the
    profile values it writes come from the exact profile itself (``zimage_selected_profile()``, ``latest_klein_profile()``).
    A future model family adds its evaluation to ``apply_model_compile_policy`` and its projection here, in this module.
    """

    config: dict[str, Any]

    def project_nested(self) -> dict[str, Any]:
        """The evaluated nested configuration (the mapping ``compile_model_policy`` was given, updated in place)."""

        return self.config

    def project_flat(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Write the exact profile's values onto a flat PromptPack payload (in place; returns it).

        A no-op for every payload that selects no exact profile. For Z-Image it re-checks the payload against the
        profile (the flattening adds the rendered prompt and the per-record seed) before filling it; Klein rewrites the
        mirrored flat keys. Reproduces what applying the policy to the same payload wrote, which the legacy
        ``apply_*_compile_policy`` functions pin in tests.
        """

        if zimage_selected(payload):
            return _project_zimage_flat(payload)
        if isinstance(resolve_model_profile(payload.get("backend_options")), ZImageProfile):
            raise ValueError("The frozen Z-Image profile requires its exact selected checkpoint")
        if ideogram4_selected(payload) or frozen_profile_is_ideogram4(
            payload.get("backend_options")
        ):
            return apply_ideogram4_compile_policy(payload)
        if qwen_image_selected(payload) or frozen_qwen_image_profile(
            payload.get("backend_options")
        ):
            return apply_qwen_image_compile_policy(payload)
        if klein_selected(payload):
            return _project_klein_flat(payload)
        if frozen_profile_is_flux1(payload.get("backend_options")) or flux1_selected(payload):
            return apply_flux1_compile_policy(payload)
        return payload


def compile_model_policy(config: dict[str, Any]) -> ModelPolicyResult:
    """Evaluate the model compile policy once on a nested configuration (in place) and return its projections.

    ``apply_model_compile_policy`` is the evaluation; this wraps it so that the nested and the flat shape of one prepared
    configuration are two projections of one result.
    """

    return ModelPolicyResult(apply_model_compile_policy(config))


def _project_zimage_flat(payload: dict[str, Any]) -> dict[str, Any]:
    p = zimage_selected_profile(payload)
    assert p is not None  # the caller projects only a Z-Image selection
    from src.image_backends.comfy_zimage_pose import without_compiled_pose

    # The compiler's own frozen pose unit is judged where the job's engine is known: the Comfy leg takes it, and every
    # Forge check still refuses it.
    validate_zimage_config(without_compiled_pose(payload), adetailer=True, upscale=True, profile=p)
    options = normalize_image_backend_options(
        payload.get("backend_options"), model_name=p.transformer.filename
    )
    require_zimage_options(p, resolve_image_backend_id(options), resolve_model_profile(options))
    payload["backend_options"] = options
    stage = payload.setdefault("txt2img", {})
    defaults: dict[str, Any] = {
        "model": p.transformer.filename,
        "sampler": p.sampler,
        "sampler_name": p.sampler,
        "scheduler": p.scheduler,
        "steps": p.steps,
        "cfg_scale": p.cfg_scale,
        "width": p.geometries[0][0],
        "height": p.geometries[0][1],
        "distilled_cfg_scale": p.distilled_cfg_scale,
        "negative_prompt": "",
        "prompt_optimizer": {"enabled": False},
        "clip_skip": FIXED_CLIP_SKIP,
    }
    for target in (payload, stage):
        for key, value in defaults.items():
            if target.get(key) is None:
                target[key] = copy.deepcopy(value)
    payload.setdefault("prompt_optimizer", {"enabled": False})
    payload["global_prompt_policy_source"] = "frozen_njr"
    payload.setdefault("global_positive_prompt", "")
    payload.setdefault("global_negative_prompt", "")
    pipeline = dict(payload.get("pipeline") or {})
    pipeline.update(apply_global_positive_txt2img=False, apply_global_negative_txt2img=False)
    payload["pipeline"] = pipeline
    return payload


def _project_klein_flat(payload: dict[str, Any]) -> dict[str, Any]:
    profile = latest_klein_profile()
    txt2img = payload.setdefault("txt2img", {})
    if not isinstance(txt2img, dict):
        txt2img = {}
        payload["txt2img"] = txt2img
    txt2img.update(
        vae="",
        sampler_name=profile.sampler,
        scheduler=profile.scheduler,
        steps=profile.steps,
        cfg_scale=profile.cfg_scale,
        negative_prompt="",
        prompt_optimizer={"enabled": False},
        global_positive_prompt="",
        global_negative_prompt="",
        global_prompt_policy_source="frozen_njr",
    )
    for flat, value in (
        ("sampler_name", profile.sampler),
        ("sampler", profile.sampler),
        ("scheduler", profile.scheduler),
        ("steps", profile.steps),
        ("cfg_scale", profile.cfg_scale),
        ("negative_prompt", ""),
        ("vae", ""),
    ):
        if flat in payload:
            payload[flat] = value
    optimizer = payload.get("prompt_optimizer")
    payload["prompt_optimizer"] = {
        **(optimizer if isinstance(optimizer, Mapping) else {}),
        "enabled": False,
    }
    pipeline = dict(payload.get("pipeline") or {})
    pipeline["apply_global_positive_txt2img"] = False
    for key in (
        "apply_global_negative_txt2img",
        "apply_global_negative_img2img",
        "apply_global_negative_adetailer",
        "apply_global_negative_upscale",
    ):
        pipeline[key] = False
    payload["pipeline"] = pipeline
    payload["global_positive_prompt"] = ""
    payload["global_negative_prompt"] = ""
    payload["global_prompt_policy_source"] = "frozen_njr"
    backend_options = dict(payload.get("backend_options") or {})
    image = dict(backend_options.get("image") or {})
    image["model_profile"] = profile.reference()
    backend_options["image"] = image
    payload["backend_options"] = backend_options
    return payload


__all__ = [
    "CONTROL_CFG",
    "CONTROL_GEOMETRY",
    "CONTROL_SAMPLER",
    "CONTROL_SCHEDULER",
    "CONTROL_STEPS",
    "CONTROL_VAE",
    "ControlMode",
    "ControlPolicy",
    "EVIDENCE_ACCEPTED_UNVERIFIED",
    "EVIDENCE_CONFLICTING",
    "EVIDENCE_NONE",
    "EVIDENCE_OBSERVED",
    "EVIDENCE_PROFILE",
    "EVIDENCE_REGISTRY",
    "EVIDENCE_STRUCTURAL",
    "EVIDENCE_UNKNOWN",
    "FAMILY_FLUX",
    "FAMILY_FLUX1",
    "FAMILY_FLUX2_KLEIN",
    "FAMILY_IDEOGRAM4",
    "FAMILY_QWEN_IMAGE",
    "FAMILY_SDXL",
    "FAMILY_UNKNOWN",
    "FEATURES",
    "FeaturePolicy",
    "ModelPolicy",
    "ModelPolicyResult",
    "RegistryFamilyLookup",
    "SDXL_RUN_EVIDENCE",
    "Support",
    "VALUE_CONTROLS",
    "apply_model_compile_policy",
    "compile_model_policy",
    "drop_unsupported_seed_variation",
    "normalize_profile_owned_values",
    "policy_for_model_profile_reference",
    "policy_for_profile",
    "prepare_candidate_baseline",
    "registry_variant_lookup",
    "resolve_model_policy",
    "resolve_model_profile_for_policy",
    "sdxl_policy_with_evidence",
    "unclassified_policy",
]
