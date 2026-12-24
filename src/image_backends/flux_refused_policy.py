"""The policy of a FLUX layout class that has no executable profile (split out of ``model_policy``)."""

from __future__ import annotations

from typing import Any

from src.assets.flux_variant import (
    VARIANT_FLUX1_SCHNELL,
    VARIANT_FLUX2_KLEIN_4B,
    VARIANT_FLUX2_KLEIN_9B,
    variant_label,
)
from src.image_backends.forge_flux1_profile import flux_variant_refusal
from src.image_backends.image_backend_types import FORGE_IMAGE_BACKEND_ID
from src.image_backends.klein9b_evidence import klein9b_tested_note
from src.image_backends.model_policy import (
    _UNSUPPORTED,
    DIALECT_NATURAL_LANGUAGE,
    EVIDENCE_REGISTRY,
    FAMILY_FLUX,
    FAMILY_FLUX1,
    FAMILY_FLUX2_KLEIN,
    ModelPolicy,
    _controls,
    _features,
)


def klein9b_note(variant: str, model_name: str, family_lookup: Any) -> str:
    """What was measured for this exact Klein 9B file, when the lookup already holds its verified digest."""

    digest = getattr(family_lookup, "verified_sha256", None)
    if variant != VARIANT_FLUX2_KLEIN_9B or digest is None:
        return ""
    return klein9b_tested_note(digest(model_name))


def flux_refused_policy(variant: str, *, tested_note: str = "") -> ModelPolicy:
    """A FLUX layout class with no executable profile: labelled precisely, every feature unsupported.

    ``tested_note`` (a measured Klein 9B file) replaces the refusal sentence; everything else stays the same.
    """

    family = (
        FAMILY_FLUX1
        if variant == VARIANT_FLUX1_SCHNELL
        else (
            FAMILY_FLUX2_KLEIN
            if variant in (VARIANT_FLUX2_KLEIN_4B, VARIANT_FLUX2_KLEIN_9B)
            else FAMILY_FLUX
        )
    )
    refusal = "" if tested_note else flux_variant_refusal(variant)
    label = variant_label(variant)
    if not tested_note:
        label += " (untested)" if variant == VARIANT_FLUX2_KLEIN_9B else " (refused)"
    return ModelPolicy(
        policy_id=f"flux_refused:{variant}",
        family=family,
        display_name=label,
        evidence=EVIDENCE_REGISTRY,
        allowed_backends=(FORGE_IMAGE_BACKEND_ID,),
        controls=_controls(),
        features=_features(_UNSUPPORTED),
        stages=(),
        modes=(),
        prompt_dialect=DIALECT_NATURAL_LANGUAGE,
        note=tested_note or refusal,
        refusal=refusal,
        tested_note=tested_note,
    )


def flux_refused_policy_for(variant: str, model_name: str, family_lookup: Any) -> ModelPolicy:
    """The policy of this file: a measured Klein 9B file carries its note, any other one its refusal sentence."""

    return flux_refused_policy(
        variant, tested_note=klein9b_note(variant, model_name, family_lookup)
    )


__all__ = ["flux_refused_policy", "flux_refused_policy_for"]
