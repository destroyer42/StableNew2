"""MODEL-RECIPE-EXTRAS-PHONE: the ``recipe_extras`` control and section.

A picture recipe (a Custom profile) may add prompt text and LoRAs whenever its model runs. The phone edits them here as
the recipe's next revision, beside ``recipe_save``, which keeps them and never needs to know them. The same control
makes a recipe its model's favorite: only the favorite Custom recipe adds its extras. The checks and their words are
the PC editor's (``RecipeExtras``, ``RecipeFit``). No path crosses: a LoRA is named as in a prompt tag.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    Section,
    SectionSource,
)
from src.app.phone_control.sections_recipes import MAX_RECIPES, MAX_SECTION_BYTES
from src.app.review_gateway_protocol import ControlRequest, encode_json
from src.controller.recipe_extras_service import RecipeFit, recipe_model_name
from src.generation_profiles.contract import (
    KIND_CUSTOM,
    GenerationProfile,
    ProfileError,
    ProfileRef,
)
from src.generation_profiles.extras import RecipeExtras, RecipeExtrasError
from src.generation_profiles.store import ProfileStoreError, RecipeChanged, RecipeGone
from src.utils import review_gateway_flags as gateway_flags
from src.utils.picker_order import in_picker_order

CONTROL = "recipe_extras"
FEATURE = gateway_flags.RECIPE_EXTRAS
_LINE_MAX = 200
_WHY_MAX = 1000
_LORA_NAMES_MAX = 1000
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_EXTRAS_KEYS = ("positive", "negative", "loras")


def _profiles(context: ControlContext) -> Any:
    profiles = getattr(context.app, "generation_profiles", None)
    if profiles is None:
        raise ActionRefused("control_unavailable")
    return profiles


def refused(error: object) -> ActionRefused:
    return ActionRefused("setting_invalid", result={"why": str(error)[:_WHY_MAX]})


def _line(text: str) -> str:
    return text if len(text) <= _LINE_MAX else text[: _LINE_MAX - 1] + "…"


def _sendable(extras: RecipeExtras) -> bool:
    """Whether the phone's contract holds these: a hand-written file may name a LoRA by its path."""

    names = [name for name, _strength in extras.loras]
    return not (
        any(len(name) > 200 or "/" in name or "\\" in name for name in names)
        or _CONTROL.search("".join((extras.positive, extras.negative, *names)))
    )


def is_favorite(service: Any, profile: GenerationProfile) -> bool:
    used = service.recipe_in_use(recipe_model_name(profile.model))
    return used is not None and used.profile_id == profile.profile_id


def _model_entry(fit: RecipeFit, model: str) -> tuple[dict[str, Any], list[str]]:
    """What ``model`` takes, still without LoRA names, and the names that fit it."""

    support = fit.support(model)
    names, unlabelled, others = fit.fitting(model) if support.loras else ([], 0, 0)
    notes = support.lines()
    if unlabelled:
        notes.append(
            f"LoRAs hidden because their files do not clearly say which model they are for: {unlabelled}."
        )
    entry = {
        "takes_loras": support.loras,
        "takes_negative": support.negative,
        "notes": notes,
        "loras": [],
        "not_listed": others,
    }
    return entry, names


def section_body(service: Any, fit: RecipeFit, on: bool) -> Section:
    """Every picture recipe's extras, then as many fitting LoRA names as one document holds.

    Models with the same answer share one entry of ``models``: the names are the bulk of the document, and a copy for
    each of 45 models left room for the first 21 of 99."""

    recipes: dict[str, Any] = {}
    models: list[dict[str, Any]] = []
    fitting: list[list[str]] = []
    answers: dict[str, tuple[dict[str, Any], list[str]]] = {}
    places: dict[str, int] = {}
    truncated = False
    size = 200
    for profile in service.store.list_latest(KIND_CUSTOM):
        model = recipe_model_name(profile.model)
        if not _sendable(profile.extras):
            truncated = True  # edited on the PC only
            continue
        if model not in answers:
            answers[model] = _model_entry(fit, model)
        entry, names = answers[model]
        answer = json.dumps([entry, names])
        place = places.get(answer, len(models))
        found = {
            "revision": profile.revision,
            "model": place,
            "favorite": is_favorite(service, profile),
            **profile.extras.to_dict(),
        }
        cost = len(encode_json({profile.profile_id: found}))
        if place == len(models):
            cost += len(encode_json(entry))
        if len(recipes) == MAX_RECIPES or size + cost > MAX_SECTION_BYTES:
            truncated = True
            continue
        if place == len(models):
            places[answer] = place
            models.append(entry)
            fitting.append(names)
        recipes[profile.profile_id] = found
        size += cost
    for position, (entry, names) in enumerate(zip(models, fitting, strict=True)):
        room = (MAX_SECTION_BYTES - size) // (len(models) - position)  # each entry gets its share
        for name in names[:_LORA_NAMES_MAX]:
            cost = len(encode_json({"n": name}))
            if cost > room:
                break
            entry["loras"].append(name)
            room -= cost
            size += cost
        left = len(names) - len(entry["loras"])
        entry["not_listed"] += left
        truncated = truncated or left > 0
        # Cut first (above), then shown in the pickers' order.
        entry["loras"] = in_picker_order(entry["loras"])
    return Section("recipe_extras", {"on": on, "models": models, "recipes": recipes}, truncated)


