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
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any

from src.assets.flux_variant import (
    VARIANT_FLUX1_SCHNELL,
    VARIANT_FLUX2_KLEIN_4B,
    VARIANT_FLUX2_KLEIN_9B,
    variant_from_architecture,
    variant_label,
)
from src.image_backends.comfy_ideogram46_profile import (
    Ideogram46Profile,
    ideogram46_policy_note,
    ideogram46_profile_for_model,
)
from src.image_backends.comfy_klein_profile import (
    KleinComfyProfile,
    klein_comfy_profile_for_model,
    frozen_klein_comfy_profile,
)
from src.image_backends.comfy_qwen_image_profile import (
    LATEST_QWEN_IMAGE_20B_FP8_PROFILE,
    QwenImageProfile,
    apply_qwen_image_compile_policy,
    frozen_qwen_image_profile,
    qwen_image_profile_for_model,
    qwen_image_selected,
)
from src.image_backends.diffusers_ideogram4_profile import (
    IDEOGRAM4_PROFILE_LATEST,
    Ideogram4Profile,
    apply_ideogram4_compile_policy,
    frozen_profile_is_ideogram4,
    ideogram4_selected,
    is_ideogram4_model_name,
)
from src.image_backends.exact_model_profile import (
    ExactModelProfile,
    model_profile_for_model,
    resolve_model_profile,
)
from src.image_backends.forge_flux1_profile import (
    Flux1Profile,
    apply_flux1_compile_policy,
    flux1_profile_for_variant,
    flux1_selected,
    flux_variant_refusal,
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
    ZIMAGE_TURBO_LOCK,
    SamplingLock,
    ZImageProfile,
    apply_zimage_compile_policy,
    drop_seed_variation,
    has_seed_variation,
    is_zimage_transformer_name,
    latest_zimage_profile,
    override_locked_values,
    project_shared_baseline,
    require_zimage_options,
    reset_seed_variation,
    reset_zimage_inapplicable,
    snap_zimage_size,
    turbo_lock_for,
    turbo_lock_selected,
    validate_zimage_config,
    zimage_selected,
    zimage_selected_profile,
)
from src.image_backends.image_backend_types import (
    A1111_IMAGE_BACKEND_ID,
    COMFY_IMAGE_BACKEND_ID,
    FORGE_IMAGE_BACKEND_ID,
    normalize_image_backend_options,
    resolve_image_backend_id,
)
from src.image_backends.model_readiness import z_image_variant_refusal

# -- broad model families (concept B) ---------------------------------------------------------------------------
FAMILY_SDXL = "sdxl"
FAMILY_FLUX2_KLEIN = "flux2_klein"
FAMILY_IDEOGRAM4 = "ideogram4"
FAMILY_QWEN_IMAGE = "qwen_image"
#: FLUX.1 (dev/schnell) layouts (PR-IMG-FLUX-130); the coarse registry family stays ``flux``.
FAMILY_FLUX1 = "flux1"
FAMILY_FLUX = "flux"
FAMILY_UNKNOWN = "unknown"

EVIDENCE_PROFILE = "exact_profile"
EVIDENCE_REGISTRY = "registry_evidence"
EVIDENCE_NONE = "no_evidence"
EVIDENCE_UNKNOWN = "unknown_evidence"
EVIDENCE_CONFLICTING = "conflicting_evidence"
#: A family profile admitted by the checkpoint's structural layout (PR-IMG-FLUX-130): a real profile, but never an
#: exact-identity authority (Model Comparison and other exact-identity consumers keep refusing it).
EVIDENCE_STRUCTURAL = "structural_profile"
#: N1b: this exact checkpoint has completed the operation on this backend through the queue here (observed execution
#: outranks registry classification; owner rule 2026-11-25). Only ``src/image_backends/sdxl_target.py`` assigns it.
EVIDENCE_OBSERVED = "observed_execution"
#: N1b: the registry could not classify the checkpoint (no snapshot, unknown or conflicting), and the operator ran an
#: SDXL-only feature on it after a ``PolicyWarning``. Only ``src/image_backends/sdxl_target.py`` assigns it.
EVIDENCE_ACCEPTED_UNVERIFIED = "accepted_unverified"
#: Evidence tiers an SDXL-only feature (Learning studies, ControlNet, Review edits) runs as SDXL. Registry-verified is
#: one of them, never the only one (N1b).
SDXL_RUN_EVIDENCE: frozenset[str] = frozenset(
    {EVIDENCE_REGISTRY, EVIDENCE_OBSERVED, EVIDENCE_ACCEPTED_UNVERIFIED}
)

POLICY_ID_SDXL = "sdxl"
POLICY_ID_UNVERIFIED = "unverified_generic"

#: Registry-evidenced (ordinary-checkpoint) policies whose capabilities an owner has qualified for studies that
#: compare models. A family with evidence but no entry here (sd1, sd2, sd3, flux ...) stays labelled-but-unqualified;
#: qualifying one means authoring its ``ModelPolicy`` and adding its id here, in this module, with owner approval.
QUALIFIED_REGISTRY_POLICY_IDS: frozenset[str] = frozenset({POLICY_ID_SDXL})

#: ``prompt_dialect`` hook values (guidance for later prompt packages; nothing rewrites a prompt here).
DIALECT_WEIGHTED_TAGS = "sdxl_weighted_tags"
DIALECT_NATURAL_LANGUAGE = "natural_language"
DIALECT_UNSPECIFIED = "unspecified"

