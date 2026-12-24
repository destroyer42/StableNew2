"""The LoRA weight range each model family's admission rule allows, for the controls that set a weight.

No limit is defined here: every number is the one the family's own check refuses by (the same checks a phone job
passes), so a control cannot drift from what the queue accepts.
"""

from __future__ import annotations

import math

from src.image_backends.forge_klein_lora import LORA_WEIGHT_MAX, LORA_WEIGHT_MIN_EXCLUSIVE
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILES
from src.image_backends.model_policy import FAMILY_SDXL
from src.image_backends.sdxl_lora_fit import SDXL_WEIGHT_MAX, SDXL_WEIGHT_MIN

FAMILY_Z_IMAGE = "z_image"


def lora_weight_range(family: str | None) -> tuple[float, float]:
    """``(lowest, highest)`` weight for a family; an unknown or unlisted family gets the general positive range."""

    if family == FAMILY_SDXL:
        return SDXL_WEIGHT_MIN, SDXL_WEIGHT_MAX
    if family == FAMILY_Z_IMAGE:
        return ZIMAGE_PROFILES[-1].lora_strength_range
    return LORA_WEIGHT_MIN_EXCLUSIVE, LORA_WEIGHT_MAX


def lora_weight_refusal(family: str | None, value: float) -> str | None:
    """Why the family's rule would refuse this weight, naming the range; ``None`` when it would not."""

    low, high = lora_weight_range(family)
    exclusive = family not in (FAMILY_SDXL, FAMILY_Z_IMAGE)  # the general rule excludes its low end
    if math.isfinite(value) and value <= high and (value > low if exclusive else value >= low):
        return None
    if exclusive:
        return f"Weight must be above {low:g} and at most {high:g}."
    return f"Weight must be from {low:g} to {high:g}."


__all__ = ["FAMILY_Z_IMAGE", "lora_weight_range", "lora_weight_refusal"]
