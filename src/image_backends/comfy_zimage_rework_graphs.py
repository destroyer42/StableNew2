"""COMFY-ZIMAGE-LEG: the frozen Z-Image Turbo graphs that start from a picture (pure; no Comfy import).

``build_zimage_graph`` with the empty latent replaced by the picture, for image to image, and with a mask on that latent
for one redraw of the face pass. The recipe is unchanged: Euler, Beta, 9 steps, CFG 1, shift 9.

Strength means what it means on Forge: Forge makes the full 9-step schedule and runs the last ``int(strength * 9) + 1``
steps of it. ``SplitSigmas`` cuts the same full schedule at that step. ``BasicScheduler``'s own ``denoise`` is not used:
it stretches a longer schedule instead, so the same strength would change the picture by another amount.
"""

from __future__ import annotations

from typing import Any

from src.image_backends.comfy_klein_graphs import _n
from src.image_backends.comfy_zimage_graphs import (
    LORA_NODE_CLASSES,
    T2I_NODE_CLASSES,
    ZImageComfyGraph,
    build_zimage_graph,
    canonical_sha256,
)
from src.image_backends.comfy_zimage_profile import (
    ZIMAGE_COMFY_BF16_V2,
    ZIMAGE_COMFY_FP8_V2,
    ZImageComfyProfile,
    ZImageComfyProfileError,
)

_PICTURE_NODES = ("LoadImage", "VAEEncode", "SplitSigmas")
_MASK_NODES = ("LoadImageMask", "SetLatentNoiseMask")


def build_zimage_rework_graph(
    profile: ZImageComfyProfile,
    *,
    prompt: str,
    seed: int,
    start_step: int,
    picture: str,
    filename_prefix: str,
    mask: str = "",
    loras: tuple[tuple[str, float], ...] = (),
) -> dict[str, dict[str, Any]]:
    """``picture`` and ``mask`` are uploaded names; the result has the picture's size. White in the mask is redrawn."""

    if not 0 <= start_step < profile.steps:
        raise ZImageComfyProfileError(
            f"{profile.display_name} cannot start at step {start_step} of {profile.steps}"
        )
    graph = build_zimage_graph(
        profile,
        prompt=prompt,
        width=0,
        height=0,
        seed=seed,
        filename_prefix=filename_prefix,
        loras=loras,
    )
    del graph["11"]  # the empty latent, the only node with a size
    graph["40"] = _n("LoadImage", image=picture)
    graph["42"] = _n("VAEEncode", pixels=["40", 0], vae=["3", 0])
    graph["44"] = _n("SplitSigmas", sigmas=["10", 0], step=start_step)
    latent = "42"
    if mask:
        graph["41"] = _n("LoadImageMask", image=mask, channel="red")
        graph["43"] = _n("SetLatentNoiseMask", samples=["42", 0], mask=["41", 0])
        latent = "43"
    graph["12"]["inputs"].update(sigmas=["44", 1], latent_image=[latent, 0])
    return graph


def rework_template_sha256(profile: ZImageComfyProfile, *, masked: bool, loras: int = 0) -> str:
    return canonical_sha256(
        build_zimage_rework_graph(
            profile,
            prompt="",
            seed=0,
            start_step=0,
            picture="a",
            mask="b" if masked else "",
            filename_prefix="x",
            loras=(("a", 1.0), ("b", 1.0))[:loras],
        )
    )


#: By profile and masked or not, for 0, 1 and 2 LoRAs. Literals, as in ``comfy_zimage_graphs``; a test recomputes them.
_TEMPLATE_SHA256: dict[tuple[str, bool], tuple[str, str, str]] = {
    (ZIMAGE_COMFY_FP8_V2.profile_id, False): (
        "bffeb47e2ae1f5adfeb8003a5b57fff28461da0e19e5d27cf9b13874699b64b4",
        "47be747f03f5a7c8a1a73e2dfb9b873c3834b5ac51361441074f4a5a7602946d",
        "1f842b0a4198a424cdaefea8b6bf284b69f986550e5a3fa7162806b9060174d8",
    ),
    (ZIMAGE_COMFY_FP8_V2.profile_id, True): (
        "c676789865b4ffc20098769f16fef43cd2522d84027ee720efd4dbe5a14f46e9",
        "01f4b9bbdf25af0c7b6cc25248e5b3c6066ea94da90920ddd5387b75f5929a3d",
        "4a0d0a6dc236d4bcb368027aefe4c52e4ab38212525b8e5b0989cdbecd2ae5ae",
    ),
    (ZIMAGE_COMFY_BF16_V2.profile_id, False): (
        "8214f8b9a6ab421da88d8e0d0f1dc31bf72f6f6263c2206c67c4fc45e5f4d86a",
        "581c2e1515eaf1d19dd3ee547ac40f075fda2b805f40e0f10d0f8cfb38f06dd1",
        "2a28738ce4ebc7e4cb1a53f9b1d5d7c0c2bbbf4302063a44eef1f1efa17f6c24",
    ),
    (ZIMAGE_COMFY_BF16_V2.profile_id, True): (
        "5310658c584002d748403294415cfcd0e8ea1e9b18ccacc08405543a8b8e10e7",
        "049f638434c75bd3caa83f0051c811c0d57b64976c0877567015cdea6e6ad5d6",
        "1714fb47e815d5b19743d647546cfc3bb505b7d1c756717394be6b8a96c73a4d",
    ),
}


def zimage_rework_graph(
    profile: ZImageComfyProfile, *, masked: bool, loras: int = 0
) -> ZImageComfyGraph:
    """The frozen graph of an image-to-image stage, or (``masked``) of one face pass redraw."""

    hashes = _TEMPLATE_SHA256.get((profile.profile_id, masked))
    if hashes is None or profile.version != 2 or not 0 <= loras < len(hashes):
        raise ZImageComfyProfileError(
            f"No frozen picture graph for {profile.display_name} v{profile.version} with {loras} LoRAs"
        )
    kinds = LORA_NODE_CLASSES if loras else T2I_NODE_CLASSES
    return ZImageComfyGraph(
        ("z_image_turbo_face_redraw" if masked else "z_image_turbo_i2i")
        + (f"_lora_{loras}" if loras else ""),
        "1.0.0",
        (
            *(kind for kind in kinds if kind != "EmptySD3LatentImage"),
            *_PICTURE_NODES,
            *(_MASK_NODES if masked else ()),
        ),
        hashes[loras],
    )


__all__ = ["build_zimage_rework_graph", "rework_template_sha256", "zimage_rework_graph"]