#: Names of the existing per-profile LoRA compatibility policy a ``FeaturePolicy`` may point to.
LORA_POLICY_KLEIN_4B_EXPLICIT = "klein_4b_explicit_metadata"
#: KLEIN-NAG-DEFAULT: said where a negative prompt is typed for FLUX.2 Klein on ComfyUI (measured: 1.2 s a picture).
KLEIN_NEGATIVE_COST_NOTE = (
    "A negative prompt adds about a second a picture. Leave it empty to switch it off."
)
LORA_POLICY_ZIMAGE_PINNED = "zimage_pinned_lora"
LORA_POLICY_ZIMAGE_NAMED = "zimage_turbo_explicit_metadata"
LORA_POLICY_FLUX1_NAMED = "flux1_explicit_metadata"
LORA_POLICY_QWEN_20B_NAMED = "qwen_image_20b_explicit_metadata"
LORA_POLICY_QWEN_21_NAMED = "qwen_image_21_explicit_metadata"
LORA_POLICY_IDEOGRAM4_NAMED = "ideogram4_explicit_metadata"
LORA_POLICY_IDEOGRAM46_NAMED = "ideogram46_explicit_metadata"
_NAMED_POLICIES = frozenset(
    {
        LORA_POLICY_ZIMAGE_NAMED,
        LORA_POLICY_FLUX1_NAMED,
        LORA_POLICY_QWEN_20B_NAMED,
        LORA_POLICY_QWEN_21_NAMED,
        LORA_POLICY_IDEOGRAM4_NAMED,
        LORA_POLICY_IDEOGRAM46_NAMED,
    }
)
#: Over the count, these refuse the job and say so; a pack's LoRA is never trimmed away.
LORA_POLICIES_NEVER_TRIMMED = _NAMED_POLICIES | {LORA_POLICY_ZIMAGE_PINNED}
#: A pack LoRA whose file does not say which model it is for is left out with a visible note, so the job still runs. (Klein's
#: published contract keeps such a LoRA and refuses the job.) One typed into the prompt text is always refused instead.
LORA_POLICIES_UNPROVEN_LEFT_OUT = _NAMED_POLICIES

STAGE_TXT2IMG = "txt2img"
STAGE_IMG2IMG = "img2img"
STAGE_ADETAILER = "adetailer"
STAGE_UPSCALE = "upscale"
GENERIC_IMAGE_STAGES = (STAGE_TXT2IMG, STAGE_IMG2IMG, STAGE_ADETAILER, STAGE_UPSCALE)

#: Value controls a policy governs (Base Generation panel).
CONTROL_SAMPLER = "sampler"
CONTROL_SCHEDULER = "scheduler"
CONTROL_STEPS = "steps"
CONTROL_CFG = "cfg_scale"
CONTROL_VAE = "vae"
CONTROL_GEOMETRY = "geometry"
VALUE_CONTROLS = (
    CONTROL_SAMPLER,
    CONTROL_SCHEDULER,
    CONTROL_STEPS,
    CONTROL_CFG,
    CONTROL_VAE,
    CONTROL_GEOMETRY,
)

#: Optional features a policy states a position on.
FEATURES = (
    "negative_prompt",
    "prompt_optimizer",
    "embeddings",
    "lora",
    "hires",
    "refiner",
    "adetailer",
    "controlnet",
    "upscale",
)


class ControlMode(str, Enum):
    CONFIGURABLE = "configurable"
    FIXED = "fixed"  # supported at exactly one authoritative value
    UNSUPPORTED = "unsupported"


class Support(str, Enum):
    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"
    #: StableNew's generic WebUI path still allows it as before, but no qualification claims it for this model.
    UNVERIFIED = "unverified"


@dataclass(frozen=True, slots=True)
class ControlPolicy:
    mode: ControlMode = ControlMode.CONFIGURABLE
    #: The authoritative value when ``FIXED``.
    value: Any = None
    #: Restricted choices (geometry: qualified (width, height) pairs; the first is the default); empty = unrestricted.
    allowed: tuple[Any, ...] = ()
    #: Why the value is fixed, when something other than the model's profile decides it (a sampling lock). Display only:
    #: never part of a frozen Learning policy context.
    reason: str = ""
    #: Geometry only: sizes the picker lists without restricting the choice (the first is the default) ...
    offered: tuple[Any, ...] = ()
    #: ... and the rule a typed size must satisfy (``size_range.SizeRange``).
    size_rule: Any = None


@dataclass(frozen=True, slots=True)
class FeaturePolicy:
    support: Support = Support.SUPPORTED
    #: Upper bound where one exists (for example one LoRA); ``None`` means no bound.
    limit: int | None = None
    #: Reference to an existing, separately owned compatibility policy (LoRA); never a copy of its rules.
    compatibility_policy: str = ""
    #: Empty means every model-supported stage; otherwise support is stage-local.
    stages: tuple[str, ...] = ()

    @property
    def supported(self) -> bool:
        return self.support is Support.SUPPORTED


_CONFIGURABLE = ControlPolicy()
_SUPPORTED = FeaturePolicy()
_UNSUPPORTED = FeaturePolicy(Support.UNSUPPORTED)
_UNVERIFIED = FeaturePolicy(Support.UNVERIFIED)


