"""An ``image_recipe`` whose Custom profile was saved for an exact executable profile.

The recipe pins one profile version.  The job runs that version, with a model file the profile's own engine offers, or
the batch is refused: nothing is downloaded and no other model, engine or value is taken instead.  The product's builders
replace some settings a profile fixes, so those are judged here, before anything is built.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from typing import Any

from src.app.batch_inbox.reasons import BatchRejected, RejectReason
from src.app.batch_inbox.schema import ImageRecipeIntent
from src.generation_profiles.identity import ModelIdentityResolver
from src.image_backends.exact_model_profile import resolve_model_profile, validate_profile_njr
from src.image_backends.model_backend_routing import offered_backend_models
from src.image_backends.model_policy_types import (
    CONTROL_CFG,
    CONTROL_GEOMETRY,
    CONTROL_SAMPLER,
    CONTROL_SCHEDULER,
    CONTROL_STEPS,
    CONTROL_VAE,
    ControlMode,
    ModelPolicy,
    Support,
)
from src.image_backends.size_range import size_allowed, size_refusal
from src.utils.checkpoint_identity import checkpoint_key

#: Engines whose models are not in the WebUI checkpoint list; their installed files are asked instead.
_OWN_LIST_ENGINES = ("comfyui", "diffusers")
_CONTROLS = {
    "sampler_name": CONTROL_SAMPLER,
    "scheduler": CONTROL_SCHEDULER,
    "steps": CONTROL_STEPS,
    "cfg_scale": CONTROL_CFG,
    "vae": CONTROL_VAE,
}
_NO_VAE = ("", "none", "automatic")


@dataclass(frozen=True)
class ExactRecipe:
    model: str
    reference: Mapping[str, Any]
    #: The recipe's settings and the intent's size over the profile's own sampling values and first size.
    settings: dict[str, Any]
    name: str

    def confirm(self, record: Any) -> None:
        """The built job runs the pinned profile and passes the profile's own admission check."""

        image = (record.backend_options or {}).get("image") or {}
        if dict(image.get("model_profile") or {}) != dict(self.reference):
            raise ValueError(f"{self.name}: the job would not run the profile the recipe pins")
        validate_profile_njr(record)


def resolve_exact_recipe(
    recipe: Any,
    intent: ImageRecipeIntent,
    index: int,
    settings: Mapping[str, Any],
    offered_models: Callable[[], Collection[str] | None],
) -> ExactRecipe:
    """``settings`` are the recipe's own values with the intent's size on top."""

    reference = dict(recipe.model.exact_profile or {})
    if not reference.get("id") or reference.get("version") is None:
        raise ValueError("the recipe names no profile version; save it again")
    profile = resolve_model_profile({"image": {"model_profile": reference}})
    if profile is None:
        raise ValueError(f"profile {reference['id']} is not one this app can run")
    if profile.backend_id in _OWN_LIST_ENGINES:
        offered: Collection[str] | None = [name for _, name in offered_backend_models()]
    else:
        offered = offered_models()
    if offered is None:
        raise ValueError("the backend's model list is not known yet")
    key = str(recipe.model.model_key or "")
    same_file = sorted(
        (name for name in offered if key and checkpoint_key(name) == key),
        key=lambda name: ("." not in name, len(name), name),
    )
    if not same_file:
        raise BatchRejected(
            RejectReason.MODEL_MISSING,
            f"{key or profile.display_name} is not installed; nothing is downloaded",
            intent_index=index,
        )
    resolve = ModelIdentityResolver().resolve
    for name in same_file:
        resolved = resolve(name)
        if dict(resolved.identity.exact_profile or {}) == reference:
            break
    else:
        raise ValueError(
            f"{profile.display_name}: the recipe pins version {reference['version']}, which this model file no longer"
            " runs; save the recipe again"
        )
    values = {**_profile_values(profile), **settings}
    _refuse_disallowed(resolved.policy, recipe, intent, values)
    return ExactRecipe(name, reference, values, profile.display_name)


def _profile_values(profile: Any) -> dict[str, Any]:
    values = {
        "sampler_name": getattr(profile, "sampler", None),
        "scheduler": getattr(profile, "scheduler", None),
        "steps": getattr(profile, "steps", None) or getattr(profile, "default_steps", None),
        "cfg_scale": getattr(profile, "cfg_scale", None),
    }
    geometries = getattr(profile, "geometries", ())
    if geometries:
        values["width"], values["height"] = geometries[0]
    return {key: value for key, value in values.items() if value is not None}


def _same(key: str, asked: Any, fixed: Any) -> bool:
    if key == "vae":
        asked, fixed = (
            "" if str(v or "").strip().lower() in _NO_VAE else v for v in (asked, fixed)
        )
    if isinstance(asked, str) or isinstance(fixed, str):
        return str(asked).strip().lower() == str(fixed).strip().lower()
    return bool(asked == fixed)


def _refuse_disallowed(
    policy: ModelPolicy, recipe: Any, intent: ImageRecipeIntent, values: Mapping[str, Any]
) -> None:
    name = policy.display_name
    for key, control_name in _CONTROLS.items():
        control = policy.control(control_name)
        if key not in values or control.mode is ControlMode.CONFIGURABLE:
            continue
        fixed = control.value_at(values.get("steps"))
        if not (values[key] in control.allowed or _same(key, values[key], fixed)):
            raise ValueError(f"{name} does not allow {key} {values[key]!r}; it runs {fixed!r}")
    edit = intent.mask is not None or intent.outpaint is not None
    if edit and (intent.width is not None or intent.height is not None):
        raise ValueError(f"{name}: an edit takes its size from the source picture")
    geometry = policy.control(CONTROL_GEOMETRY)
    listed = geometry.offered if geometry.size_rule is not None else geometry.allowed
    size = (values.get("width"), values.get("height"))
    if not edit and (listed or geometry.size_rule is not None):
        if not size_allowed(listed, geometry.size_rule, *size):
            raise ValueError(f"{name}: {size_refusal(listed, geometry.size_rule, *size)}")
    for wanted, feature, words in (
        (intent.negative_prompt, "negative_prompt", "a negative prompt"),
        (intent.controlnet, "controlnet", "ControlNet"),
    ):
        if wanted and policy.feature(feature).support is Support.UNSUPPORTED:
            raise ValueError(f"{name} does not allow {words}")
    if recipe.flow_shift is not None:
        raise ValueError(f"{name}: a batch cannot carry the recipe's flow shift")
    if recipe.extras:
        raise ValueError(f"{name}: a batch cannot carry the recipe's added prompt text or LoRAs")


__all__ = ["ExactRecipe", "resolve_exact_recipe"]
