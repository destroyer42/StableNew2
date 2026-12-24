"""The compiler step that adds a model recipe's prompt text and LoRAs to a PromptPack prompt (MODEL-RECIPE-EXTRAS).

It runs on the structured intent, before target adaptation, so every later rule (LoRA fit, a model without a negative
prompt, app-wide text) treats an added part like the pack's own. The result is frozen in the job: replaying a job never
passes through here again. The extras are never written to the pack or to a config snapshot.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from src.generation_profiles.extras import RecipeExtras
from src.pipeline.resolution_layer import PackPromptIntent
from src.prompting.prompt_adaptation import KIND_RECIPE, LoraContribution
from src.utils.negative_helpers_v2 import new_global_terms

METADATA_KEY = "model_recipe_extras"
#: A tag typed into the pack's text: its name, its strength (may be missing) and anything after it.
_LORA_TAG = re.compile(r"<lora:([^:>]+)(?::([^:>]*))?((?::[^>]*)?)>", re.IGNORECASE)


@dataclass(frozen=True)
class AppliedRecipe:
    """The saved recipe whose extras a model's jobs get."""

    name: str
    ref: Mapping[str, Any]
    extras: RecipeExtras


#: Model name -> its recipe's extras (``None``: nothing to add). Raises ``RecipeExtrasError`` to refuse the job.
RecipeExtrasLookup = Callable[[str], AppliedRecipe | None]


def _names_in(*texts: str) -> set[str]:
    return {tag[1].strip().lower() for text in texts for tag in _LORA_TAG.finditer(text)}


def _with_recipe_strengths(
    intent: PackPromptIntent, extras: RecipeExtras
) -> tuple[PackPromptIntent, list[dict[str, Any]]]:
    """The recipe's strength on every LoRA the pack already has, in the pack's place, and what that changed."""

    wanted = dict((name.lower(), weight) for name, weight in extras.loras)
    replaced: dict[str, dict[str, Any]] = {}

    def note(name: str, before: Any, weight: float) -> None:
        try:
            old = float(before) if before not in (None, "") else 1.0
        except ValueError:
            old = None
        if old != weight:
            row = {"name": name, "strength": weight, "pack_strength": old}
            replaced.setdefault(name.lower(), row)

    def retag(tag: re.Match[str]) -> str:
        name = tag[1].strip()
        if name.lower() not in wanted:
            return tag[0]
        weight = wanted[name.lower()]
        note(name, tag[2], weight)
        return f"<lora:{name}:{weight}{tag[3]}>"

    loras = []
    for lora in intent.loras:
        weight = wanted.get(lora.name.lower())
        if weight is not None:
            note(lora.name, lora.weight, weight)
            lora = replace(lora, weight=weight)
        loras.append(lora)
    changed = replace(
        intent,
        quality=_LORA_TAG.sub(retag, intent.quality),
        subject=_LORA_TAG.sub(retag, intent.subject),
        loras=tuple(loras),
    )
    return changed, list(replaced.values())


def add_recipe_extras(
    intent: PackPromptIntent, recipe: AppliedRecipe, *, global_positive: str = ""
) -> tuple[PackPromptIntent, dict[str, Any]]:
    """The intent with the extras added, and what was added (frozen in the job for Preview and Plan).

    A LoRA the pack already has stays where the pack put it and runs at the recipe's strength.
    """

    extras = recipe.extras
    intent, replaced = _with_recipe_strengths(intent, extras)
    pack_text = ", ".join(part for part in (intent.quality, intent.subject) if part)
    positive = new_global_terms(
        extras.positive, ", ".join(filter(None, (pack_text, global_positive)))
    )
    global_negative = intent.global_negative if intent.apply_global_negative else ""
    negative = new_global_terms(
        extras.negative,
        ", ".join(
            filter(
                None,
                (
                    global_negative,
                    intent.pack_negative,
                    *intent.negative_phrases,
                    intent.safety_negative,
                ),
            )
        ),
    )
    used = {lora.name.lower() for lora in intent.loras} | _names_in(pack_text)
    added = [(name, weight) for name, weight in extras.loras if name.lower() not in used]
    changed = replace(
        intent,
        subject=", ".join(part for part in (intent.subject, positive) if part),
        negative_phrases=(*intent.negative_phrases, *((negative,) if negative else ())),
        loras=(
            *intent.loras,
            *(LoraContribution(name, weight, KIND_RECIPE) for name, weight in added),
        ),
    )
    return changed, {
        "recipe": recipe.name,
        "ref": dict(recipe.ref),
        "positive": positive,
        "negative": negative,
        "loras": [{"name": name, "strength": weight} for name, weight in added],
        "loras_replaced": replaced,
    }


