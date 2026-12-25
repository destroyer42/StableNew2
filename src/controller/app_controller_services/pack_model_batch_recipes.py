"""What the existing authorities know about each model of a packs x models batch: its saved recipe and its own settings.

A *recipe* is the generation profile the model picker applies when that model is chosen
(``GenerationProfileService.plan_for_model``: the model's favorite, else its first Research profile). Which of the
recipe, the model's own settings, the pack's or (only under "Override pack configs") the Pipeline tab's a model gets is
decided in ``pack_model_batch_settings.decide_settings``; this module only gathers the facts.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Any

from src.assets.picker_compatibility import picker_model_family
from src.controller.app_controller_services.pack_model_batch_settings import ModelFacts
from src.generation_profiles.identity import ModelIdentityResolver
from src.image_backends.forge_flux1_profile import flux1_profile_for_variant, variant_for_model
from src.image_backends.model_policy import (
    ControlMode,
    policy_for_profile,
    resolve_model_profile_for_policy,
)

log = logging.getLogger(__name__)

#: Profile setting name -> ``Txt2ImgOverrides`` field (the pack-settings override bundle).
OVERRIDE_FIELD = {
    "sampler_name": "sampler",
    "scheduler": "scheduler",
    "steps": "steps",
    "cfg_scale": "cfg_scale",
    "width": "width",
    "height": "height",
    "vae": "vae",
}
_FIXED_KEYS = {
    "sampler": "sampler_name",
    "scheduler": "scheduler",
    "steps": "steps",
    "cfg_scale": "cfg_scale",
}
_KIND_LABELS = {"research": "Research", "learning": "Learning", "custom": "Custom"}


@dataclass(frozen=True)
class ModelRecipe:
    """The recipe one batch model uses, or why it has none."""

    model: str
    #: ``{"kind", "profile_id", "revision"}`` of the profile used; ``None`` when no recipe applies.
    ref: Mapping[str, Any] | None = None
    label: str = ""
    #: Profile setting name -> value written over the Pipeline tab's working settings for this model.
    changes: Mapping[str, Any] = field(default_factory=dict)
    note: str = ""
    #: Every value the recipe holds for the model, also those equal to the Pipeline tab's. Empty for a family-wide
    #: size default, which is not a recipe.
    values: Mapping[str, Any] = field(default_factory=dict)
    #: The model family a recipe written for this very file names ("" for a family-wide profile or none).
    family: str = ""

    @property
    def applies(self) -> bool:
        return self.ref is not None

    def provenance(self) -> dict[str, Any]:
        return {
            "ref": dict(self.ref) if self.ref is not None else None,
            "label": self.label,
            "changes": dict(self.changes),
        }


@dataclass(frozen=True)
class RecipeContext:
    """Captured on the GUI thread: the profile service and the Pipeline tab's working values and catalogs."""

    service: Any
    working: Mapping[str, Any]
    catalogs: Mapping[str, Collection[str]]
    resources: Mapping[str, Any]


def capture_recipe_context(app: Any) -> RecipeContext | None:
    controller = getattr(app, "generation_profiles", None)
    if controller is None:
        return None
    resources = getattr(controller, "_resources", None)
    return RecipeContext(
        service=controller.service,
        working=dict(controller.working_values()),
        catalogs=dict(controller.catalogs()),
        resources=dict(resources() if callable(resources) else {}),
    )


def resolve_recipe(context: RecipeContext, model: str, previous_family: str | None) -> ModelRecipe:
    """What choosing ``model`` in the picker would apply to the Pipeline tab's working settings."""

    from src.generation_profiles.application import (
        NOTE_APPLIED,
        NOTE_UNCHANGED,
        STATUS_IDENTITY_CONFLICT,
    )
    from src.generation_profiles.contract import (
        IDENTITY_FAMILY,
        IDENTITY_MODEL,
        KIND_RESEARCH,
        RECIPE_FLOW_SHIFT,
    )

    service = context.service
    working = {key: value for key, value in context.working.items() if key != "model"}
    working["model"] = model
    plan, profile = service.plan_for_model(
        model,
        working,
        catalogs=context.catalogs,
        vae_options=service.vae_options(model, context.resources),
        previous_family=previous_family,
    )
    if profile is None:
        return ModelRecipe(model, note="no saved recipe")
    if plan.status == STATUS_IDENTITY_CONFLICT:
        return ModelRecipe(model, note=plan.message)
    label = f"{_KIND_LABELS.get(profile.kind, profile.kind)}: {profile.name}"
    changes = {key: value for key, value in plan.changes.items() if key in OVERRIDE_FIELD}
    values: dict[str, Any] = {}
    family = "" if profile.model.kind == IDENTITY_FAMILY else str(profile.model.family or "")
    if not (profile.kind == KIND_RESEARCH and profile.model.kind == IDENTITY_FAMILY):
        values = {
            note.key: note.new
            for note in plan.notes
            if note.status in (NOTE_APPLIED, NOTE_UNCHANGED) and note.key in OVERRIDE_FIELD
        }
    # A shift is a property of one model's recipe; an executable profile that fixes it keeps its own.
    if profile.flow_shift is not None and profile.model.kind == IDENTITY_MODEL:
        values[RECIPE_FLOW_SHIFT] = profile.flow_shift
    return ModelRecipe(model, profile.ref.to_dict(), label, changes, values=values, family=family)