class RecipeExtrasHandler(ControlHandler):
    def __init__(self, fit: RecipeFit | None = None) -> None:
        self._fit = fit or RecipeFit()

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        built: list[Any] = [None]

        def state() -> Any:
            try:
                profiles = _profiles(context)
            except ActionRefused:
                return None
            store = profiles.service.store
            # A new favorite writes no revision, so it does not count as one of the store's changes.
            return store.state.changes, store.favorites(), bool(profiles.recipe_extras_enabled)

        def build() -> tuple[Section, ...]:
            built[0] = state()
            if built[0] is None:
                return ()
            try:
                return (section_body(_profiles(context).service, self._fit, built[0][2]),)
            except RecipeExtrasError:
                return ()  # the LoRA folder cannot be read now

        def due() -> bool:
            return built[0] is not None and state() != built[0]

        return (SectionSource(build, build_every=60.0, due=due, feature=FEATURE),)

    def done_before(self, context: ControlContext, receipt_id: str) -> Mapping[str, Any] | None:
        service = _profiles(context).service
        for profile in service.store.list_latest(KIND_CUSTOM) if receipt_id else ():
            for revision in reversed(service.store.revisions(KIND_CUSTOM, profile.profile_id)):
                if revision.provenance.get("extras_receipt") == receipt_id:
                    return self._result(service, revision)
        return None

    @staticmethod
    def _result(service: Any, profile: GenerationProfile) -> dict[str, Any]:
        return {
            "recipe": {"id": profile.profile_id, "revision": profile.revision},
            "favorite": is_favorite(service, profile),
        }

    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        service = _profiles(context).service
        params = request.params
        if request.settings or request.recipe is not None:
            raise ActionRefused("setting_unknown")
        ref = ProfileRef(KIND_CUSTOM, str(request.target.get("recipe") or ""))
        profile = service.store.load(ref)
        if profile is None:
            raise ActionRefused("choice_unavailable")
        if params.get("revision") != profile.revision:
            raise ActionRefused("settings_stale")
        model = recipe_model_name(profile.model)
        extras = profile.extras
        sent = {key: params[key] for key in _EXTRAS_KEYS if key in params}
        if sent:
            try:
                extras = RecipeExtras.from_dict({**extras.to_dict(), **sent})
                problems = self._fit.problems(model, extras, fresh=True)
            except RecipeExtrasError as error:
                raise refused(error) from error
            if problems:
                raise refused(" ".join(problems))
        held = is_favorite(service, profile)
        favorite = params.get("favorite", held)
        if type(favorite) is not bool:
            raise ActionRefused("setting_invalid")
        changed = extras != profile.extras
        if not changed and favorite == held:
            raise ActionRefused("no_change")

        def apply(receipt_id: str) -> Mapping[str, Any]:
            saved = profile
            try:
                if changed:
                    saved = service.save_custom(
                        profile.name,
                        model,
                        dict(profile.settings),
                        update_ref=ref,
                        phone_values=dict(profile.phone_values),
                        provenance={**profile.provenance, "extras_receipt": receipt_id},
                        select=False,
                        expected_revision=profile.revision,
                        extras=extras,
                    )
                if favorite != held:
                    service.set_favorite(model, ref if favorite else None)
            except RecipeChanged as error:
                raise ActionRefused("settings_stale") from error
            except RecipeGone as error:
                raise ActionRefused("choice_unavailable") from error
            except ProfileStoreError as error:
                raise ActionRefused("compile_failed") from error
            except ProfileError as error:
                raise ActionRefused("setting_invalid") from error
            return self._result(service, saved)

        identity = (
            CONTROL,
            ref.profile_id,
            str(profile.revision),
            json.dumps(extras.to_dict(), sort_keys=True),
            str(favorite),
        )
        return CompiledAction(
            (),
            tuple(_lines(profile.name, extras, changed, favorite, held)),
            (),
            identity,
            reprocess=False,
            kind="followup",
            title="Recipe text and LoRAs",
            apply=apply,
        )


def _lines(name: str, extras: RecipeExtras, changed: bool, favorite: bool, held: bool) -> list[str]:
    lines = []
    if changed:
        lines.append(f"Changes what “{name}” adds.")
        if extras.positive:
            lines.append(f"Prompt: {extras.positive}")
        if extras.negative:
            lines.append(f"Negative prompt: {extras.negative}")
        if extras.loras:
            lines.append("LoRAs: " + ", ".join(f"{lora} {s:g}" for lora, s in extras.loras))
        if not extras:
            lines.append("It adds nothing any more.")
    if favorite != held:
        lines.append(
            f"“{name}” becomes its model's favorite."
            if favorite
            else f"“{name}” is no longer its model's favorite."
        )
    if favorite and extras:
        lines.append("Added whenever this model runs, on the PC and from the phone.")
    elif extras:
        lines.append("Not added now: only a model's favorite recipe adds its text and LoRAs.")
    return [_line(line) for line in lines]


HANDLER = RecipeExtrasHandler()

__all__ = [
    "RecipeExtrasError",
    "CONTROL",
    "FEATURE",
    "HANDLER",
    "RecipeExtrasHandler",
    "is_favorite",
    "refused",
    "section_body",
]
