"""COMFY-ZIMAGE-LEG: the frozen Z-Image Turbo Comfy graph and the readiness checks (pure; no Comfy import).

One API-format Comfy prompt, one immutable version. Only typed slots are substituted (prompt, seed, width, height, the
LoRAs, the output filename prefix); every node, link and other value is fixed. Any change is a new version;
``template_sha256`` pins it.

Native ComfyUI 0.48.2 nodes with Forge's recipe. ``ModelSamplingAuraFlow`` sets shift 9 (ComfyUI's own default for this
model is 3) and keeps the model's timestep multiplier of 1; ``ModelSamplingSD3`` would set 1000. ``BasicGuider`` is CFG 1.
The LoRAs sit between the loader and the shift, so the guider and the schedule both see the one patched model.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.image_backends.comfy_image_readiness import (
    ComfyInstallationStatus,
    ModelFolders,
    _check_asset,
    _input_options,
    _sha256,
    comfy_model_folders,
)
from src.image_backends.comfy_klein_graphs import SAVE_NODE_ID, _n, canonical_sha256
from src.image_backends.comfy_zimage_profile import (
    ZIMAGE_COMFY_BF16_V1,
    ZIMAGE_COMFY_FP8_V1,
    ZImageComfyProfile,
    ZImageComfyProfileError,
)

#: ``CLIPLoader.type``; with a Qwen3 4B file it gives the Z-Image tokenizer and chat template.
CLIP_TYPE = "lumina2"
T2I_NODE_CLASSES: tuple[str, ...] = (
    "UNETLoader",
    "CLIPLoader",
    "VAELoader",
    "ModelSamplingAuraFlow",
    "CLIPTextEncode",
    "BasicGuider",
    "KSamplerSelect",
    "BasicScheduler",
    "RandomNoise",
    "EmptySD3LatentImage",
    "SamplerCustomAdvanced",
    "VAEDecode",
    "SaveImage",
)
LORA_NODE_CLASSES: tuple[str, ...] = (*T2I_NODE_CLASSES, "LoraLoaderModelOnly")


def build_zimage_graph(
    profile: ZImageComfyProfile,
    *,
    prompt: str,
    width: int,
    height: int,
    seed: int,
    filename_prefix: str,
    loras: tuple[tuple[str, float], ...] = (),
) -> dict[str, dict[str, Any]]:
    """The picture graph. ``loras`` are ``(name as ComfyUI lists it, strength)``, applied in prompt order."""

    if len(loras) > profile.max_loras:
        raise ZImageComfyProfileError(
            f"{profile.display_name} takes at most {profile.max_loras} LoRAs"
        )
    graph = {
        "1": _n("UNETLoader", unet_name=profile.diffusion_model.filename, weight_dtype="default"),
        "2": _n(
            "CLIPLoader", clip_name=profile.text_encoder.filename, type=CLIP_TYPE, device="default"
        ),
        "3": _n("VAELoader", vae_name=profile.vae.filename),
        "4": _n("ModelSamplingAuraFlow", model=["1", 0], shift=profile.shift),
        "5": _n("CLIPTextEncode", text=prompt, clip=["2", 0]),
        "6": _n("BasicGuider", model=["4", 0], conditioning=["5", 0]),
        "7": _n("KSamplerSelect", sampler_name=profile.sampler),
        "8": _n("RandomNoise", noise_seed=seed),
        "10": _n(
            "BasicScheduler",
            model=["4", 0],
            scheduler=profile.scheduler,
            steps=profile.steps,
            denoise=1.0,
        ),
        "11": _n("EmptySD3LatentImage", width=width, height=height, batch_size=1),
        "12": _n(
            "SamplerCustomAdvanced",
            noise=["8", 0],
            guider=["6", 0],
            sampler=["7", 0],
            sigmas=["10", 0],
            latent_image=["11", 0],
        ),
        "13": _n("VAEDecode", samples=["12", 0], vae=["3", 0]),
        SAVE_NODE_ID: _n("SaveImage", images=["13", 0], filename_prefix=filename_prefix),
    }
    source = "1"
    for index, (name, strength) in enumerate(loras):
        node = str(20 + index)
        graph[node] = _n(
            "LoraLoaderModelOnly", model=[source, 0], lora_name=name, strength_model=float(strength)
        )
        source = node
    graph["4"]["inputs"]["model"] = [source, 0]
    return graph


@dataclass(frozen=True, slots=True)
class ZImageComfyGraph:
    graph_id: str
    version: str
    required_node_classes: tuple[str, ...]
    #: Hash of the graph built with neutral slot values; a test pins it.
    template_sha256: str

    def reference(self) -> dict[str, str]:
        return {
            "id": self.graph_id,
            "version": self.version,
            "template_sha256": self.template_sha256,
        }


def template_sha256(profile: ZImageComfyProfile, loras: int = 0) -> str:
    return canonical_sha256(
        build_zimage_graph(
            profile,
            prompt="",
            width=1024,
            height=1024,
            seed=0,
            filename_prefix="x",
            loras=(("a", 1.0), ("b", 1.0))[:loras],
        )
    )


#: Version 2 added stages (``comfy_zimage_rework_graphs``); the text-to-image graph is version 1's.
_VERSIONS = (1, 2)
# Pinned as literals, not hashed at import: importing this module must not call sha256 (the asset registry's no-rehash
# tests count every sha256 call in the process). A test recomputes them. By profile, for 0, 1 and 2 LoRAs.
_TEMPLATE_SHA256: dict[str, tuple[str, str, str]] = {
    ZIMAGE_COMFY_FP8_V1.profile_id: (
        "b15beb44d72007e0bf77bac3e083924cbc317a706c15ed2086f956873947816a",
        "36992475543495d1a8c9266a413b1e9a3de891dbd06cdf80b218ae6b3fc73b83",
        "51838c778f3588941599be5f1ef222899aa86555ec076fb120e62e9e62d73de9",
    ),
    ZIMAGE_COMFY_BF16_V1.profile_id: (
        "7499efcba8d83b750d05db9079c9b137f6105404f10beae0b3d112289d5abdf2",
        "3804bf20ccc7bec742acbb4c905edf841f19d3987fb4e7da71840500c56e97fa",
        "0cb8b2604c932aae2893c06a54fdb7caf2c9d3b2cbfdf1053d71ada1d9bcad8d",
    ),
}


def graph_for_zimage_comfy_profile(profile: ZImageComfyProfile, loras: int = 0) -> ZImageComfyGraph:
    """The frozen graph a job with this many LoRAs really sends."""

    hashes = _TEMPLATE_SHA256.get(profile.profile_id)
    if hashes is None or profile.version not in _VERSIONS or not 0 <= loras < len(hashes):
        raise ZImageComfyProfileError(
            f"No frozen graph for {profile.display_name} v{profile.version} with {loras} LoRAs"
        )
    return ZImageComfyGraph(
        profile.graph_id if not loras else f"{profile.graph_id}_lora_{loras}",
        profile.graph_version,
        LORA_NODE_CLASSES if loras else T2I_NODE_CLASSES,
        hashes[loras],
    )


def probe_zimage_comfy_graph(
    profile: ZImageComfyProfile, graph: ZImageComfyGraph, object_info: Any
) -> tuple[str, ...]:
    """Problems that stop the frozen graph from running on this ComfyUI; empty when it can be queued."""

    if not isinstance(object_info, Mapping) or not object_info:
        return ("ComfyUI returned no node information",)
    problems = [
        f"ComfyUI has no '{kind}' node"
        for kind in graph.required_node_classes
        if kind not in object_info
    ]
    for kind, name, expected in (
        ("UNETLoader", "unet_name", profile.diffusion_model.filename),
        ("CLIPLoader", "clip_name", profile.text_encoder.filename),
        ("CLIPLoader", "type", CLIP_TYPE),
        ("VAELoader", "vae_name", profile.vae.filename),
        ("KSamplerSelect", "sampler_name", profile.sampler),
        ("BasicScheduler", "scheduler", profile.scheduler),
    ):
        if kind in object_info and expected not in _input_options(object_info, kind, name):
            problems.append(f"ComfyUI does not list '{expected}' for {kind}.{name}")
    return tuple(problems)


def check_zimage_comfy_installation(
    profile: ZImageComfyProfile,
    *,
    folders: ModelFolders | None = None,
    verify_sha256: bool = False,
    hasher: Callable[[Path], str] = _sha256,
) -> ComfyInstallationStatus:
    """Check the pinned files in the configured Comfy model folders without loading weights. Never raises."""

    try:
        resolved = comfy_model_folders() if folders is None else folders
    except (OSError, ValueError) as exc:
        return ComfyInstallationStatus(False, (f"Local model identity cannot be verified: {exc}",))
    problems: list[str] = []
    paths: dict[str, str] = {}
    for asset in profile.assets:
        path, asset_problems = _check_asset(asset, resolved, verify_sha256, hasher)
        problems.extend(asset_problems)
        if path is not None:
            paths[asset.filename] = path
    ready = not problems
    return ComfyInstallationStatus(
        ready, tuple(problems), paths, sha256_verified=ready and verify_sha256
    )


def require_zimage_comfy_files(profile: ZImageComfyProfile) -> None:
    """Refuse work whose files ComfyUI has not got, before it waits in the queue (names and sizes; no hashing)."""

    status = check_zimage_comfy_installation(profile)
    if not status.ready:
        raise ZImageComfyProfileError(
            f"ComfyUI cannot run {profile.display_name}: {'; '.join(status.problems)}"
        )


__all__ = [
    "CLIP_TYPE",
    "LORA_NODE_CLASSES",
    "SAVE_NODE_ID",
    "T2I_NODE_CLASSES",
    "ZImageComfyGraph",
    "build_zimage_graph",
    "canonical_sha256",
    "check_zimage_comfy_installation",
    "graph_for_zimage_comfy_profile",
    "probe_zimage_comfy_graph",
    "require_zimage_comfy_files",
    "template_sha256",
]