@dataclass(frozen=True, slots=True)
class ModelPolicy:
    """Read-only capability/operator policy of one model selection (concept D)."""

    policy_id: str
    family: str
    display_name: str
    #: Where the family came from (``exact_profile``, ``registry_evidence``, ``no_evidence``, ``unknown_evidence``,
    #: ``conflicting_evidence``): an ordinary-model family is evidence, never a qualification.
    evidence: str
    controls: Mapping[str, ControlPolicy]
    features: Mapping[str, FeaturePolicy]
    #: Backend ids this policy may run on; empty means "whatever WebUI-family backend is configured".
    allowed_backends: tuple[str, ...] = ()
    required_backend: str | None = None
    #: The exact qualified executable profile reference (``{"id", "version"}``), when one exists.
    profile_ref: Mapping[str, Any] | None = None
    stages: tuple[str, ...] = GENERIC_IMAGE_STAGES
    #: Qualified generation modes (a profile's named modes); defaults to the stages for generic work.
    modes: tuple[str, ...] = GENERIC_IMAGE_STAGES
    prompt_dialect: str = DIALECT_UNSPECIFIED
    #: Operator-facing explanation of fixed/unsupported behavior (policy-authored; the GUI only shows it).
    note: str = ""
    stage_controls: Mapping[str, Mapping[str, ControlPolicy]] = field(default_factory=dict)
    #: Non-empty when StableNew refuses this model outright (shown as the blocking sentence; the backend refuses
    #: independently). Not part of a frozen Learning policy context.
    refusal: str = ""
    #: ``False``: the model takes its own negative text but not the global negative terms.
    global_negative_applies: bool = True
    #: One plain line about what a negative prompt costs on this model; empty when there is nothing to say.
    negative_prompt_note: str = ""

    def control(self, name: str, stage: str | None = None) -> ControlPolicy:
        if stage is not None and name in self.stage_controls.get(stage, {}):
            return self.stage_controls[stage][name]
        return self.controls.get(name, _CONFIGURABLE)

    def feature(self, name: str, stage: str | None = None) -> FeaturePolicy:
        feature = self.features.get(name, _UNVERIFIED)
        if stage is not None and feature.stages and stage not in feature.stages:
            return _UNSUPPORTED
        return feature

    @property
    def qualified(self) -> bool:
        """An exact executable profile exists; this never establishes broad hardware qualification."""

        return self.profile_ref is not None

    @property
    def exact_identity_authority(self) -> bool:
        """The canonical exact profile, not a local byte hash, is this selection's checkpoint-identity authority."""

        return self.profile_ref is not None and self.evidence == EVIDENCE_PROFILE

    @property
    def explicit_capabilities(self) -> bool:
        """Whether the policy takes an explicit position on every optional feature.

        False only for the conservative generic projection (``unverified_generic``): a family label backed by evidence,
        but no qualification states what the model can execute, so nothing may be built on it. Derived from the
        policy's own content, so a frozen policy context needs no new field and an old frozen arm resolves exactly as
        it did before.
        """

        return bool(self.features) and all(
            feature.support is not Support.UNVERIFIED for feature in self.features.values()
        )

    @property
    def constrained(self) -> bool:
        """Whether any value control is fixed or unsupported (the Base Generation panel must project it)."""

        return any(
            self.control(name).mode is not ControlMode.CONFIGURABLE
            or bool(self.control(name).allowed)
            for name in VALUE_CONTROLS
        )

    def learning_variables(self) -> tuple[str, ...]:
        """Settings a Learning experiment may vary for this model (read-only hook for PR-LEARN-130D).

        Derived, never declared: unrestricted configurable value controls, plus the LoRA strength where LoRA is
        supported. Fixed or unsupported controls, qualified-choice geometry and unsupported features are never varied.
        """

        names = [
            name
            for name in VALUE_CONTROLS
            if self.control(name).mode is ControlMode.CONFIGURABLE
            and not self.control(name).allowed
        ]
        if self.feature("lora").supported:
            names.append("lora_strength")
        return tuple(names)


def _controls(**overrides: ControlPolicy) -> dict[str, ControlPolicy]:
    return {name: overrides.get(name, _CONFIGURABLE) for name in VALUE_CONTROLS}


def _features(default: FeaturePolicy, **overrides: FeaturePolicy) -> dict[str, FeaturePolicy]:
    return {name: overrides.get(name, default) for name in FEATURES}


def _zimage_size_note(profile: ZImageProfile) -> str:
    width, height = profile.geometries[0]
    if profile.size_range is None:
        return f"one {width}x{height} image"
    return f"one image ({width}x{height} by default; {profile.size_range.describe()})"


def _zimage_lora_note(profile: ZImageProfile) -> str:
    if not profile.max_loras:
        return ""
    low, high = profile.lora_strength_range
    names = " and ".join(asset.logical_name for asset in profile.loras)
    return (
        f"Up to {profile.max_loras} LoRA tags are admitted: {names}, each at strength {low:g} to {high:g} and "
        f"{profile.lora_combined_strength_max:g} together; "
        + (
            "so is any LoRA whose own file says it was made for Z-Image-Turbo. "
            if profile.admits_named_loras
            else "anything else is refused. "
        )
    )


def _locked_controls(lock: SamplingLock) -> dict[str, ControlPolicy]:
    return {
        control: ControlPolicy(ControlMode.FIXED, value, reason=lock.note)
        for control, value in (
            (CONTROL_SAMPLER, lock.sampler),
            (CONTROL_SCHEDULER, lock.scheduler),
            (CONTROL_STEPS, lock.steps),
            (CONTROL_CFG, lock.cfg_scale),
        )
    }


def _with_sampling_lock(policy: ModelPolicy, lock: SamplingLock) -> ModelPolicy:
    """``policy`` with the locked sampling controls fixed and the negative channel off; nothing else changes.

    Stages, evidence, backends and refusals are untouched, so admission of the checkpoint is exactly as before.
    """

    note = f"{lock.note[:1].upper()}{lock.note[1:]}: {lock.reason}"
    return replace(
        policy,
        controls={**policy.controls, **_locked_controls(lock)},
        features={**policy.features, "negative_prompt": _UNSUPPORTED},
        note=f"{note}\n{policy.note}" if policy.note else note,
    )


# -- policies ---------------------------------------------------------------------------------------------------


