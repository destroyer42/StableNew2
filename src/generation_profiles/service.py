"""Tk-free session service for generation-settings profiles (PR-IMG-PROFILE-630).

Owns the profile catalog (built-in Research profiles plus the app-owned store), the per-model selection, favorites, Save
as Custom, restore-selected and startup defaults. It works on plain dictionaries of Base Generation values, so the
controller adapter and the GUI strip stay thin and every rule is testable without Tk. It never queues, compiles or runs a
job, never scans or starts a runtime, and never writes PromptPacks.

Preferred profile for a model: the operator's favorite for it (when it still exists and still applies), else the built-in
Research profile for that exact model or verified family, else none. Learning profiles are offered in the selector but
only become preferred when the operator favorites one.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace
from typing import Any

from src.assets.compatibility import ModelFamily
from src.assets.picker_compatibility import VaeCatalog, picker_model_family, vae_catalog
from src.generation_profiles.application import (
    STATUS_NO_PROFILE,
    STATUS_PROFILE_MISSING,
    ApplicationPlan,
    plan_application,
    policy_blocks,
)
from src.generation_profiles.contract import (
    IDENTITY_FAMILY,
    IDENTITY_MODEL,
    KIND_CUSTOM,
    KIND_LEARNING,
    KIND_RESEARCH,
    SETTING_KEYS,
    GenerationProfile,
    ModelIdentity,
    ProfileError,
    ProfileRef,
)
from src.generation_profiles.extras import RecipeExtras
from src.generation_profiles.identity import (
    MATCH_EXACT,
    IdentityMatch,
    ModelIdentityResolver,
    ResolvedModel,
    match_identity,
    match_learning_identity,
)
from src.generation_profiles.research import research_profiles, turbo_research_profile
from src.generation_profiles.startup import (
    StartupDefaults,
    StartupRestorePlan,
    build_startup_defaults,
    plan_startup_restore,
)
from src.generation_profiles.store import GenerationProfileStore, ProfileStoreError
from src.generation_profiles.video_recipes import VideoRecipeShelf
from src.image_backends.model_policy import FAMILY_FLUX, FAMILY_FLUX2_KLEIN, FAMILY_UNKNOWN
from src.image_backends.model_policy_warnings import unverified_hash_warning

logger = logging.getLogger(__name__)


def _profile_match(profile: GenerationProfile, identity: ModelIdentity) -> IdentityMatch:
    if profile.kind == KIND_RESEARCH and profile.model.sha256 and not identity.sha256:
        return IdentityMatch(
            "conflict", "Exact Research requires current verified checkpoint bytes."
        )
    if (
        profile.kind == KIND_RESEARCH
        and profile.model.kind == IDENTITY_MODEL
        and profile.model.sha256
        and profile.model.sha256 == identity.sha256
        and identity.kind == IDENTITY_MODEL
        and (
            identity.family == FAMILY_UNKNOWN
            or (identity.family == FAMILY_FLUX2_KLEIN and profile.model.family == FAMILY_FLUX)
        )
    ):
        # An exact-file recipe names the bytes, so it also applies to a file the registry could not classify (a
        # diffusion-model-only file such as Juggernaut Z has no family label, and would otherwise run on batch defaults),
        # and to a file whose recorded layout narrows the record's ``flux`` to ``flux2_klein`` (Klein base 9B).
        return IdentityMatch(MATCH_EXACT)
    return (match_learning_identity if profile.kind == KIND_LEARNING else match_identity)(
        profile.model, identity
    )


@dataclass(frozen=True)
class ProfileOption:
    """One row of the selector for the current model."""

    profile: GenerationProfile
    match: IdentityMatch
    favorite: bool = False

    @property
    def ref(self) -> ProfileRef:
        return self.profile.ref

    @property
    def label(self) -> str:
        kind = {KIND_RESEARCH: "Research", KIND_LEARNING: "Learning", KIND_CUSTOM: "Custom"}[
            self.profile.kind
        ]
        star = " *" if self.favorite else ""
        return f"{kind}: {self.profile.name}{star}"


@dataclass(frozen=True)
class SelectionState:
    """What the strip shows for the current model."""

    model_name: str
    identity: ModelIdentity
    unverified_reason: str
    options: tuple[ProfileOption, ...]
    selected: ProfileRef | None
    #: Working values differ from the selected profile's recommendations.
    modified: bool = False


class GenerationProfileService:
    def __init__(
        self,
        store: GenerationProfileStore | None = None,
        resolver: ModelIdentityResolver | None = None,
        *,
        research: Callable[[], tuple[GenerationProfile, ...]] = research_profiles,
    ) -> None:
        self._store = store if store is not None else GenerationProfileStore()
        self._resolver = resolver if resolver is not None else ModelIdentityResolver()
        self._research = research
        self._selected: dict[str, ProfileRef] = {}
        self._last_family: str | None = None

    @property
    def store(self) -> GenerationProfileStore:
        return self._store

    @property
    def video_recipes(self) -> VideoRecipeShelf:
        """PHONE-CONTROL P5: the clip recipes kept beside the Custom profiles, in the same store."""

        return VideoRecipeShelf(self._store)

    # ------------------------------------------------------------------ catalog

    def resolve(self, model_name: str | None) -> ResolvedModel:
        return self._resolver.resolve(model_name)

    def vae_options(self, model_name: str, resources: Mapping[str, Any]) -> VaeCatalog | None:
        policy = self.resolve(model_name).policy
        family = picker_model_family(resources.get("models") or (), model_name, policy)
        return vae_catalog(resources.get("vaes") or (), family)

    def _catalog(self) -> list[GenerationProfile]:
        from src.generation_profiles.evidence_catalog import catalog_profiles

        return [
            *catalog_profiles(),
            *self._research(),
            *self._store.list_latest(KIND_LEARNING),
            *self._store.list_latest(KIND_CUSTOM),
        ]

    def _turbo_profile(
        self,
        identity: ModelIdentity,
        *,
        served_models: Collection[Any] | None = None,
    ) -> GenerationProfile | None:
        if identity.sha256 and self._resolver.verifies_turbo(identity, served_models=served_models):
            return turbo_research_profile(identity)
        return None

    def options_for(self, identity: ModelIdentity) -> tuple[ProfileOption, ...]:
        favorite = self._store.favorite_for(identity.key)
        options = []
        catalog = self._catalog()
        turbo = self._turbo_profile(identity)
        if turbo is not None:
            catalog.append(turbo)
        for ref in (favorite, self._selected.get(identity.key)):
            if ref is not None and ref.kind == KIND_RESEARCH:
                pinned = self.get(ref, identity)
                if pinned and not any(p.profile_id == pinned.profile_id for p in catalog):
                    catalog.append(pinned)
        for profile in catalog:
            match = _profile_match(profile, identity)
            if match.applies:
                is_fav = bool(
                    favorite
                    and favorite.kind == profile.kind
                    and favorite.profile_id == profile.profile_id
                )
                options.append(ProfileOption(profile, match, is_fav))
        order = {KIND_RESEARCH: 0, KIND_LEARNING: 1, KIND_CUSTOM: 2}
        return tuple(
            sorted(
                options,
                key=lambda o: (
                    order[o.profile.kind],
                    o.profile.model.kind == IDENTITY_FAMILY,
                    o.profile.name.lower(),
                ),
            )
        )

    def get(
        self,
        ref: ProfileRef,
        identity: ModelIdentity | None = None,
        *,
        served_models: Collection[Any] | None = None,
    ) -> GenerationProfile | None:
        if ref.kind == KIND_RESEARCH:
            if ref.profile_id.startswith("research-sdxl-turbo-"):
                turbo = (
                    self._turbo_profile(identity, served_models=served_models)
                    if identity is not None
                    else None
                )
                return (
                    turbo
                    if turbo and turbo.profile_id == ref.profile_id and ref.revision in (None, 1)
                    else None
                )
            current = next(
                (
                    p
                    for p in self._catalog()
                    if p.kind == KIND_RESEARCH and p.profile_id == ref.profile_id
                ),
                None,
            )
            if current is not None:
                return current
            from src.generation_profiles.evidence_catalog import archived_catalog_profile

            return archived_catalog_profile(ref.profile_id) if ref.revision in (None, 1) else None
        return self._store.load(ref)

    def preferred_ref(self, identity: ModelIdentity) -> tuple[ProfileRef | None, ProfileRef | None]:
        """``(preferred, missing)``: the profile to apply, and a favorite that points at a profile that is gone."""

        favorite = self._store.favorite_for(identity.key)
        missing: ProfileRef | None = None
        if favorite is not None:
            profile = self.get(favorite, identity)
            if profile is not None and _profile_match(profile, identity).applies:
                return profile.ref, None
            missing = favorite
        options = [o for o in self.options_for(identity) if o.profile.kind == KIND_RESEARCH]
        return (options[0].ref if options else None), missing

    # ------------------------------------------------------------------ selection and application

    def state_for(
        self, model_name: str, working: Mapping[str, Any] | None = None
    ) -> SelectionState:
        resolved = self.resolve(model_name)
        options = self.options_for(resolved.identity)
        selected = self._selected.get(resolved.identity.key)
        if selected is not None and not any(
            o.ref.profile_id == selected.profile_id and o.ref.kind == selected.kind for o in options
        ):
            selected = None
        modified = False
        if selected is not None and working is not None:
            profile = self.get(selected, resolved.identity)
            modified = bool(
                profile
                and any(
                    _differs(working.get(k), v)
                    for k, v in profile.settings.items()
                    if not policy_blocks(resolved.policy, k, v)
                )
            )
        return SelectionState(
            model_name, resolved.identity, resolved.unverified_reason, options, selected, modified
        )

    def on_model_changed(
        self,
        model_name: str,
        working: Mapping[str, Any],
        *,
        catalogs: Mapping[str, Collection[str]] | None = None,
        vae_options: VaeCatalog | None = None,
    ) -> tuple[ApplicationPlan, SelectionState]:
        """The operator picked a model: plan the preferred profile onto ``working`` (the caller applies the changes)."""

        resolved = self.resolve(model_name)
        previous_family = self._last_family
        self._last_family = resolved.identity.family
        plan, profile = self._plan_preferred(
            resolved, working, catalogs, vae_options, previous_family
        )
        if profile is None:
            self._selected.pop(resolved.identity.key, None)
        else:
            self._selected[resolved.identity.key] = profile.ref
        merged = {**working, **plan.changes}
        return plan, self.state_for(model_name, merged)

    def plan_for_model(
        self,
        model_name: str,
        working: Mapping[str, Any],
        *,
        catalogs: Mapping[str, Collection[str]] | None = None,
        vae_options: VaeCatalog | None = None,
        previous_family: str | None = None,
    ) -> tuple[ApplicationPlan, GenerationProfile | None]:
        """What choosing ``model_name`` would apply to ``working``, and the profile it uses, without selecting it.

        The N5 batch builder uses this to give each model its own preferred profile (the one the picker applies).
        """

        return self._plan_preferred(
            self.resolve(model_name), working, catalogs, vae_options, previous_family
        )

    def _plan_preferred(
        self,
        resolved: ResolvedModel,
        working: Mapping[str, Any],
        catalogs: Mapping[str, Collection[str]] | None,
        vae_options: VaeCatalog | None,
        previous_family: str | None,
    ) -> tuple[ApplicationPlan, GenerationProfile | None]:
        preferred, missing = self.preferred_ref(resolved.identity)
        profile = self.get(preferred, resolved.identity) if preferred else None
        if profile is None:
            plan = plan_application(
                profile=None,
                match=None,
                working=working,
                policy=resolved.policy,
                catalogs=catalogs,
                vae_options=vae_options,
                previous_family=previous_family,
                current_family=resolved.identity.family,
                missing_ref=missing,
            )
            return plan, None
        plan = plan_application(
            profile=profile,
            match=_profile_match(profile, resolved.identity),
            working=working,
            policy=resolved.policy,
            catalogs=catalogs,
            vae_options=vae_options,
            require_verified_vae=True,
            previous_family=previous_family,
            current_family=resolved.identity.family,
        )
        identity = resolved.identity
        if (
            profile.model.kind == IDENTITY_FAMILY
            and identity.family == ModelFamily.SDXL.value
            and not identity.sha256
        ):
            warning = unverified_hash_warning(identity.display_name)
            plan = replace(plan, message=f"{plan.message} {warning.text()}")
        return plan, profile

    def select(
        self,
        model_name: str,
        ref: ProfileRef,
        working: Mapping[str, Any],
        *,
        catalogs: Mapping[str, Collection[str]] | None = None,
        vae_options: VaeCatalog | None = None,
    ) -> tuple[ApplicationPlan, SelectionState]:
        """The operator chose a profile in the selector (or pressed Restore on the current one)."""

        resolved = self.resolve(model_name)
        profile = self.get(ref, resolved.identity)
        plan = plan_application(
            profile=profile,
            match=_profile_match(profile, resolved.identity) if profile else None,
            working=working,
            policy=resolved.policy,
            catalogs=catalogs,
            vae_options=vae_options,
            current_family=resolved.identity.family,
            previous_family=resolved.identity.family,
            missing_ref=ref if profile is None else None,
        )
        if (
            profile is not None
            and plan.status not in (STATUS_NO_PROFILE, STATUS_PROFILE_MISSING)
            and plan.profile == profile.ref
        ):
            if plan.status != "identity_conflict":
                self._selected[resolved.identity.key] = profile.ref
        return plan, self.state_for(model_name, {**working, **plan.changes})

    def clear_selection(self, model_name: str) -> None:
        """The operator chose "no profile": keep the working values, forget the selection for this model."""

        self._selected.pop(self.resolve(model_name).identity.key, None)

    def restore_selected(
        self,
        model_name: str,
        working: Mapping[str, Any],
        *,
        catalogs: Mapping[str, Collection[str]] | None = None,
        vae_options: VaeCatalog | None = None,
    ) -> tuple[ApplicationPlan, SelectionState]:
        resolved = self.resolve(model_name)
        ref = self._selected.get(resolved.identity.key)
        if ref is None:
            plan = plan_application(
                profile=None,
                match=None,
                working=working,
                policy=resolved.policy,
                catalogs=catalogs,
                vae_options=vae_options,
            )
            return plan, self.state_for(model_name, working)
        return self.select(model_name, ref, working, catalogs=catalogs, vae_options=vae_options)

    # ------------------------------------------------------------------ custom profiles and favorites

    def save_custom(
        self,
        name: str,
        model_name: str,
        working: Mapping[str, Any],
        *,
        update_ref: ProfileRef | None = None,
        phone_values: Mapping[str, Any] | None = None,
        provenance: Mapping[str, Any] | None = None,
        select: bool = True,
        expected_revision: int | None = None,
        extras: RecipeExtras | None = None,
    ) -> GenerationProfile:
        """Save the working Base Generation values as a Custom profile (new, or the next revision of ``update_ref``).

        Values the executable policy owns are not recorded, so a Custom profile can never claim to override them.
        PHONE-CONTROL P5: a phone recipe passes its other values and provenance, and ``select=False`` so that saving
        from the phone never changes what the desktop has selected.
        """

        resolved = self.resolve(model_name)
        if (
            resolved.identity.kind == IDENTITY_FAMILY
        ):  # pragma: no cover - resolver never returns a family
            raise ProfileError("A Custom profile belongs to one model.")
        values = {key: working[key] for key in SETTING_KEYS if working.get(key) not in (None,)}
        owned = {key for key in values if policy_blocks(resolved.policy, key, values[key])}
        values = {key: value for key, value in values.items() if key not in owned}
        profile_id = None
        if update_ref is not None:
            if update_ref.kind != KIND_CUSTOM:
                raise ProfileError(
                    "Only a Custom profile can be updated; use Save as Custom to keep a copy."
                )
            profile_id = update_ref.profile_id
            if phone_values is None and provenance is None:
                # The desktop's Update Custom edits the Base Generation settings only: what a phone recipe adds
                # (its own values, and the form it was saved for) stays with the next revision.
                phone_values, provenance = self._carried_phone_part(profile_id)
        profile = self._store.save_custom(
            name.strip() or "Custom profile",
            resolved.identity,
            values,
            profile_id=profile_id,
            unavailable=dict.fromkeys(owned, "Owned by this model's executable profile."),
            phone_values=phone_values,
            provenance=provenance,
            expected_revision=expected_revision,
            must_exist=update_ref is not None,
            extras=extras,
        )
        if select:
            self._selected[resolved.identity.key] = profile.ref
        return profile

    #: The provenance keys that say which phone form a recipe was saved for.
    _PHONE_PROVENANCE = ("surface", "for", "settings_version")

    def _carried_phone_part(
        self, profile_id: str
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        previous = self._store.load(ProfileRef(KIND_CUSTOM, profile_id))
        if previous is None:
            return None, None
        carried = {
            key: previous.provenance[key]
            for key in self._PHONE_PROVENANCE
            if key in previous.provenance
        }
        return dict(previous.phone_values), carried or None

    def delete_custom(
        self,
        profile_id: str,
        *,
        surface: str = "",
        receipt: str = "",
        expected_revision: int | None = None,
    ) -> bool:
        """Move the profile to the recipe archive (RC-0); it is restorable and never purged. ``RecipeChanged`` when
        its newest revision is not ``expected_revision``."""

        removed = self._store.delete_custom(
            profile_id, surface=surface, receipt=receipt, expected_revision=expected_revision
        )
        self._selected = {
            k: v
            for k, v in self._selected.items()
            if not (v.kind == KIND_CUSTOM and v.profile_id == profile_id)
        }
        return removed

    def set_favorite(self, model_name: str, ref: ProfileRef | None) -> None:
        identity = self.resolve(model_name).identity
        if ref is not None:
            profile = self.get(ref, identity)
            if profile is None or not _profile_match(profile, identity).applies:
                raise ProfileError("That profile does not apply to the selected model.")
            # A favorite follows the latest Custom/Learning revision; Research is pinned to its revision.
            ref = ProfileRef(
                ref.kind, ref.profile_id, ref.revision if ref.kind == KIND_RESEARCH else None
            )
        self._store.set_favorite(identity.key, ref)

    def recipe_in_use(self, model_name: str) -> GenerationProfile | None:
        """The Custom recipe whose extras every job of this model gets: its favorite, on the PC, phone and in a batch."""

        identity = self.resolve(model_name).identity
        favorite = self._store.favorite_for(identity.key)
        if favorite is None or favorite.kind != KIND_CUSTOM:
            return None
        profile = self.get(favorite, identity)
        if profile is None or not _profile_match(profile, identity).applies:
            return None
        return profile

    # ------------------------------------------------------------------ startup defaults

    def startup_defaults(self) -> StartupDefaults | None:
        document = self._store.load_startup_document()
        if document is None:
            return None
        try:
            return StartupDefaults.from_document(document)
        except ProfileError as exc:
            logger.warning("startup defaults ignored: %s", exc)
            self._store.diagnostics.append(f"startup defaults ignored: {exc}")
            return None

    def save_startup_defaults(
        self,
        model_name: str,
        working: Mapping[str, Any],
        stage_flags: Mapping[str, Any],
        stage_settings: Mapping[str, Any],
        saved_at: str = "",
    ) -> StartupDefaults:
        """Persist the current configuration as startup defaults. Raises with a plain message when nothing was written."""

        resolved = self.resolve(model_name)
        selected = self._selected.get(resolved.identity.key)
        record = build_startup_defaults(
            model_name=model_name,
            model=resolved.identity,
            profile=selected,
            generation=working,
            stage_flags=stage_flags,
            stage_settings=stage_settings,
            saved_at=saved_at or self._store.now(),
        )
        try:
            self._store.save_startup_document(record.to_document())
        except ProfileStoreError as exc:
            raise ProfileError(str(exc)) from exc
        return record

    def plan_startup(
        self,
        *,
        available_models: Collection[str] | None,
        catalogs: Mapping[str, Collection[str]] | None = None,
        resources: Mapping[str, Any] | None = None,
    ) -> tuple[StartupDefaults | None, StartupRestorePlan | None]:
        defaults = self.startup_defaults()
        if defaults is None:
            return None, None
        saved_turbo = defaults.profile is not None and defaults.profile.profile_id.startswith(
            "research-sdxl-turbo-"
        )
        if saved_turbo and resources is not None and available_models is None:
            return defaults, StartupRestorePlan(None, awaiting_model_catalog=True)
        resolved = self.resolve(defaults.model_name)
        plan = plan_startup_restore(
            defaults,
            current_identity=resolved.identity,
            available_models=available_models,
            catalogs=catalogs,
            policy=resolved.policy,
            vae_options=self.vae_options(defaults.model_name, resources)
            if resources is not None
            else None,
            defer_unknown_vae=resources is not None,
        )
        if plan.model_name is not None and defaults.profile is not None:
            profile = self.get(
                defaults.profile,
                resolved.identity,
                served_models=resources.get("models") if resources is not None else None,
            )
            if profile is None and saved_turbo:
                return defaults, StartupRestorePlan(
                    None,
                    issues=(
                        "The saved SDXL Turbo profile requires the same verified checkpoint bytes; startup defaults were not applied.",
                    ),
                )
            if profile is not None and profile.kind == KIND_LEARNING:
                match = _profile_match(profile, resolved.identity)
                if not match.applies:
                    return defaults, StartupRestorePlan(None, issues=(match.reason,))
            if profile is not None:
                self._selected[defaults.model.key] = profile.ref
                self._selected[resolved.identity.key] = profile.ref
            else:
                plan = replace(
                    plan,
                    profile=None,
                    issues=(
                        *plan.issues,
                        "The profile saved with the startup defaults is no longer available; its values were restored as saved.",
                    ),
                )
        if plan.model_name is not None:
            self._last_family = resolved.identity.family
        return defaults, plan


def _differs(left: Any, right: Any) -> bool:
    try:
        if isinstance(left, (int, float)) and isinstance(right, (int, float)):
            return abs(float(left) - float(right)) > 1e-9
    except (TypeError, ValueError):
        pass
    return str(left if left is not None else "") != str(right if right is not None else "")


__all__ = ["GenerationProfileService", "ProfileOption", "SelectionState"]
