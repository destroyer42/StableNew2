"""The LoRA rules of a Z-Image profile: reading the prompt's tags, the limits, and why a LoRA is refused.

Pure over an injected resolver: no scanning, hashing or network.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from src.image_backends.forge_klein_lora import (
    ZIMAGE_TURBO_RULE,
    KleinLoraDecision,
    KleinLoraStatus,
    LoraResolver,
    LoraTag,
    RegistryLoraResolver,
    forge_spelling,
    lora_fit_problems,
    resolver_for_rule,
    unavailable_decision,
)
from src.prompting.lora_syntax import compile_tag

if TYPE_CHECKING:
    from src.image_backends.forge_zimage_profile import ZImageProfile

_LORA_TAG = compile_tag(body="name_decimal", spaced=False, ignore_case=False)
#: The same tag with other capitals or with spaces in it: Forge leaves such a LoRA out without a word.
_ODD_LORA_TAG = compile_tag(body="spaced_signed")


def split_zimage_loras(prompt: str) -> tuple[tuple[LoraTag, ...], str]:
    """The ``<lora:name:strength>`` tags of a prompt, and the text without them."""

    text = str(prompt or "")
    tags = tuple(LoraTag(match[1], float(match[2])) for match in _LORA_TAG.finditer(text))
    return tags, _LORA_TAG.sub(" ", text)


def odd_zimage_lora_tags(text: str) -> tuple[list[str], str]:
    """Why tags with other capitals or spaces are refused, by LoRA name, and the text without those tags.

    ``text`` is what :func:`split_zimage_loras` left. A tag without a strength stays in it, for the general rule.
    """

    problems: list[str] = []

    def refuse(match: re.Match[str]) -> str:
        name, weight = match[1], match[2]
        if weight is None:
            return match[0]
        problems.append(
            f"LoRA '{name}' must be written exactly as <lora:{name}:{weight}>, in small letters and without extra spaces"
        )
        return " "

    rest = _ODD_LORA_TAG.sub(refuse, text)
    return problems, rest


def saved_lora_spelling(name: str) -> str | None:
    """The file name of a LoRA in the saved LoRA list when ``name`` differs from it only in capitals, spaces or folder."""

    record, _reason = RegistryLoraResolver(cache_only=True, rule=ZIMAGE_TURBO_RULE).record_for(name)
    return None if record is None else forge_spelling(record, name)


def spell_zimage_lora_name(
    profile: ZImageProfile, name: str, lookup: Callable[[str], str | None] | None = None
) -> str:
    """``name`` as the LoRA's file is called, whatever its capitals and outer spaces: the match SDXL uses.

    Forge itself finds a LoRA only by its exact file name. A name that matches nothing is returned without the spaces.
    """

    plain = str(name).strip()
    pinned = {asset.logical_name.casefold(): asset.logical_name for asset in profile.loras}
    if plain.casefold() in pinned:
        return pinned[plain.casefold()]
    if not profile.admits_named_loras:
        return plain
    return (lookup or saved_lora_spelling)(plain) or plain


def spell_zimage_loras(
    profile: ZImageProfile, text: str, lookup: Callable[[str], str | None] | None = None
) -> str:
    """A prompt with its LoRA tags written the one way Forge reads them; everything else, and a tag without a strength,
    stays as it is. Only for work being compiled: a frozen prompt is judged as written."""

    if not profile.max_loras or "<" not in text:
        return text

    def written(match: re.Match[str]) -> str:
        name, weight = match[1], match[2]
        if weight is None:
            return match[0]
        return f"<lora:{spell_zimage_lora_name(profile, name, lookup)}:{weight}>"

    return _ODD_LORA_TAG.sub(written, text)


def zimage_lora_problems(profile: ZImageProfile, tags: Any) -> list[str]:
    """Why ``profile`` refuses these LoRA tags (empty when it admits them). Nothing is dropped or clamped."""

    problems: list[str] = []
    if len(tags) > profile.max_loras:
        problems.append(
            f"{len(tags)} LoRAs are requested but this profile admits at most {profile.max_loras}"
        )
    names = [tag.name for tag in tags]
    for name in sorted(
        {name for name in names if names.count(name) > 1}
    ):  # a repeat would stack past the bound
        problems.append(f"LoRA '{name}' is requested more than once")
    pinned = [asset.logical_name for asset in profile.loras]
    low, high = profile.lora_strength_range
    for tag in tags:
        if tag.name != tag.name.strip():
            problems.append(
                f"LoRA '{tag.name.strip()}' must be written without spaces around its name"
            )
        spelled = next((name for name in pinned if name.lower() == tag.name.lower()), tag.name)
        if profile.admits_named_loras and spelled != tag.name:
            problems.append(f"LoRA '{tag.name}' must be written exactly as '{spelled}'")
        if tag.name not in pinned and not profile.admits_named_loras:
            problems.append(
                f"LoRA '{tag.name}' is not pinned for this profile (pinned: {', '.join(pinned) or 'none'})"
            )
        if not low <= tag.weight <= high:
            problems.append(
                f"LoRA '{tag.name}' strength {tag.weight:g} is outside {low:g} to {high:g}"
            )
    total = round(sum(tag.weight for tag in tags), 6)  # 0.8 + 0.6 is 1.4, not 1.4000000000000001
    if len(tags) > 1 and total > profile.lora_combined_strength_max:
        problems.append(
            f"LoRA strengths add up to {total:g}, over the combined limit of {profile.lora_combined_strength_max:g}"
        )
    return problems


def judge_zimage_loras(profile: ZImageProfile, prompt: str) -> tuple[list[str], str]:
    """Why ``profile`` refuses the LoRA tags of a prompt, however they are written, and the text without them."""

    tags, text = split_zimage_loras(prompt)
    odd, text = odd_zimage_lora_tags(text)
    return zimage_lora_problems(profile, tags) + odd, text


def zimage_lora_decisions(
    profile: ZImageProfile, tags: Any, resolver: LoraResolver | None
) -> tuple[KleinLoraDecision, ...]:
    """Pinned files by the profile's own pin (their served bytes are verified at dispatch), the rest by metadata."""

    pins = {asset.logical_name: asset for asset in profile.loras}
    source = f"{profile.profile_id}:v{profile.version}"
    resolve = resolver_for_rule(resolver, ZIMAGE_TURBO_RULE)
    decisions = []
    for tag in tags:
        pin = pins.get(tag.name)
        if pin is not None:
            decisions.append(
                KleinLoraDecision(
                    tag.name,
                    KleinLoraStatus.COMPATIBLE,
                    "pinned by the Z-Image profile",
                    source,
                    pin.filename,
                    pin.sha256,
                )
            )
        elif profile.admits_named_loras and resolve is not None:
            decisions.append(resolve(tag.name))
        else:
            decisions.append(
                unavailable_decision(tag.name, "no LoRA compatibility resolver is available")
            )
    return tuple(decisions)


def zimage_lora_selection(
    profile: ZImageProfile, prompt: str, resolver: Callable[[], LoraResolver]
) -> tuple[list[str], tuple[KleinLoraDecision, ...], tuple[LoraTag, ...]]:
    """The Z-Image LoRAs of a prompt and why any is refused, in the evidence shape every profile LoRA uses.

    ``resolver`` is only called for a name outside the profile's pins, so a pinned-only job never reads the registry.
    """

    if not profile.max_loras:
        return [], (), ()
    tags = split_zimage_loras(prompt)[0]
    pins = {asset.logical_name for asset in profile.loras}
    needs_evidence = profile.admits_named_loras and any(tag.name not in pins for tag in tags)
    decisions = zimage_lora_decisions(profile, tags, resolver() if needs_evidence else None)
    return lora_fit_problems(decisions, ZIMAGE_TURBO_RULE), decisions, tags
