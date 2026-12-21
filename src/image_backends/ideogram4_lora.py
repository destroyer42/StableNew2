"""The LoRA rules of Ideogram 4 (IMG-LORA-IDEOGRAM4): which file fits, and what the prompt says without its tag.

Pure over an injected resolver; the contained child's half (loading the file) is ``diffusers_ideogram4_lora_step``.
Ideogram 4.6 is a different model whose LoRAs are common, so a label must name version 4 exactly.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from src.image_backends.forge_klein_lora import (
    LORA_WEIGHT_MAX,
    LORA_WEIGHT_MIN_EXCLUSIVE,
    KleinLoraDecision,
    LoraFitRule,
    LoraResolver,
    LoraTag,
    _names_family_other_than,
    _remedy,
    _squash,
    evaluate_klein_loras,
    extract_lora_tags,
    normalize_evidence_value,
)
from src.prompting.lora_syntax import LORA_OR_LYCO, tag_source

_TAG = tag_source(LORA_OR_LYCO)
_ANY_TAG = re.compile(_TAG, re.IGNORECASE)
#: A tag that is a list item of its own goes with the comma before it, so no empty item is left behind.
_TAG_ITEM = re.compile(rf"[ \t]*,[ \t]*{_TAG}(?=[ \t]*(?:,|$))", re.IGNORECASE)
_TAG_SPACED = re.compile(rf"[ \t]*{_TAG}[ \t]*", re.IGNORECASE)
_VERSION = re.compile(r"^(?:[a-z0-9_.-]+/)?ideogram[\s._-]*v?(\d+(?:\.\d+)?)")
_names_other_family = _names_family_other_than("Ideogram")


def _not_version_4(raw: Any) -> bool:
    found = _VERSION.match(normalize_evidence_value(raw))
    return _names_other_family(raw) or (found is not None and found.group(1) not in {"4", "4.0"})


IDEOGRAM4_RULE = LoraFitRule(
    label="Ideogram 4",
    values=frozenset(
        {
            "ideogram4",
            "ideogram40",
            "ideogramai/ideogram4",
            "ideogramai/ideogram4fp8",
            "ideogramai/ideogram4nf4",
            "ideogramai/ideogram4nf4diffusers",
        }
    ),
    normalize=_squash,
    names_other=_not_version_4,
    remedy=_remedy("Ideogram 4"),
)


def strip_lora_tags(prompt: str) -> str:
    """The text the caption is made from. A prompt without a tag comes back unchanged, byte for byte."""

    text = str(prompt or "")
    if _ANY_TAG.search(text) is None:
        return text
    return _TAG_SPACED.sub(" ", _TAG_ITEM.sub("", text)).strip(" ,\t\r\n")


def lora_tag_problems(max_loras: int, prompt: str) -> list[str]:
    """What is wrong with the tags themselves (count, spelling, strength); says nothing about the files."""

    tags, malformed = extract_lora_tags(prompt)
    problems = [f"malformed LoRA tag {tag!r}" for tag in malformed]
    if len(tags) > max_loras:
        problems.append(
            f"{len(tags)} LoRAs are requested but this profile admits at most {max_loras}"
        )
    problems.extend(
        f"LoRA '{tag.name}' weight {tag.weight:g} is outside the supported range "
        f"(>{LORA_WEIGHT_MIN_EXCLUSIVE:g} to {LORA_WEIGHT_MAX:g})"
        for tag in tags
        if not LORA_WEIGHT_MIN_EXCLUSIVE < tag.weight <= LORA_WEIGHT_MAX
    )
    return problems


def ideogram4_lora_selection(
    max_loras: int,
    prompt: str,
    resolver: LoraResolver,
    declared: Sequence[tuple[str, float]] = (),
) -> tuple[list[str], tuple[KleinLoraDecision, ...], tuple[LoraTag, ...]]:
    """Problems, decisions and tags of a prompt; nothing for a version that takes no LoRA. Nothing is dropped."""

    if not max_loras or (not declared and _ANY_TAG.search(str(prompt or "")) is None):
        return [], (), ()
    problems, decisions, tags = evaluate_klein_loras(
        max_loras=max_loras,
        prompt=prompt,
        declared=declared,
        resolver=resolver,
        rule=IDEOGRAM4_RULE,
    )
    return (
        [p.replace("Forge will receive", "the model will receive") for p in problems],
        decisions,
        tags,
    )


__all__ = [
    "IDEOGRAM4_RULE",
    "ideogram4_lora_selection",
    "lora_tag_problems",
    "strip_lora_tags",
]