def policy_for_profile(profile: ExactModelProfile) -> ModelPolicy:
    """The policy of one exact qualified profile version (v1 admits no LoRA, v2 admits one)."""

    fixed = ControlMode.FIXED
    if isinstance(profile, Ideogram46Profile):
        return _ideogram46_policy(profile)
    if isinstance(profile, KleinComfyProfile):
        return _klein_comfy_policy(profile)
    if isinstance(profile, Ideogram4Profile):
        return _ideogram4_policy(profile)
    if isinstance(profile, QwenImageProfile):
        return _qwen_image_policy(profile)
    if isinstance(profile, Flux1Profile):
        return _flux1_policy(profile)
    if isinstance(profile, ZImageProfile):
        return ModelPolicy(
            policy_id=profile.profile_id,
            family="z_image",
            display_name=profile.display_name,
            evidence=EVIDENCE_PROFILE,
            allowed_backends=(profile.backend_id,),
            required_backend=profile.backend_id,
            profile_ref=profile.reference(),
            stages=(
                STAGE_TXT2IMG,
                *((STAGE_ADETAILER,) if "adetailer" in profile.modes else ()),
                *((STAGE_UPSCALE,) if "upscale" in profile.modes else ()),
            ),
            modes=profile.modes,
            controls=_controls(
                **_locked_controls(ZIMAGE_TURBO_LOCK),
                vae=ControlPolicy(fixed, ""),
                # A version with a size range restricts no choice here; its validator judges the size.
                geometry=_CONFIGURABLE
                if profile.size_range is not None
                else ControlPolicy(fixed, profile.geometries[0], allowed=profile.geometries),
            ),
            # ADetailer only after txt2img in the same job (v2): never a stage of its own, so not in Learning.
            features=_features(
                _UNSUPPORTED,
                adetailer=FeaturePolicy(Support.SUPPORTED, stages=(STAGE_TXT2IMG,))
                if "adetailer" in profile.modes
                else _UNSUPPORTED,
                # FP8 v6 / full precision v4: an upscaler-model upscale (never a sampling pass) ends the chain.
                upscale=FeaturePolicy(Support.SUPPORTED, stages=(STAGE_TXT2IMG,))
                if "upscale" in profile.modes
                else _UNSUPPORTED,
                lora=FeaturePolicy(
                    Support.SUPPORTED,
                    limit=profile.max_loras,
                    compatibility_policy=LORA_POLICY_ZIMAGE_NAMED
                    if profile.admits_named_loras
                    else LORA_POLICY_ZIMAGE_PINNED,
                    stages=(STAGE_TXT2IMG,),
                )
                if profile.max_loras
                else _UNSUPPORTED,
            ),
            prompt_dialect=DIALECT_NATURAL_LANGUAGE,
            note=(
                f"Limited support for {profile.transformer.filename}: exact three-file bundle, managed pinned Forge, "
                "txt2img "
                "(ADetailer may follow in the same job); "
                f"{_zimage_size_note(profile)}, Euler/Beta/9 steps/CFG 1/shift 9 (distilled_cfg_scale). "
                + _zimage_lora_note(profile)
                + "PromptPack compilation adapts weighted prose and omits "
                + ("other structured LoRAs" if profile.max_loras else "structured LoRAs")
                + ", embeddings, negative prompts and the global negative; PromptPack, generic Pipeline and Model Comparison compilation compose enabled global positive "
                "terms into the prompt and replace inherited sampling, CLIP skip and prompt-optimizer settings with the "
                "profile's own (manual prompts are validated, not adapted). "
                "Saved packs are preserved; adaptation is recorded in the queued job. "
                + (
                    "An upscaler-model upscale (Forge extras, no checkpoint run, so no sampling lock) may be the last "
                    "stage; diffusion upscale and hires fix are not admitted. "
                    if "upscale" in profile.modes
                    else ""
                )
                + "Other stages/modifiers and unresolved inline adapter/embedding tokens remain unsupported. "
                + (
                    "No GPU qualification of this file yet. "
                    + ("Its LoRA slot has not been run on the GPU. " if profile.max_loras else "")
                    if profile.qualification_status.startswith("not_gpu_qualified")
                    else "One physical generation was observed; clean-shutdown qualification and repeated-run stability "
                    "remain incomplete. "
                )
                + "Below 32-GB-class total RAM it warns and runs anyway; available RAM/commit are observational, without floors."
            ),
        )
    lora = (
        FeaturePolicy(
            Support.SUPPORTED,
            limit=profile.max_loras,
            compatibility_policy=LORA_POLICY_KLEIN_4B_EXPLICIT,
            stages=(STAGE_TXT2IMG,),
        )
        if profile.max_loras > 0
        else _UNSUPPORTED
    )
    note = (
        f"{profile.display_name} uses fixed distilled settings ({profile.sampler}, {profile.scheduler}, "
        f"{profile.steps} steps, CFG {profile.cfg_scale:g}) and the qualified 768x1024 / 1024x1024 sizes "
        "only. The qualified distilled path uses no standard negative prompt (CFG 1.0 ignores negative text), "
        "so describe what you want positively instead."
    )
    if profile.max_loras > 0:
        note += (
            f" Up to {profile.max_loras} LoRA is supported, and only one whose metadata explicitly names "
            "FLUX.2 Klein 4B; other adapters are shown as not verified and are rejected before generation."
        )
    return ModelPolicy(
        policy_id=profile.profile_id,
        family=FAMILY_FLUX2_KLEIN,
        display_name=profile.display_name,
        evidence=EVIDENCE_PROFILE,
        allowed_backends=(profile.backend_id,),
        required_backend=profile.backend_id,
        profile_ref=profile.reference(),
        stages=(
            STAGE_TXT2IMG,
            STAGE_IMG2IMG,
        ),  # img2img only as the single-reference edit mode, never free-form
        modes=tuple(profile.modes),
        controls=_controls(
            sampler=ControlPolicy(fixed, profile.sampler),
            scheduler=ControlPolicy(fixed, profile.scheduler),
            steps=ControlPolicy(fixed, profile.steps),
            cfg_scale=ControlPolicy(fixed, profile.cfg_scale),
            vae=ControlPolicy(
                fixed, ""
            ),  # the profile loads its own VAE module; no separate selection
            # A restricted choice, not a single value: the qualified sizes are selectable; the first is the default.
            geometry=ControlPolicy(ControlMode.CONFIGURABLE, allowed=tuple(profile.geometries)),
        ),
        features=_features(
            _UNSUPPORTED,
            lora=lora,
        ),
        prompt_dialect=DIALECT_NATURAL_LANGUAGE,
        note=note,
        stage_controls={
            STAGE_IMG2IMG: {
                "denoise_strength": ControlPolicy(fixed, profile.edit_denoising_strength),
            }
        },
    )


def _size_list(sizes: tuple[tuple[int, int], ...]) -> str:
    names = [f"{w}x{h}" for w, h in sizes]
    return ", ".join(names[:-1]) + " and " + names[-1]


