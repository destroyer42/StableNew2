"""One bounded, read-only model/LoRA evidence context per PromptPack build (PR-PROMPT-140).

Automatic prompt adaptation needs two facts per build: the ``ModelPolicy`` of the selected checkpoint and, for exact-admission
targets, the existing PR-IMG-117 decision for each distinct LoRA name. Both come from ``AssetRegistry``'s *persisted snapshot*
only (no refresh, no scan, no hashing, no network), the registry is created lazily and at most once per build, the policy is
resolved once per distinct model name and each LoRA name is looked up once however many Matrix variants or LoRAs the build
has. When the snapshot cannot decide, the answer is "unverified" - never a guess - and the backend's fail-closed admission
(which refreshes) stays final. Tests and callers may inject both lookups.

Explicit fresh selection may call ``prepare_lora_selection`` before adaptation.
That bounded background seam prepares complete LoRA evidence once through the
existing registry; generic compilation and Learning do not call it.
"""

from __future__ import annotations

from typing import Any

from src.image_backends.exact_model_profile import resolve_model_profile
from src.image_backends.forge_flux1_profile import Flux1Profile
from src.image_backends.forge_klein_lora import LoraResolver, RegistryLoraResolver
from src.image_backends.forge_zimage_profile import ZImageProfile
from src.image_backends.frozen_negative import without_unfrozen_negative
from src.image_backends.model_policy import (
    FamilyLookup,
    ModelPolicy,
    RegistryFamilyLookup,
    policy_for_profile,
    resolve_model_policy,
)
from src.image_backends.model_policy_lora import LoraEvidenceContext
from src.pipeline.klein_face_pass import klein_face_pass_profile
from src.prompting.prompt_compatibility import target_is_unverified


class _LazyRegistry:
    """Defers constructing ``AssetRegistry`` until a lookup actually needs it, then reuses that one instance."""

    def __init__(self) -> None:
        self._registry: Any | None = None

    def _get(self) -> Any:
        if self._registry is None:
            from src.assets import AssetRegistry

            self._registry = AssetRegistry()
        return self._registry

    @property
    def webui_root(self) -> Any:
        return self._get().webui_root

    def cached_snapshot(self) -> Any:
        return self._get().cached_snapshot()


class CompileEvidence:
    def __init__(self, *, family_lookup: FamilyLookup | None = None, lora_resolver: LoraResolver | None = None) -> None:
        registry = _LazyRegistry()
        self._registry = registry
        self._injected_lora_resolver = lora_resolver is not None
        self._selection_prepared = False
        self._family_lookup: FamilyLookup = family_lookup or RegistryFamilyLookup(registry)
        self.lora_evidence = LoraEvidenceContext(lora_resolver or RegistryLoraResolver(registry, cache_only=True))
        self._policies: dict[str, ModelPolicy] = {}
        self.policy_lookups = 0
        #: Set by ``engine_words.build_for_engine`` while a prompt is compiled with ComfyUI's word rules under Automatic.
        self.words_for_comfy = False
        self.model_identities: dict[str, dict[str, Any]] = {}

    def prepare_lora_selection(self, *, cancelled: Any = None) -> None:
        """One complete registry assessment before explicit fresh selection."""
        if self._selection_prepared:
            return
        if not self._injected_lora_resolver:
            from src.prompting.pack_lora_evidence import prepare_selection_evidence

            self.lora_evidence = prepare_selection_evidence(self._registry._get(), cancelled=cancelled)
        self._selection_prepared = True

    def pin_policy(self, model_name: str | None, policy: ModelPolicy) -> None:
        """Fix the policy ``policy_for`` answers for ``model_name`` (readiness evidence that outranks the lookup)."""
        self._policies[str(model_name or "").strip()] = policy

    def policy_for(self, model_name: str | None) -> ModelPolicy:
        key = str(model_name or "").strip()
        policy = self._policies.get(key)
        if policy is None:
            self.policy_lookups += 1
            policy = resolve_model_policy(key or None, family_lookup=self._family_lookup)
            self._policies[key] = policy
        return policy

    def policy_for_job(self, model_name: str | None, source_config: Any) -> ModelPolicy:
        """``policy_for`` plus the job's hand-set FLUX.1 / Z-Image profile when the checkpoint's family cannot be read.

        The profile only fills a gap: a checkpoint whose family is known keeps the policy it always had, and a job without
        a hand-set profile is unchanged. The profile's own rule then judges the pack's LoRAs, as it does for a known family.
        """
        face_pass = klein_face_pass_profile(source_config)
        if face_pass is not None:
            return policy_for_profile(face_pass)
        policy = self.policy_for(model_name)
        if not target_is_unverified(policy):
            return without_unfrozen_negative(policy, source_config)
        options = source_config.get("backend_options") if isinstance(source_config, dict) else None
        profile = resolve_model_profile(options)
        if isinstance(profile, (Flux1Profile, ZImageProfile)):
            return policy_for_profile(profile)
        return policy


__all__ = ["CompileEvidence"]
