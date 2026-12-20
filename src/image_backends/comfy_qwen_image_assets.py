"""The plain building blocks of the Qwen-Image (Comfy) profiles: source facts, one model file, resource floors, the error."""

from __future__ import annotations

from dataclasses import dataclass

from src.image_backends.forge_klein_profile import KleinProfileError

QWEN_IMAGE_FAMILY = "qwen_image"
QWEN_IMAGE_REPO_ID = "Comfy-Org/Qwen-Image-2.1"
QWEN_IMAGE_REVISION = "aacf31a6d48e707f352ecba714cee0680da3479b"
QWEN_IMAGE_LICENCE = "Qwen Research License (non-commercial: research or evaluation only)"


class QwenImageProfileError(KleinProfileError):
    """Qwen-Image intent is outside its v1 envelope."""


@dataclass(frozen=True, slots=True)
class ComfyModelAsset:
    """One exact model file in a configured Comfy model folder (never downloaded or moved by StableNew)."""

    role: str
    folder: str
    filename: str
    size: int
    sha256: str


@dataclass(frozen=True, slots=True)
class QwenImageResources:
    """Fail-closed floors and the wait cap. Proposals from public facts; physical qualification must confirm them."""

    #: Free VRAM Comfy reports (``system_stats``) before the graph is queued.
    min_free_vram_bytes: int = 10 * 1024**3
    #: Free host RAM Comfy reports before the graph is queued (the weights are paged in from disk).
    min_free_ram_bytes: int = 12 * 1024**3
    #: Longest wait for the one prompt's history entry, including a cold model load.
    history_timeout_seconds: float = 900.0