def _ideogram46_policy(profile: Ideogram46Profile) -> ModelPolicy:
    """Ideogram 4.6 dev int8 on the managed Comfy backend (IMG-IDEOGRAM46): txt2img (v3: one edit), fixed sampling."""

    fixed = ControlMode.FIXED
    return ModelPolicy(
        policy_id=profile.profile_id,
        family=FAMILY_IDEOGRAM4,
        display_name=profile.display_name,
        evidence=EVIDENCE_PROFILE,
        allowed_backends=(profile.backend_id,),
        required_backend=profile.backend_id,
        profile_ref=profile.reference(),
        stages=(STAGE_IMG2IMG if profile.edits else STAGE_TXT2IMG,),
        modes=profile.modes,
        controls=_controls(
            sampler=ControlPolicy(fixed, profile.sampler),
            scheduler=ControlPolicy(fixed, profile.scheduler),
            steps=ControlPolicy(fixed, profile.steps),
            cfg_scale=ControlPolicy(fixed, profile.cfg_scale),
            vae=ControlPolicy(fixed, ""),
            # An edit has the size of its picture, whose limits are checked when the picture is frozen.
            **({} if profile.edits else {"geometry": _size_control(profile)}),
        ),
        features=_features(
            _UNSUPPORTED,
            lora=FeaturePolicy(
                Support.SUPPORTED,
                limit=profile.max_loras,
                stages=(STAGE_TXT2IMG,),
                compatibility_policy=LORA_POLICY_IDEOGRAM46_NAMED,
            )
            if profile.max_loras
            else _UNSUPPORTED,
        ),
        prompt_dialect=DIALECT_NATURAL_LANGUAGE,
        note=ideogram46_policy_note(profile, _size_list(profile.geometries)),
    )


def without_unfrozen_negative(policy: ModelPolicy, source_config: Any) -> ModelPolicy:
    """A saved Comfy Klein reference without NAG keeps leaving the negative out, as before version 2 was the default."""

    if not (
        policy.global_negative_applies is False and policy.feature("negative_prompt").supported
    ):
        return policy
    options = source_config.get("backend_options") if isinstance(source_config, dict) else None
    frozen = frozen_klein_comfy_profile(options)
    if frozen is None or frozen.supports_negative_prompt:
        return policy
    return replace(
        policy,
        features={**policy.features, "negative_prompt": FeaturePolicy(Support.UNSUPPORTED)},
        negative_prompt_note="",
    )


def _klein_comfy_policy(profile: KleinComfyProfile) -> ModelPolicy:
    """FLUX.2 Klein 4B on the managed Comfy backend (KLEIN-COMFY-1): Forge's locked recipe, txt2img and (v4) edits."""

    fixed = ControlMode.FIXED
    return ModelPolicy(
        policy_id=profile.profile_id,
        family=FAMILY_FLUX2_KLEIN,
        display_name=profile.display_name,
        evidence=EVIDENCE_PROFILE,
        allowed_backends=(profile.backend_id,),
        required_backend=profile.backend_id,
        profile_ref=profile.reference(),
        stages=(STAGE_TXT2IMG, *((STAGE_IMG2IMG,) if profile.max_references else ())),
        modes=profile.modes,
        controls=_controls(
            sampler=ControlPolicy(fixed, profile.sampler),
            scheduler=ControlPolicy(fixed, profile.scheduler),
            steps=ControlPolicy(fixed, profile.steps),
            cfg_scale=ControlPolicy(fixed, profile.cfg_scale),
            vae=ControlPolicy(fixed, ""),
            geometry=_size_control(profile),
        ),
        features=_features(
            _UNSUPPORTED,
            negative_prompt=_SUPPORTED if profile.supports_negative_prompt else _UNSUPPORTED,
            lora=FeaturePolicy(
                Support.SUPPORTED,
                limit=profile.max_loras,
                stages=(STAGE_TXT2IMG,),
                compatibility_policy=LORA_POLICY_KLEIN_4B_EXPLICIT,
            )
            if profile.max_loras
            else _UNSUPPORTED,
        ),
        prompt_dialect=DIALECT_NATURAL_LANGUAGE,
        global_negative_applies=False,
        negative_prompt_note=KLEIN_NEGATIVE_COST_NOTE if profile.supports_negative_prompt else "",
        note=(
            "FLUX.2 Klein 4B FP8 on StableNew's managed ComfyUI, the same files and locked recipe as the Forge profile "
            f"({profile.steps} steps, CFG {profile.cfg_scale:g}), tested sizes {_size_list(profile.geometries)}, one "
            "image per job. "
            + (
                "A negative prompt is applied with NAG (it adds about a second a picture). No LoRA, "
                if profile.supports_negative_prompt
                else "One LoRA made for Klein 4B (not yet compared). No negative prompt, "
                if profile.max_loras
                else "No negative prompt (it has no effect at CFG 1), LoRA, "
            )
            + (
                "embeddings or extra stages. An explicit edit takes one or two reference pictures and no LoRA (not yet "
                "compared). Forge stays the default."
                if profile.max_references
                else "embeddings, editing or extra stages yet. Forge stays the default."
            )
        ),
    )


