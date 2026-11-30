"""The helper LoRA files the Wan2.2 I2V-A14B 4-step workflow admits beside its fixed lightx2v pair (WAN-LORA).

A pin is immutable: a different file is a new helper id.  Kept here, outside ``src.video``, so the asset readiness
projection can name the product policy it reports without importing the video package.  The curated asset catalog pins
the same files for acquisition; a test holds the two equal.  Sizes and SHA-256 values are the Civitai public API's.
"""

from __future__ import annotations

from typing import NamedTuple


class WanHelperFile(NamedTuple):
    name: str
    size_bytes: int
    sha256: str
    civitai_version: str


class WanHelperLora(NamedTuple):
    helper_id: str
    label: str
    civitai_model: str
    #: The strength a slot starts at on each half it has (the author's figure where one exists).
    default_strength: float
    high: WanHelperFile | None
    low: WanHelperFile | None


WAN_HELPER_LORAS: tuple[WanHelperLora, ...] = (
    WanHelperLora(
        "general-nsfw-v008a",
        "WAN General NSFW v0.08a",
        "1307155",
        0.9,
        WanHelperFile(
            "NSFW-22-H-e8.safetensors",
            613_516_752,
            "34e2144d3cd65360f97d09ccbe03e1c39a096df6c9234af5fe3899d1b63cda39",
            "2073605",
        ),
        WanHelperFile(
            "NSFW-22-L-e8.safetensors",
            613_516_752,
            "d6b783742f4d5fd63a0223ae1d5bf64fc995a6b408480ac2a00528ae0d4146db",
            "2083303",
        ),
    ),
    WanHelperLora(
        "dr34ml4y-i2v-v2",
        "DR34ML4Y I2V v2",
        "1811313",
        0.6,
        WanHelperFile(
            "DR34ML4Y_I2V_14B_HIGH_V2.safetensors",
            306_807_976,
            "d9931756c202bd8d4946c0d163c1269231a6352b51bb4235f6a19894c9ad8c68",
            "2553151",
        ),
        WanHelperFile(
            "DR34ML4Y_I2V_14B_LOW_V2.safetensors",
            306_807_976,
            "066ee4bfafb685c85f08174c8283cd11bc6d36f4845347f20d633ab44581601f",
            "2553271",
        ),
    ),
    WanHelperLora(
        "k3nk-4llinone-v1",
        "K3NK 4llinOne Helper v1.0",
        "2206794",
        0.6,
        WanHelperFile(
            "wan22-k3nk4llinon3-16epoc-full-high-k3nk.safetensors",
            613_516_752,
            "af6318f633df92f3952000f048bd9af033ee825480a13bb3cb643653f5719eca",
            "2484657",
        ),
        WanHelperFile(
            "wan22-k3nk4llinon3-15epoc-full-low-k3nk.safetensors",
            306_807_976,
            "72bbd4b7f72d357ba17dd56b07a546b20258ba8b07c5e12ea6edd2c887056d21",
            "2538990",
        ),
    ),
)

__all__ = ["WAN_HELPER_LORAS", "WanHelperFile", "WanHelperLora"]