def model_facts(context: RecipeContext | None, model: str, recipe: ModelRecipe) -> ModelFacts:
    """What the existing identities say about ``model``; a model that cannot be read is of no known kind."""

    try:
        resolver = context.service if context is not None else ModelIdentityResolver()
        policy = resolver.resolve(model).policy
        layout = variant_for_model(model)
        profile = resolve_model_profile_for_policy(policy)
        if profile is None and (profile := flux1_profile_for_variant(layout)) is not None:
            policy = policy_for_profile(profile)
        entries = (context.resources.get("models") or ()) if context is not None else ()
        family = picker_model_family(entries, model, policy) or policy.family
        return ModelFacts(
            model,
            family or "unknown",
            profile_settings=_profile_settings(policy, profile),
            flux_variant=layout[0] if layout else "",
            recipe_values=recipe.values,
            recipe_label=recipe.label,
        )
    except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        log.info("[batch] %s could not be identified: %s", model, exc)
        return ModelFacts(model, "unknown", recipe_values=recipe.values, recipe_label=recipe.label)


def _profile_settings(policy: Any, profile: Any) -> dict[str, Any]:
    """The settings of the model's exact profile, with whatever its policy fixes over them."""

    values: dict[str, Any] = {}
    if profile is not None:
        values = {
            "sampler_name": profile.sampler,
            "scheduler": profile.scheduler,
            "steps": getattr(profile, "steps", None) or getattr(profile, "default_steps", None),
            "cfg_scale": profile.cfg_scale,
        }
    for name, key in _FIXED_KEYS.items():
        if (control := policy.control(name)).mode is ControlMode.FIXED:
            values[key] = control.value
    if values:
        geometry = policy.control("geometry")
        sizes = tuple(
            geometry.allowed or geometry.offered or getattr(profile, "geometries", None) or ()
        )
        values["width"], values["height"] = sizes[0] if sizes else (1024, 1024)
    return values


def resolve_recipes(context: RecipeContext | None, models: Sequence[str]) -> dict[str, ModelRecipe]:
    """Worker thread: each model's recipe. A model whose recipe cannot be read is planned without one."""

    if context is None:
        return {model: ModelRecipe(model, note="saved recipes are unavailable") for model in models}
    current = str(context.working.get("model") or "")
    previous_family = None
    if current:
        try:
            previous_family = context.service.resolve(current).identity.family
        except Exception:  # noqa: BLE001 - an unknown current model only skips the family carry-over
            previous_family = None
    recipes: dict[str, ModelRecipe] = {}
    for model in models:
        try:
            recipes[model] = resolve_recipe(context, model, previous_family)
        except Exception as exc:  # noqa: BLE001 - an unreadable recipe falls back to the Pipeline settings
            log.info("[batch] recipe for %s could not be read: %s", model, exc)
            recipes[model] = ModelRecipe(model, note=f"its recipe could not be read: {exc}")
    return recipes


def known_family(facts: ModelFacts, recipe: ModelRecipe | None) -> str:
    """The model's family; where no evidence names it, the one a recipe for this very file does."""

    if facts.family == "unknown" and recipe is not None and recipe.family:
        return recipe.family
    return facts.family


def with_recipe(draft_config: Any, recipe: ModelRecipe | None) -> Any:
    """``draft_config`` (a ``PackDraftConfig``) with the recipe written where the picker would write it."""

    if recipe is None or not recipe.applies or not recipe.changes:
        return draft_config
    base = deepcopy(dict(draft_config.base_config))
    txt2img = dict(base.get("txt2img") or {})
    txt2img.update(recipe.changes)
    base["txt2img"] = txt2img
    overrides = draft_config.stage_overrides
    if overrides is not None and getattr(overrides, "txt2img", None) is not None:
        stage = replace(
            overrides.txt2img,
            **{OVERRIDE_FIELD[key]: value for key, value in recipe.changes.items()},
        )
        overrides = replace(overrides, txt2img=stage)
    return replace(draft_config, base_config=base, stage_overrides=overrides)


__all__ = [
    "ModelRecipe",
    "RecipeContext",
    "capture_recipe_context",
    "known_family",
    "model_facts",
    "resolve_recipes",
    "with_recipe",
]