def _ideogram4_policy(profile: Ideogram4Profile) -> ModelPolicy:
    """Ideogram 4 NF4 via Diffusers (PR-IMG-120): txt2img only, the official presets, the 110R-tested sizes."""

    fixed = ControlMode.FIXED
    return ModelPolicy(
        policy_id=profile.profile_id,
        family=FAMILY_IDEOGRAM4,
        display_name=profile.display_name,
        evidence=EVIDENCE_PROFILE,
        allowed_backends=(profile.backend_id,),
        required_backend=profile.backend_id,
        profile_ref=profile.reference(),
        stages=(STAGE_TXT2IMG,),
        modes=profile.modes,
        controls=_controls(
            sampler=ControlPolicy(fixed, profile.sampler),
            scheduler=ControlPolicy(fixed, profile.scheduler),
            # A restricted choice: each allowed step count is one official preset (the first listed is the default).
            steps=ControlPolicy(
                ControlMode.CONFIGURABLE,
                allowed=(
                    profile.default_steps,
                    *(s for s in profile.allowed_steps if s != profile.default_steps),
                ),
            ),
            cfg_scale=ControlPolicy(fixed, profile.cfg_scale),
            vae=ControlPolicy(fixed, ""),
            geometry=_size_control(profile),
        ),
        features=_features(
            _UNSUPPORTED,
            lora=FeaturePolicy(
                Support.SUPPORTED,
                limit=profile.max_loras,
                stages=(STAGE_TXT2IMG,),
                compatibility_policy=LORA_POLICY_IDEOGRAM4_NAMED,
            )
            if profile.max_loras
            else _UNSUPPORTED,
        ),
        prompt_dialect=DIALECT_NATURAL_LANGUAGE,
        note=(
            "Ideogram 4 NF4 runs in its own contained Diffusers process, one job at a time, after StableNew releases "
            "its own Forge/A1111, Comfy and SVD runtimes. Steps choose the official preset: 12 Turbo, 20 Default, "
            f"48 Quality; tested sizes are {_size_list(profile.geometries)}"
            + (
                f" (other sizes run too: {profile.size_range.describe()}, with a warning above the tested ones)"
                if profile.size_range
                else ""
            )
            + "; 1-4 images per job. "
            "For best results paste an Ideogram JSON caption (checked against the official caption schema before "
            "queueing). Plain text is wrapped into an automatic caption, which is not qualified and may come back as a "
            "grey 'blocked by safety filter' card. "
            + (
                f"Takes {profile.max_loras} LoRA made for Ideogram 4 (not 4.6). No negative prompt, "
                if profile.max_loras
                else "No negative prompt, LoRA, "
            )
            + "embeddings or extra stages. Each job loads "
            "the model again "
            "(about 20 s). Non-commercial licence. Not yet physically qualified in StableNew."
        ),
    )


def _size_control(profile: Any) -> ControlPolicy:
    """A version with a size range lists its sizes without restricting the choice; its validator judges the size."""

    if profile.size_range is not None:
        return ControlPolicy(
            ControlMode.CONFIGURABLE, offered=profile.geometries, size_rule=profile.size_range
        )
    return ControlPolicy(ControlMode.CONFIGURABLE, allowed=profile.geometries)


def _flux1_policy(profile: Flux1Profile) -> ModelPolicy:
    """FLUX.1 txt2img family policy with fixed sampling and verified separate modules."""

    fixed = ControlMode.FIXED
    return ModelPolicy(
        policy_id=profile.profile_id,
        family=FAMILY_FLUX1,
        display_name=profile.display_name,
        evidence=EVIDENCE_STRUCTURAL,
        allowed_backends=(profile.backend_id,),
        required_backend=profile.backend_id,
        profile_ref=profile.reference(),
        stages=(STAGE_TXT2IMG,),
        modes=profile.modes,
        controls=_controls(
            sampler=ControlPolicy(fixed, profile.sampler),
            scheduler=ControlPolicy(fixed, profile.scheduler),
            steps=ControlPolicy(fixed, profile.steps)
            if profile.steps_range is None
            else ControlPolicy(
                ControlMode.CONFIGURABLE,
                reason=f"{profile.steps} steps is the default; other counts are not tested",
            ),
            cfg_scale=ControlPolicy(fixed, profile.cfg_scale),
            vae=ControlPolicy(fixed, ""),
            geometry=_size_control(profile),
        ),
        features=_features(
            _UNSUPPORTED,
            lora=FeaturePolicy(
                Support.SUPPORTED,
                limit=profile.max_loras,
                compatibility_policy=LORA_POLICY_FLUX1_NAMED,
                stages=(STAGE_TXT2IMG,),
            )
            if profile.max_loras
            else _UNSUPPORTED,
        ),
        prompt_dialect=DIALECT_NATURAL_LANGUAGE,
        note=(
            f"{profile.display_name} on managed Forge: {profile.sampler} / {profile.scheduler} / "
            f"{profile.steps} steps{' by default' if profile.steps_range else ''} / CFG {profile.cfg_scale:g}, "
            "one image, txt2img only. "
            f"Requires {', '.join(asset.filename for asset in profile.modules)}. "
            "The transformer SHA-256 is recorded at dispatch. "
            + (
                f"Up to {profile.max_loras} LoRAs, each with a file that says it was made for FLUX.1. "
                "No negative prompt, embeddings or extra stages. "
                if profile.max_loras
                else "No negative prompt, LoRA, embeddings or extra stages. "
            )
            + (
                "Apache-2.0. "
                if profile.transformer_variant == VARIANT_FLUX1_SCHNELL
                else f"Distilled guidance {profile.distilled_cfg_scale:g}"
                + (" by default" if profile.guidance_range else "")
                + ". Non-commercial licence. "
            )
            + "Physical qualification is pending."
        ),
    )


def _flux_refused_policy(variant: str) -> ModelPolicy:
    """A FLUX layout class with no executable profile: labelled precisely, every feature unsupported, refused."""

    family = (
        FAMILY_FLUX1
        if variant == VARIANT_FLUX1_SCHNELL
        else (
            FAMILY_FLUX2_KLEIN
            if variant in (VARIANT_FLUX2_KLEIN_4B, VARIANT_FLUX2_KLEIN_9B)
            else FAMILY_FLUX
        )
    )
    refusal = flux_variant_refusal(variant)
    return ModelPolicy(
        policy_id=f"flux_refused:{variant}",
        family=family,
        display_name=f"{variant_label(variant)} (refused)",
        evidence=EVIDENCE_REGISTRY,
        allowed_backends=(FORGE_IMAGE_BACKEND_ID,),
        controls=_controls(),
        features=_features(_UNSUPPORTED),
        stages=(),
        modes=(),
        prompt_dialect=DIALECT_NATURAL_LANGUAGE,
        note=refusal,
        refusal=refusal,
    )


def _qwen_steps_policy(profile: QwenImageProfile) -> ControlPolicy:
    if profile.steps_range is None:
        return ControlPolicy(ControlMode.FIXED, profile.steps)
    low, high = profile.steps_range
    return ControlPolicy(
        ControlMode.CONFIGURABLE, reason=f"{low} to {high} steps (default {profile.steps})"
    )


