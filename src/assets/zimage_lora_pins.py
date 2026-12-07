"""The LoRA files the Z-Image Turbo profiles admit: ``(file name, size, SHA-256, Civitai model, version)``.

FP8 v3 onwards and full precision v5. Immutable with them (a different file is a new profile version).Kept here, outside ``src.image_backends``, so the asset
readiness projection can name the product policy it reports without importing a backend. The curated asset catalog pins
the same files for acquisition; a test holds the two equal.
"""

from __future__ import annotations

ZIMAGE_V3_LORA_FILES: tuple[tuple[str, int, str, str, str], ...] = (
    (
        "NSFW_master_ZIT_000017532.safetensors",
        621_346_936,
        "36320cddae030103ff72b43c2878cb6659079bb7b742b9e90a94b5f9d6b6d33d",
        "667086",
        "2904324",
    ),
    (
        "ZPenisv2.safetensors",
        170_128_216,
        "1d1b4f7d2e6616a2d333290b8d33a47d91749546bd815656886be16524448b0b",
        "2182401",
        "2518730",
    ),
)
