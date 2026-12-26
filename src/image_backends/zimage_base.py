"""Z-Image base (not the distilled Turbo): recognised by its file name, and without a recipe until one is tested for it."""

from __future__ import annotations

import re

from src.image_backends.forge_klein_profile import _model_key
from src.image_backends.model_readiness import z_image_variant_refusal

#: The publisher's repack names of the base transformer, separators removed.
_ZIMAGE_BASE_KEY = re.compile(r"zimage(bf16|fp16|fp32|fp8[a-z0-9]*)?")
ZIMAGE_BASE_POLICY_ID = "z_image_base_no_recipe"
ZIMAGE_BASE_REASON = (
    "This is Z-Image base, not Turbo. StableNew has no tested recipe for it and does not put Turbo settings on "
    "it. It can be tried, with a warning."
)


def is_zimage_base_name(name: str | None) -> bool:
    """Whether a file name says Z-Image base. Only meaningful for a file already known to be a Z-Image transformer."""

    key = re.sub(r"[^a-z0-9]", "", _model_key(str(name or "")).removesuffix(".gguf"))
    return "turbo" not in key and ("zimagebase" in key or bool(_ZIMAGE_BASE_KEY.fullmatch(key)))


def unproven_zimage(name: str | None) -> tuple[str, str, str]:
    """Policy id, label and warning sentence for a Z-Image transformer that is not one of the exact Turbo files."""

    if is_zimage_base_name(name):
        return ZIMAGE_BASE_POLICY_ID, "Z-Image base (no recipe)", ZIMAGE_BASE_REASON
    return "z_image_variant_unverified", "Z-Image (variant unverified)", z_image_variant_refusal()