def _qwen_image_policy(profile: QwenImageProfile) -> ModelPolicy:
    """Qwen-Image txt2img on the managed Comfy backend with immutable graph values."""

    fixed = ControlMode.FIXED
    return ModelPolicy(
        policy_id=profile.profile_id, family=FAMILY_QWEN_IMAGE, display_name=profile.display_name,
        evidence=EVIDENCE_STRUCTURAL if profile.structural_transformer else EVIDENCE_PROFILE, allowed_backends=(profile.backend_id,), required_backend=profile.backend_id,
        profile_ref=profile.reference(), stages=(STAGE_TXT2IMG,), modes=profile.modes,
        controls=_controls(
            sampler=ControlPolicy(fixed, profile.sampler), scheduler=ControlPolicy(fixed, profile.scheduler),
            steps=_qwen_steps_policy(profile), cfg_scale=ControlPolicy(fixed, profile.cfg_scale),
            vae=ControlPolicy(fixed, ""), geometry=_size_control(profile),
        ),
        features=_features(
            _UNSUPPORTED, negative_prompt=_SUPPORTED if profile.supports_negative_prompt else _UNSUPPORTED,
            lora=FeaturePolicy(
                Support.SUPPORTED, limit=profile.max_loras, stages=(STAGE_TXT2IMG,),
                compatibility_policy=LORA_POLICY_QWEN_20B_NAMED if profile.structural_transformer
                else LORA_POLICY_QWEN_21_NAMED,
            ) if profile.max_loras else _UNSUPPORTED,
        ),
        prompt_dialect=DIALECT_NATURAL_LANGUAGE,
        note=(f"{profile.display_name} runs on StableNew's own managed ComfyUI, one image per job, after StableNew "
              f"releases its own Forge/A1111 and SVD runtimes; ComfyUI is stopped after each job, so each job loads the "
              f"model again. "
              + (
                  f"Steps {profile.steps_range[0]}-{profile.steps_range[1]} (default {profile.steps}), "
                  if profile.steps_range else f"Fixed {profile.steps} steps, "
              )
              + f"cfg {profile.cfg_scale:g}; listed sizes are "
              + (
                  "the model card's own: 1328x1328, 1664x928, 928x1664, 1584x1056 and 1056x1584. "
                  if profile.structural_transformer and profile.version > 1
                  else "the 1-megapixel set (1024x1024 and six aspect ratios). "
              )
              + (
                  f"Other sizes run too ({profile.size_range.describe()}), with a warning above the listed ones. "
                  if profile.size_range else ""
              )
              + "Plain natural-language prompts only: "
              + ("a negative prompt is sent; " if profile.supports_negative_prompt else "no negative prompt, ")
              + (f"up to {profile.max_loras} LoRAs made for this model, no embeddings" if profile.max_loras
                 else "no LoRA, embeddings")
              + " or extra stages. Weights are never downloaded by StableNew. "
              + (
                  f"Requires {profile.text_encoder.filename} and {profile.vae.filename}. "
                  f"Licence: {profile.licence}. "
                  if profile.structural_transformer else "Non-commercial licence (Qwen Research License). "
              )
              + "Not yet physically qualified in StableNew."),
    )  # fmt: skip


def _sdxl_policy(evidence: str) -> ModelPolicy:
    """Existing StableNew behavior for an SDXL-family checkpoint: nothing narrowed, nothing newly claimed qualified.

    ``comfyui`` is allowed for txt2img and img2img: the backend itself refuses hires fix, refiner, ADetailer,
    upscale and ControlNet there with guidance to switch to Forge (never a silent fallback)."""

    return ModelPolicy(
        policy_id=POLICY_ID_SDXL,
        family=FAMILY_SDXL,
        display_name="SDXL",
        evidence=evidence,
        allowed_backends=(FORGE_IMAGE_BACKEND_ID, A1111_IMAGE_BACKEND_ID, COMFY_IMAGE_BACKEND_ID),
        controls=_controls(),
        features=_features(
            _SUPPORTED, controlnet=_UNSUPPORTED
        ),  # the image path exposes no ControlNet
        prompt_dialect=DIALECT_WEIGHTED_TAGS,
    )


def sdxl_policy_with_evidence(evidence: str) -> ModelPolicy:
    """The ordinary SDXL policy carrying ``evidence`` (N1b: observed execution or an accepted unverified family).

    The capability contract is exactly the registry SDXL one; only the evidence tier differs.
    """

    if evidence not in SDXL_RUN_EVIDENCE:
        raise ValueError(f"'{evidence}' is not an SDXL run evidence tier")
    return _sdxl_policy(evidence)


def unclassified_policy(evidence: str = EVIDENCE_UNKNOWN) -> ModelPolicy:
    """The conservative projection for a checkpoint whose family evidence does not count (for example a name hint)."""

    return _unverified_policy(FAMILY_UNKNOWN, evidence)


def _unverified_policy(family: str, evidence: str) -> ModelPolicy:
    """Conservative projection: generic WebUI usability exactly as before, no capability claims, no family guess."""

    return ModelPolicy(
        policy_id=POLICY_ID_UNVERIFIED
        if family == FAMILY_UNKNOWN
        else f"{POLICY_ID_UNVERIFIED}:{family}",
        family=family,
        display_name="Unclassified model"
        if family == FAMILY_UNKNOWN
        else f"{family.upper()} (unqualified)",
        evidence=evidence,
        allowed_backends=(FORGE_IMAGE_BACKEND_ID, A1111_IMAGE_BACKEND_ID),
        controls=_controls(),
        features=_features(_UNVERIFIED, controlnet=_UNSUPPORTED),
        prompt_dialect=DIALECT_UNSPECIFIED,
    )


# -- resolution -------------------------------------------------------------------------------------------------

