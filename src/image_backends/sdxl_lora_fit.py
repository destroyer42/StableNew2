"""MFP-A: SDXL LoRAs checked by the same fit rule the newer families use, on Forge/A1111 and on ComfyUI.

The owner's limits: at most 8 LoRAs, each weight from -2.0 to 2.0, a warning when more than 4 are used. A LoRA whose own
metadata (embedded keys, sidecar or registry family) names another family is refused; a Pony LoRA on an Illustrious
checkpoint (or the reverse) only warns; a file that names no family runs as it always did. File names never decide.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from src.assets.compatibility import ModelFamily
from src.image_backends.forge_klein_lora import (
    _NAMED_FAMILIES,
    KleinLoraDecision,
    KleinLoraStatus,
    LoraFitRule,
    LoraResolver,
    RegistryLoraResolver,
    _remedy,
    _squash,
    extract_lora_tags,
)

logger = logging.getLogger(__name__)

SDXL_MAX_LORAS = 8
SDXL_WARN_ABOVE_LORAS = 4
SDXL_WEIGHT_MIN = -2.0
SDXL_WEIGHT_MAX = 2.0

#: Both are SDXL derivatives. Told apart only to warn about a mix, never to refuse.
_LINEAGES = ("pony", "illustrious")
_SD_OLDER = re.compile(r"^(?:[a-z0-9]+/)?(?:sd|stablediffusion)v?[0-9].*$")


def _lineage(value: str) -> str:
    for name in _LINEAGES:
        if value.startswith(name) or value.startswith(f"{name}diffusion"):
            return name
    return ""


def _normalize(raw: Any) -> str:
    """``sdxl`` for any SDXL spelling, ``pony`` / ``illustrious`` for those two, else the squashed value."""

    value = _squash(raw)
    lineage = _lineage(value)
    if lineage:
        return lineage
    if "sdxl" in value or "stablediffusionxl" in value:
        return "sdxl"
    return value


def _names_other(raw: Any) -> bool:
    value = _squash(raw)
    if "xl" in value:
        return False
    if _SD_OLDER.match(value):
        return True
    return any(pattern.match(value) for _name, pattern in _NAMED_FAMILIES)


SDXL_RULE = LoraFitRule(
    label="SDXL",
    values=frozenset({"sdxl", "pony", "illustrious"}),
    normalize=_normalize,
    names_other=_names_other,
    other_noun="different model family",
    registry_family=ModelFamily.SDXL,
    remedy=_remedy("SDXL 1.0"),
)


class SdxlLoraError(ValueError):
    """An SDXL job's LoRAs cannot run as asked (the job is refused before anything is sent)."""


@dataclass(frozen=True, slots=True)
class SdxlLoraCheck:
    problems: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


def checkpoint_lineage(model_name: str | None) -> str:
    """``pony`` / ``illustrious`` / ``""`` for the checkpoint, read from its name the way model triage does."""

    lowered = re.sub(r"[\s._-]+", "", str(model_name or "").lower())
    for name in _LINEAGES:
        if name in lowered:
            return name
    return ""


def check_sdxl_loras(
    prompt: str,
    *,
    resolver: LoraResolver | None,
    model_name: str | None = None,
) -> SdxlLoraCheck:
    """Problems (refuse) and warnings for the ``<lora:>`` tags of one SDXL prompt. A prompt without tags passes."""

    tags, malformed = extract_lora_tags(prompt)
    problems = [f"malformed LoRA tag {tag!r}" for tag in malformed]
    warnings: list[str] = []
    if len(tags) > SDXL_MAX_LORAS:
        problems.append(f"{len(tags)} LoRAs are requested but SDXL admits at most {SDXL_MAX_LORAS}")
    elif len(tags) > SDXL_WARN_ABOVE_LORAS:
        warnings.append(
            f"{len(tags)} LoRAs are used; more than {SDXL_WARN_ABOVE_LORAS} often muddy the picture"
        )
    for tag in tags:
        if not SDXL_WEIGHT_MIN <= tag.weight <= SDXL_WEIGHT_MAX:
            problems.append(
                f"LoRA '{tag.name}' weight {tag.weight:g} is outside the SDXL range "
                f"({SDXL_WEIGHT_MIN:g} to {SDXL_WEIGHT_MAX:g})"
            )
    if resolver is not None:
        resolve = _bound(resolver)
        wanted = checkpoint_lineage(model_name)
        for tag in tags:
            decision = resolve(tag.name)
            if decision.status in (KleinLoraStatus.INCOMPATIBLE, KleinLoraStatus.CONFLICTING):
                problems.append(
                    f"LoRA '{tag.name}' is not made for SDXL ({decision.status.value}): "
                    f"{decision.reason}; {SDXL_RULE.remedy}"
                )
            elif decision.status is KleinLoraStatus.COMPATIBLE:
                made_for = _lineage(_squash(decision.evidence_raw_value))
                if wanted and made_for and made_for != wanted:
                    warnings.append(
                        f"LoRA '{tag.name}' says it was made for {made_for.title()} but the "
                        f"checkpoint is {wanted.title()}; the picture may come out off"
                    )
    return SdxlLoraCheck(tuple(problems), tuple(warnings))


def _bound(resolver: LoraResolver) -> Any:
    bind = getattr(resolver, "for_rule", None)
    return bind(SDXL_RULE) if callable(bind) else resolver


def is_sdxl_checkpoint(model_name: str | None, family_lookup: Any = None) -> bool:
    """True only when the registry's own evidence says the checkpoint is SDXL (an unknown checkpoint is left alone)."""

    from src.image_backends.model_policy import RegistryFamilyLookup, resolve_model_policy

    try:
        policy = resolve_model_policy(
            model_name, family_lookup=family_lookup or RegistryFamilyLookup()
        )
    except Exception:  # noqa: BLE001 - unreadable evidence is absent evidence
        return False
    return policy.family == "sdxl" and not policy.refusal


def default_resolver() -> LoraResolver:
    """Registry-backed like the other families; with no WebUI root it says nothing, so the job runs as before."""

    return RegistryLoraResolver(rule=SDXL_RULE)


def enforce_sdxl_loras(
    prompt: str,
    *,
    resolver: LoraResolver | None,
    model_name: str | None = None,
    where: str = "SDXL",
) -> SdxlLoraCheck:
    """Raise ``SdxlLoraError`` for a refusal, log each warning, return the check."""

    result = check_sdxl_loras(prompt, resolver=resolver, model_name=model_name)
    for warning in result.warnings:
        logger.warning("[SDXL LoRA] %s", warning)
    if result.problems:
        raise SdxlLoraError(f"{where} cannot run this work: " + "; ".join(result.problems))
    return result


__all__ = [
    "SDXL_MAX_LORAS",
    "SDXL_RULE",
    "SdxlLoraCheck",
    "SdxlLoraError",
    "is_sdxl_checkpoint",
    "check_sdxl_loras",
    "enforce_sdxl_loras",
]