def without_dropped(note: Mapping[str, Any], intent: PackPromptIntent) -> dict[str, Any]:
    """The note corrected for what target adaptation left out (a LoRA or the whole negative channel)."""

    alive = {lora.name.lower() for lora in intent.loras} | _names_in(intent.quality, intent.subject)
    loras = [item for item in note["loras"] if item["name"].lower() in alive]
    dropped = [item["name"] for item in note["loras"] if item["name"].lower() not in alive]
    replaced = [i for i in note.get("loras_replaced") or () if i["name"].lower() in alive]
    result = {**note, "loras": loras, "loras_replaced": replaced}
    if dropped:
        result["loras_left_out"] = dropped
    if note["negative"] and not intent.negative_channel:
        result["negative"] = ""
        result["negative_left_out"] = True
    return result


def add_to_entry(
    lookup: RecipeExtrasLookup | None,
    pack_id: str,
    model: str | None,
    intent: PackPromptIntent,
    metadata: dict[str, Any],
    global_positive: Callable[[], tuple[str, bool]],
) -> PackPromptIntent:
    """The compiler's call: the intent with this model's extras; ``metadata`` gets the note.

    A Learning trial compares settings, so it never gets any.
    """

    recipe = lookup(model) if lookup and model and not pack_id.startswith("learning_") else None
    if recipe is None:
        return intent
    text, enabled = global_positive()
    intent, metadata[METADATA_KEY] = add_recipe_extras(
        intent, recipe, global_positive=text if enabled else ""
    )
    return intent


def after_adaptation(metadata: dict[str, Any], intent: PackPromptIntent) -> dict[str, Any]:
    """The job metadata with the recipe note corrected for the adapted intent (unchanged without a note)."""

    if METADATA_KEY not in metadata:
        return metadata
    return {**metadata, METADATA_KEY: without_dropped(metadata[METADATA_KEY], intent)}


def describe_extras(note: Any) -> list[str]:
    """Plain lines for Preview and the batch Plan, from a job's frozen note."""

    if not isinstance(note, Mapping):
        return []
    parts: list[str] = []
    if note.get("positive"):
        parts.append(f"prompt text “{note['positive']}”")
    if note.get("negative"):
        parts.append(f"negative text “{note['negative']}”")
    parts.extend(f"LoRA {i['name']} at {i['strength']:g}" for i in note.get("loras") or ())
    name = note.get("recipe") or "recipe"
    lines = [f"Recipe '{name}' added: " + ("; ".join(parts) if parts else "nothing new") + "."]
    for item in note.get("loras_replaced") or ():
        before = item.get("pack_strength")
        was = f" instead of the PromptPack's {before:g}" if before is not None else ""
        lines.append(f"LoRA {item['name']} runs at the recipe's {item['strength']:g}{was}.")
    lines.extend(  # jobs made before the recipe's strength won
        f"LoRA {lora}: the PromptPack already uses it, so the pack's strength is kept."
        for lora in note.get("pack_loras_kept") or ()
    )
    lines.extend(
        f"LoRA {lora} was left out: this model does not take it."
        for lora in note.get("loras_left_out") or ()
    )
    if note.get("negative_left_out"):
        lines.append(
            "The recipe's negative text was left out: this model takes no negative prompt."
        )
    return lines


def record_extras_lines(record: Any) -> list[str]:
    """``describe_extras`` for a compiled job."""

    return describe_extras((getattr(record, "extra_metadata", None) or {}).get(METADATA_KEY))


__all__ = [
    "METADATA_KEY",
    "AppliedRecipe",
    "RecipeExtrasLookup",
    "add_recipe_extras",
    "add_to_entry",
    "after_adaptation",
    "describe_extras",
    "record_extras_lines",
    "without_dropped",
]