#: ``family lookup``: model name -> registry ``CompatibilityProfile`` (or ``None`` when nothing is known).
FamilyLookup = Callable[[str], Any]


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
        refusal = z_image_variant_refusal()
        return ModelPolicy(
            policy_id="z_image_variant_unverified",
            family=family_value,
            display_name="Z-Image (variant unverified)",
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
            return _flux_refused_policy(layout[0])
    return _unverified_policy(
        family_value, EVIDENCE_REGISTRY
    )  # sd1/sd2/sd3/flux: labelled, never qualified


def _model_key(name: str) -> str:
    base = os.path.basename(str(name or "").strip().replace("\\", "/"))
    if base.endswith("]") and " [" in base:
        base = base[: base.rindex(" [")]
    lowered = base.strip().lower()
    for ext in (".safetensors", ".sft", ".ckpt", ".pt", ".pth", ".gguf"):
        if lowered.endswith(ext):
            return lowered[: -len(ext)]
    return lowered


class RegistryFamilyLookup:
    """Family evidence from ``AssetRegistry``'s persisted snapshot only (no scan, no hashing; safe on a UI thread).

    A checkpoint is matched by file name. Names that match records with different compatibility outcomes are
    reported as conflicting rather than resolved by picking one. Model Comparison
    readiness can instead bind runtime selections to exact served paths; that
    bounded lookup never falls back to another file with the same basename.
    """

    def __init__(
        self, registry: Any | None = None, *, model_paths: dict[str, Any] | None = None
    ) -> None:
        self._registry = registry
        self._model_paths = model_paths

    def _get_registry(self) -> Any:
        if self._registry is None:
            from src.assets import AssetRegistry

            self._registry = AssetRegistry()
        return self._registry

    def __call__(self, model_name: str) -> Any:
        from src.assets import AssetKind
        from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus

        registry = self._get_registry()
        if self._model_paths is None and getattr(registry, "webui_root", None) is None:
            return None
        from pathlib import Path

        exact = self._model_paths.get(model_name) if self._model_paths is not None else None
        if self._model_paths is not None and exact is None:
            return None
        key = _model_key(model_name)
        found = []
        for record in registry.cached_snapshot().records_for(AssetKind.CHECKPOINT):
            if record.compatibility is None:
                continue
            if any(
                (
                    location.path == Path(exact)
                    if exact is not None
                    else _model_key(location.path.name) == key
                )
                for location in record.locations
                if location.kind is AssetKind.CHECKPOINT
            ):
                found.append(record.compatibility)
        if not found:
            return None
        outcomes = {
            (
                item.status,
                item.family,
                item.checkpoint_architecture in ("sdxl_refiner", "sdxl_inpaint"),
                bool(item.structural_error),
                # Two same-named files of different FLUX layouts are a conflict, never a pick.
                variant_from_architecture(item.checkpoint_architecture),
                item.checkpoint_architecture
                if item.family and item.family.value in ("qwen_image", "z_image")
                else None,
            )
            for item in found
        }
        if len(outcomes) > 1:
            return CompatibilityProfile(CompatibilityStatus.CONFLICTING, None, ())
        return found[0]


def registry_variant_lookup(
    family_lookup: FamilyLookup,
) -> Callable[[str], tuple[str, bool] | None]:
    """Adapt a family lookup to the FLUX structural-variant seam ``forge_flux1_profile.install_variant_lookup`` takes.

    Only a resolved FLUX family with a recorded layout answers; conflicting or unknown evidence answers ``None``.
    """

    def lookup(model_name: str) -> tuple[str, bool] | None:
        compat = family_lookup(model_name)
        family = getattr(compat, "family", None)
        if compat is None or getattr(getattr(compat, "status", None), "value", "") != "resolved":
            return None
        if str(getattr(family, "value", family)) != FAMILY_FLUX:
            return None
        return variant_from_architecture(getattr(compat, "checkpoint_architecture", None))

    return lookup


# -- compiler seam ----------------------------------------------------------------------------------------------

_COMPILE_POLICIES: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    KLEIN_PROFILE_ID: apply_klein_compile_policy,
}


def normalize_profile_owned_values(
    config: dict[str, Any], changes: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Replace inherited values the selected exact profile itself owns with the profile's own (in place).

    The one effective-configuration normalization (PR-IMG-MODELS-159): sampling, VAE, CLIP skip, prompt optimizer and
    global prompt terms/flags, plus what Z-Image cannot apply (seed variation; hires fix, refiner, restore faces,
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


def _backend_cannot_vary_seed(config: Mapping[str, Any]) -> bool:
    """Whether the profile or backend this configuration will run on has no variation seed (LIM-IMAGE item 2).

    Qwen-Image and Ideogram 4 (their frozen graphs and pipeline take one seed), and a checkpoint on the managed
    ComfyUI image backend that is not SDXL (SDXL has StableNew's variation node there). Forge and A1111 apply
    subseed and seed resize, and Z-Image has its own rule (``drop_seed_variation``), so none of them is touched here.
    """

    if (
        qwen_image_selected(config)
        or frozen_qwen_image_profile(config.get("backend_options"))
        or ideogram4_selected(config)
        or frozen_profile_is_ideogram4(config.get("backend_options"))
    ):
        return True
    from src.image_backends.forge_flux1_profile import selected_model_name

    model = selected_model_name(config)
    if model_profile_for_model(model) is not None:  # Z-Image, Klein: their own rules
        return False
    options = normalize_image_backend_options(
        config.get("backend_options"), model_name=model or None
    )
    if resolve_image_backend_id(options) != COMFY_IMAGE_BACKEND_ID:
        return False
    if not model:
        return True
    return resolve_model_policy(model, family_lookup=RegistryFamilyLookup()).family != FAMILY_SDXL


def drop_unsupported_seed_variation(
    config: dict[str, Any], changes: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Switch off the seed-variation settings a fresh run carries for a model or backend that cannot apply them (in place).

    The swap the Z-Image profile already makes (``drop_seed_variation``), for Qwen-Image, Ideogram 4 and non-SDXL
    checkpoints on the managed ComfyUI backend: a working subseed, subseed strength or seed resize left on by another model no longer
    refuses the job. Each change is recorded as ``profile_value_normalized`` (``changes``) and shown in Preview.
    A frozen job is never passed here, so its validator still refuses the value, and a controlled comparison arm
    (``prepare_candidate_baseline``) does not call it either: arms share one seed request.
    """

    if has_seed_variation(config) and _backend_cannot_vary_seed(config):
        reset_seed_variation(config, changes)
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
    validate_zimage_config(payload, adetailer=True, upscale=True, profile=p)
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
