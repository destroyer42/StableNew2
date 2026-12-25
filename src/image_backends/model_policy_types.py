"""The vocabulary of ``model_policy``: its constants and value types (import them from ``model_policy``)."""

from __future__ import annotations

from collections.abc import (
    Callable,
    Mapping,
)
from dataclasses import (
    dataclass,
    field,
)
from enum import (
    Enum,
)
from typing import (
    Any,
)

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
    #: ``value`` holds only at this step count and ``other_value`` at every other one (a fast recipe's CFG).
    at_steps: int | None = None
    other_value: Any = None

    def value_at(self, steps: Any) -> Any:
        """The fixed value a job with ``steps`` runs."""

        return self.value if self.at_steps in (None, steps) else self.other_value

    @property
    def value_text(self) -> str:
        """The fixed value in words, with the step count it depends on."""

        if self.at_steps is None:
            return str(self.value)
        return f"{self.value:g} at {self.at_steps} steps, {self.other_value:g} at other step counts"


@dataclass(frozen=True, slots=True)
class FeaturePolicy:
    support: Support = Support.SUPPORTED
    #: Upper bound where one exists (for example one LoRA); ``None`` means no bound.
    limit: int | None = None
    #: Reference to an existing, separately owned compatibility policy (LoRA); never a copy of its rules.
    compatibility_policy: str = ""
    #: Empty means every model-supported stage; otherwise support is stage-local.
    stages: tuple[str, ...] = ()
    #: Why this job cannot use the feature, when its own settings decide it (few steps). Display only.
    reason: str = ""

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
    #: What was measured for this exact file although it has no profile (the Klein 9B files); it then has no refusal.
    tested_note: str = ""
    global_negative_applies: bool = True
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


#: ``family lookup``: model name -> registry ``CompatibilityProfile`` (or ``None`` when nothing is known).
FamilyLookup = Callable[[str], Any]
