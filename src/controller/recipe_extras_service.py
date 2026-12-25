"""Which saved recipe adds text and LoRAs to a model's jobs, and whether its LoRAs fit (MODEL-RECIPE-EXTRAS).

One lookup serves Add to Job, a Packs x Models batch and a phone pack run. The fit answer is the LoRA browser's own
(``project_adapter``: the exact models' rules, and family evidence for the rest); this module only words the refusal.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from src.controller.global_prompt_policy_service import overlay_current_policy
from src.generation_profiles.contract import IDENTITY_EXACT, ModelIdentity
from src.generation_profiles.extras import RecipeExtras, RecipeExtrasError
from src.generation_profiles.lora_lookup import DESK
from src.image_backends.operation_compatibility import OperationNotSupportedError
from src.pipeline.recipe_extras import AppliedRecipe, RecipeExtrasLookup

#: One scan serves a whole batch or a burst of Previews; a file that goes missing is noticed on the next one.
_SCAN_SECONDS = 30.0


def _scan() -> tuple[Mapping[str, Any], Any]:
    from src.config.app_config import STABLENEW_WEBUI_ROOT
    from src.utils.lora_scanner import get_lora_scanner

    scanner = get_lora_scanner(STABLENEW_WEBUI_ROOT or None)
    return scanner.scan_loras(read_only=True), scanner.registry.snapshot


def _policy(model: str) -> Any:
    from src.pipeline.compile_evidence import CompileEvidence

    return CompileEvidence().policy_for(model)


def recipe_model_name(model: ModelIdentity) -> str:
    """The name a recipe's model is looked up by. An exact profile's ``display_name`` is its title ("FLUX.2 Klein 4B
    FP8"), which no lookup knows: asked by it, the model was unknown, every LoRA fitted and no save was taken."""

    return (
        model.model_key if model.kind == IDENTITY_EXACT and model.model_key else model.display_name
    )


@dataclass(frozen=True)
class ModelSupport:
    """What the model takes, for the editor. An unknown model is not refused anything here."""

    loras: bool = True
    negative: bool = True
    #: What a negative prompt costs on this model (the policy's own line).
    negative_note: str = ""

    def lines(self) -> list[str]:
        lines = []
        if not self.negative:
            lines.append("This model takes no negative prompt.")
        elif self.negative_note:
            lines.append(self.negative_note)
        if not self.loras:
            lines.append("This model takes no LoRAs.")
        return lines


class RecipeFit:
    """Checks a recipe's extras against its model."""

    def __init__(
        self,
        *,
        scan: Callable[[], tuple[Mapping[str, Any], Any]] = _scan,
        policy: Callable[[str], Any] = _policy,
    ) -> None:
        self._scan, self._policy = scan, policy
        self._lock = threading.Lock()
        self._found: tuple[Mapping[str, Any], Any] | None = None
        self._found_at = 0.0
        self._labels = DESK.changes

    def support(self, model: str) -> ModelSupport:
        from src.image_backends.model_policy import Support

        policy = self._policy(model)
        unsupported = {
            name
            for name in ("lora", "negative_prompt")
            if policy.feature(name).support is Support.UNSUPPORTED
        }
        return ModelSupport(
            "lora" not in unsupported,
            "negative_prompt" not in unsupported,
            str(getattr(policy, "negative_prompt_note", "") or ""),
        )

    def _files(self, *, fresh: bool) -> tuple[Mapping[str, Any], Any]:
        with self._lock:
            labels = DESK.changes  # a LoRA got its label: it is listed for its model at once
            old = labels != self._labels or time.monotonic() - self._found_at > _SCAN_SECONDS
            if fresh or self._found is None or old:
                try:
                    self._found = self._scan()
                except (OSError, ValueError, KeyError, RuntimeError) as exc:
                    raise RecipeExtrasError("The LoRA files could not be read.") from exc
                self._found_at = time.monotonic()
                self._labels = labels
            return self._found

    def problems(self, model: str, extras: RecipeExtras, *, fresh: bool = False) -> list[str]:
        """Why these extras cannot go with this model, in plain words ([] when they can)."""

        support = self.support(model)
        problems = []
        if extras.negative and not support.negative:
            problems.append("This model takes no negative prompt; clear the negative text.")
        if not extras.loras:
            return problems
        if not support.loras:
            return [*problems, "This model takes no LoRAs; remove them from the recipe."]
        from src.gui_v2.lora_browser import UNFIT_OTHER_MODEL, project_adapter, target_profile

        resources, snapshot = self._files(fresh=fresh)
        by_name = {name.lower(): resource for name, resource in resources.items()}
        policy, target = self._policy(model), target_profile(snapshot, model)
        for name, _strength in extras.loras:
            resource = by_name.get(name.lower())
            if resource is None:
                problems.append(f"LoRA '{name}' was not found in the LoRA folder.")
                continue
            fit = project_adapter(resource, policy, target)
            if fit.unfit:
                why = fit.reason or (
                    "it is made for another model"
                    if fit.unfit == UNFIT_OTHER_MODEL
                    else "its file does not say which model it is for"
                )
                problems.append(f"LoRA '{name}' does not fit this model: {why}.".replace("..", "."))
        return problems

    def fitting(self, model: str) -> tuple[list[str], int, int]:
        """The LoRAs a recipe of this model may use, how many are left out because their files do not clearly say
        which model they are for, and how many others there are. The answer per file is ``problems``' own."""

        from src.gui_v2.lora_browser import UNFIT_UNKNOWN, project_adapter, target_profile

        resources, snapshot = self._files(fresh=False)
        policy, target = self._policy(model), target_profile(snapshot, model)
        names, unlabelled = [], 0
        for name, resource in resources.items():
            unfit = project_adapter(resource, policy, target).unfit
            if unfit == UNFIT_UNKNOWN:
                unlabelled += 1
            elif not unfit and not any(char in name for char in "/\\<>:"):
                names.append(name)
        others = len(resources) - len(names) - unlabelled
        return sorted(names, key=str.lower), unlabelled, others


def build_lookup(service: Any, fit: RecipeFit) -> RecipeExtrasLookup:
    """The compiler's lookup: the extras of the model's favorite Custom recipe, checked again before queueing."""

    seen: dict[str, AppliedRecipe | None] = {}

    def lookup(model: str) -> AppliedRecipe | None:
        if model not in seen:
            profile = service.recipe_in_use(model)
            if profile is None or not profile.extras:
                seen[model] = None
            else:
                problems = fit.problems(model, profile.extras)
                if problems:
                    raise RecipeExtrasError(
                        f"Recipe '{profile.name}' cannot run with {model}. {' '.join(problems)} "
                        "Change the recipe, or turn off its text and LoRAs for this run."
                    )
                seen[model] = AppliedRecipe(profile.name, profile.ref.to_dict(), profile.extras)
        return seen[model]

    return lookup


def recipe_compile_options(pipeline: Any, enabled: bool | None = None) -> dict[str, Any]:
    """Keyword arguments for ``build_jobs``. ``enabled`` ``None`` follows the Profile strip's switch."""

    profiles = getattr(getattr(pipeline, "_app_controller", None), "generation_profiles", None)
    getter = getattr(profiles, "recipe_extras_lookup", None)
    lookup = getter(enabled) if callable(getter) else None
    return {"recipe_extras": lookup} if callable(lookup) else {}


def build_with_recipes(
    pipeline: Any, builder: Any, entries: list[Any], overrides: dict[str, Any]
) -> list[Any]:
    """Compile Add to Job or a phone pack run. ``overrides``: this run's app-wide text, ``recipe_extras`` on/off, and
    a phone run's ``extras_fit`` (the LoRAs and embeddings its model cannot use are left out). ``setting_sources``
    collects where each setting came from (UXM-05); only a preview passes it."""

    if builder is None:
        return []
    from src.controller.app_controller_services.add_to_job_extras import ExtrasFitByModel

    by_model = None if "extras_fit" in overrides else ExtrasFitByModel()  # a phone run brings one
    fit = overrides.pop("extras_fit", by_model)
    extras = recipe_compile_options(pipeline, overrides.pop("recipe_extras", None))
    if fit is not None:
        extras["extras_fit"] = fit
    if (collector := overrides.pop("setting_sources", None)) is not None:
        extras["setting_sources"] = collector
    records = list(
        builder.build_jobs(overlay_current_policy(pipeline, entries, overrides), **extras)
    )
    return by_model.noted(records) if by_model is not None else records


def preview_failed(request: Any, error: Exception) -> list[Any]:
    """A preview that could not be built has no jobs. A request that names ``recipe_extras`` (a phone pack run) is
    told why a recipe's extras or the chosen picture engine refused; the desktop reads it from the build's timing
    record."""

    if isinstance(
        error, (RecipeExtrasError, OperationNotSupportedError)
    ) and "recipe_extras" in dict(request.global_policy):
        raise error
    return []


__all__ = [
    "ModelSupport",
    "RecipeFit",
    "build_lookup",
    "build_with_recipes",
    "preview_failed",
    "recipe_compile_options",
    "recipe_model_name",
]
