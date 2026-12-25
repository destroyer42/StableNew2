"""Which settings each model of a packs x models batch gets: one rule, one function (``decide_settings``).

* Not SDXL: the model's saved recipe, else the settings StableNew already holds for it (its exact profile, or the sourced
  recipe of its family). Pipeline settings, the pack's basic settings and the override checkbox never reach it. (The pack's
  ``model_settings`` for that family do: the planner lays them over this decision.)
* Distilled SDXL (Lightning, Turbo, Hyper, DMD, LCM): its saved recipe, else the known low-step settings.
* Other SDXL: override ticked = Pipeline settings; else recipe box ticked and a recipe exists = the recipe, also over the
  pack's saved settings; else as Add to Job (``values`` is empty).
* Nothing known: the model is left out (``problem``), never queued with SDXL settings.

A distilled SDXL file has the tensor layout of ordinary SDXL. Only Turbo is ever declared in metadata, so a name that says
so is used here, in the batch planner only: it can withhold SDXL settings, never grant them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from src.assets.flux_variant import VARIANT_FLUX2_KLEIN_9B
from src.learning.compatibility_probe import RECIPES
from src.promptpacks.model_sections import FAMILY_NAMES, merge_settings

SOURCE_RECIPE = "recipe"
SOURCE_FAMILY = "family"
SOURCE_PIPELINE = "pipeline"
SOURCE_PACK = "pack"
SOURCE_LEFT_OUT = "left_out"

SAMPLING_KEYS = ("sampler_name", "scheduler", "steps", "cfg_scale")

#: Family -> sourced recipe (``compatibility_probe.RECIPES`` names the publisher page of each).
_FAMILY_RECIPES = {"sd1": "sd15", "sd2": "sd2"}
#: What a distilled SDXL file is called -> its sourced low-step recipe (``None``: StableNew holds none).
_DISTILLED = {
    "turbo": "sdxl_turbo",
    "lightning": "sdxl_lightning",
    "hyper": "sdxl_lightning",
    "dmd": "sdxl_lightning",
    "lcm": None,
}


@dataclass(frozen=True)
class ModelFacts:
    """What the existing identities say about one batch model (gathered in ``pack_model_batch_recipes``)."""

    model: str
    #: Policy or registry family; ``"unknown"`` when nothing classifies the file.
    family: str
    #: Settings of the model's exact profile or sampling lock (empty when it has neither).
    profile_settings: Mapping[str, Any] = field(default_factory=dict)
    #: Structural FLUX layout (``flux_variant``), if any.
    flux_variant: str = ""
    #: The saved recipe's values, also those equal to the Pipeline tab's. A family-wide size default is not a recipe.
    recipe_values: Mapping[str, Any] = field(default_factory=dict)
    recipe_label: str = ""


@dataclass(frozen=True)
class ModelSettings:
    """The decision for one model. ``values`` are written over the merged pack configuration."""

    model: str
    source: str
    values: Mapping[str, Any] = field(default_factory=dict)
    label: str = ""
    #: Whether the draft's override bundle (current stages) may reach this model.
    use_override: bool = False
    problem: str = ""
    #: A variation seed is a setting too: only ordinary SDXL keeps the pack's (or, under the override, the Pipeline tab's).
    drop_variation: bool = False
    family: str = ""


def distilled_kind(model: str) -> str:
    """``lightning``, ``turbo``, ``hyper``, ``dmd`` or ``lcm`` when the file name says so as a word of its own, else ''."""

    stem = re.sub(r"\.(safetensors|ckpt|sft|gguf|pt|pth)\b.*$", "", str(model), flags=re.I)
    words: list[str] = [str(w).lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", stem)]
    for index, word in enumerate(words):
        following = words[index + 1] if index + 1 < len(words) else ""
        if word in _DISTILLED and not (word == "hyper" and following.startswith("real")):
            return word
    return ""


def _held_settings(facts: ModelFacts, distilled: str) -> tuple[Mapping[str, Any], str, str]:
    """``(settings, label, why none)`` StableNew holds for the model without a saved recipe."""

    if facts.profile_settings:
        return facts.profile_settings, "its own profile", ""
    if facts.flux_variant == VARIANT_FLUX2_KLEIN_9B:
        return (
            {},
            "",
            (
                "StableNew has settings only for the FLUX.2 Klein 9B files it knows by their hash, and this file is not one "
                "of them or its hash is not known yet"
            ),
        )
    if distilled:
        key = _DISTILLED[distilled] if facts.family == "sdxl" else None
        why = f"StableNew holds no settings for a {distilled} model of this family"
    else:
        key = _FAMILY_RECIPES.get(facts.family)
        why = (
            "StableNew cannot tell what kind of model this is"
            if facts.family == "unknown"
            else f"StableNew holds no settings for the {facts.family} family"
        )
    if key is None:
        return {}, "", why
    return RECIPES[key].settings, RECIPES[key].label, ""


def decide_settings(facts: ModelFacts, *, use_recipes: bool, override: bool) -> ModelSettings:
    """The settings ``facts.model`` gets, whichever of the two boxes are ticked."""

    distilled = distilled_kind(facts.model)
    recipe = dict(facts.recipe_values)
    if facts.family == "sdxl" and not distilled:
        if override:
            return ModelSettings(facts.model, SOURCE_PIPELINE, use_override=True)
        if use_recipes and recipe:
            return ModelSettings(facts.model, SOURCE_RECIPE, recipe, facts.recipe_label)
        return ModelSettings(facts.model, SOURCE_PACK)
    held, label, why = _held_settings(facts, distilled)
    values = {"vae": "", **held, **recipe}
    if any(values.get(key) in (None, "") for key in SAMPLING_KEYS):
        return ModelSettings(
            facts.model,
            SOURCE_LEFT_OUT,
            problem=f"{why}. Save a recipe for it to use it in a batch.",
        )
    source = SOURCE_RECIPE if recipe else SOURCE_FAMILY
    return ModelSettings(
        facts.model, source, values, facts.recipe_label if recipe else label, drop_variation=True
    )


def with_model_settings(config: Mapping[str, Any], values: Mapping[str, Any]) -> dict[str, Any]:
    """``config`` with the model's decided values over whatever it already holds."""

    result = dict(config)
    result["txt2img"] = {**(result.get("txt2img") or {}), **values}
    mirrors = dict(values)
    for key, mirror in (("sampler_name", "sampler"), ("vae", "vae_name")):
        if key in values:
            mirrors[mirror] = values[key]
    for section in (result, result["txt2img"]):
        section.update({key: value for key, value in mirrors.items() if key in section})
    return result


def with_pack_settings(config: Mapping[str, Any], own: Mapping[str, Any]) -> dict[str, Any]:
    """``config`` with the pack's ``model_settings`` for the family over it, mirrors of txt2img values included."""

    return with_model_settings(merge_settings(config, own), own.get("txt2img") or {})


def override_sentence(choices: Iterable[ModelSettings]) -> str:
    """What "Override pack configs" does to this batch, or "" when it reaches none of its models (UXM-05)."""

    models = {choice.model: choice for choice in choices if not choice.problem}
    count = sum(choice.use_override for choice in models.values())
    if not count:
        return ""
    which = (
        "the 1 ordinary SDXL model, not its"
        if count == 1
        else f"all {count} ordinary SDXL models, not each model's"
    )
    text = f'The Pipeline page\'s settings will run on {which} recipe ("Override pack configs" is ticked).'
    others = dict.fromkeys(
        "Distilled SDXL"
        if choice.family == "sdxl"
        else FAMILY_NAMES.get(choice.family, choice.model)
        for choice in models.values()
        if not choice.use_override
    )
    if not others:
        return text
    *head, last = others
    names = f"{', '.join(head)} and {last}" if head else last
    return f"{text} {names} {'keep their' if head else 'keeps its'} own."
