"""KLEIN-COMFY-1: the frozen FLUX.2 Klein 4B Comfy text-to-image graph and the install check (pure; no Comfy import).

One API-format Comfy prompt, one immutable version. Only typed slots are substituted (prompt, seed, width, height, the
output filename prefix); every node, link and other value is fixed. Any change is a new version; ``template_sha256`` pins it.

The nodes are the 2026-12-20 klein-9b trial's working 4B graph (native ComfyUI 0.48.2 nodes, ``CLIPLoader`` type
``flux2``), with Forge's recipe: ``BasicGuider`` is CFG 1 (no negative branch), the sampler is ``euler`` and the schedule
is ``BasicScheduler`` ``beta`` (Forge: Euler, Beta). The trial itself used ``Flux2Scheduler``; whether the two schedules
differ visibly is what the parity harness answers.

Graph 1.1.0 (KLEIN-COMFY-2) adds a negative prompt. ``NAGuidance`` patches the model's attention and compares the positive
and the negative half of one batch, so it does nothing behind ``BasicGuider``, which has no negative half. The graph
therefore uses ``CFGGuider`` at CFG 1: the node turns off ComfyUI's skip of the negative branch at CFG 1, and CFG 1 itself
adds nothing. Without a negative text the 1.0.0 graph is sent unchanged.

Graph 1.2.0 (COMFY-KLEIN-EDIT) puts one ``LoraLoaderModelOnly`` between the model and both its users, the guider and the
schedule. Without a LoRA the 1.0.0 graph is sent unchanged.
"""

from __future__ import annotations

import hashlib
import json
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
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_PROFILE_V1,
    KLEIN_COMFY_PROFILE_V2,
    KLEIN_COMFY_PROFILE_V3,
    KleinComfyProfile,
    KleinComfyProfileError,
)

#: The node whose ``images`` output is the job's one picture (shared with the other Comfy image graphs).
SAVE_NODE_ID = "9"
#: ``CLIPLoader.type`` for the FLUX.2 Klein text encoder (Qwen3 4B).
CLIP_TYPE = "flux2"
T2I_NODE_CLASSES: tuple[str, ...] = (
    "UNETLoader",
    "CLIPLoader",
    "VAELoader",
    "KSamplerSelect",
    "RandomNoise",
    "CLIPTextEncode",
    "BasicGuider",
    "BasicScheduler",
    "EmptyFlux2LatentImage",
    "SamplerCustomAdvanced",
    "VAEDecode",
    "SaveImage",
)
NAG_NODE_CLASSES: tuple[str, ...] = (
    *(kind for kind in T2I_NODE_CLASSES if kind != "BasicGuider"),
    "NAGuidance",
    "CFGGuider",
)
LORA_NODE_CLASSES: tuple[str, ...] = (*T2I_NODE_CLASSES, "LoraLoaderModelOnly")


def _n(kind: str, **inputs: Any) -> dict[str, Any]:
    return {"class_type": kind, "inputs": inputs}


def build_t2i_graph(
    profile: KleinComfyProfile,
    *,
    prompt: str,
    width: int,
    height: int,
    seed: int,
    filename_prefix: str,
    negative: str = "",
    loras: tuple[tuple[str, float], ...] = (),
) -> dict[str, dict[str, Any]]:
    """The picture graph: the prompt goes to the text encoder as it is. A negative text adds its encode and NAG.

    ``loras`` are ``(name as ComfyUI lists it, strength)``; the profile says how many it takes.
    """

    graph = {
        "1": _n("UNETLoader", unet_name=profile.diffusion_model.filename, weight_dtype="default"),
        "2": _n(
            "CLIPLoader", clip_name=profile.text_encoder.filename, type=CLIP_TYPE, device="default"
        ),
        "3": _n("VAELoader", vae_name=profile.vae.filename),
        "5": _n("CLIPTextEncode", text=prompt, clip=["2", 0]),
        "6": _n("BasicGuider", model=["1", 0], conditioning=["5", 0]),
        "7": _n("KSamplerSelect", sampler_name=profile.sampler),
        "8": _n("RandomNoise", noise_seed=seed),
        "10": _n(
            "BasicScheduler",
            model=["1", 0],
            scheduler=profile.scheduler,
            steps=profile.steps,
            denoise=1.0,
        ),
        "11": _n("EmptyFlux2LatentImage", width=width, height=height, batch_size=1),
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
    if negative.strip():
        if profile.nag is None:
            raise KleinComfyProfileError(
                f"{profile.display_name} v{profile.version} takes no negative prompt"
            )
        graph["14"] = _n("CLIPTextEncode", text=negative, clip=["2", 0])
        graph["15"] = _n("NAGuidance", model=["1", 0], **profile.nag.to_dict())
        graph["6"] = _n(
            "CFGGuider",
            model=["15", 0],
            positive=["5", 0],
            negative=["14", 0],
            cfg=profile.cfg_scale,
        )
    if loras:
        if len(loras) > profile.max_loras:
            raise KleinComfyProfileError(
                f"{profile.display_name} v{profile.version} takes at most {profile.max_loras} LoRAs"
            )
        ((lora_name, strength),) = loras
        graph["16"] = _n(
            "LoraLoaderModelOnly",
            model=["1", 0],
            lora_name=lora_name,
            strength_model=float(strength),
        )
        for user in ("6", "10"):
            graph[user]["inputs"]["model"] = ["16", 0]
    return graph


def canonical_sha256(graph: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(graph, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class KleinComfyGraph:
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


def template_sha256(
    profile: KleinComfyProfile,
    *,
    negative: str = "",
    loras: tuple[tuple[str, float], ...] = (),
) -> str:
    return canonical_sha256(
        build_t2i_graph(
            profile,
            prompt="",
            width=1024,
            height=1024,
            seed=0,
            filename_prefix="x",
            negative=negative,
            loras=loras,
        )
    )


# Pinned as a literal, not hashed at import: importing this module must not call sha256 (the asset registry's no-rehash
# tests count every sha256 call in the process). A test recomputes it with ``template_sha256``.
KLEIN_COMFY_T2I = KleinComfyGraph(
    KLEIN_COMFY_PROFILE_V1.graph_id,
    KLEIN_COMFY_PROFILE_V1.graph_version,
    T2I_NODE_CLASSES,
    "e2ecacf016f815f9deedffa5e7c81cd33305f90edf43410ab516f14cf54b44a3",
)


#: The graph of a job with a negative text; the hash is of the template with the negative text ``x``.
KLEIN_COMFY_T2I_NAG = KleinComfyGraph(
    KLEIN_COMFY_PROFILE_V2.graph_id,
    KLEIN_COMFY_PROFILE_V2.graph_version,
    NAG_NODE_CLASSES,
    "343433f7867c4581475b060b40fe5ad4b0045afa37fb31cf8b2959ea0423c1ff",
)


#: The graph of a job with a LoRA; the hash is of the template with the LoRA ``x`` at strength 1.
KLEIN_COMFY_T2I_LORA = KleinComfyGraph(
    KLEIN_COMFY_PROFILE_V3.graph_id,
    KLEIN_COMFY_PROFILE_V3.graph_version,
    LORA_NODE_CLASSES,
    "39dbeec287d2cfb82c4a93dfed693370f8c613db421bc07f2537005639db5682",
)


def graph_for_klein_comfy_profile(
    profile: KleinComfyProfile, *, negative: str = "", lora: bool = False
) -> KleinComfyGraph:
    """The frozen graph a job really sends: the NAG or LoRA graph only when its profile has it and the job uses it."""

    versions = {g.version for g in (KLEIN_COMFY_T2I, KLEIN_COMFY_T2I_NAG, KLEIN_COMFY_T2I_LORA)}
    if profile.graph_id != KLEIN_COMFY_T2I.graph_id or profile.graph_version not in versions:
        raise KleinComfyProfileError(
            f"No frozen graph for {profile.display_name} v{profile.version}"
        )
    if lora:
        if not profile.max_loras or negative.strip():
            raise KleinComfyProfileError(
                f"{profile.display_name} v{profile.version} has no graph for this LoRA job"
            )
        return KLEIN_COMFY_T2I_LORA
    if not negative.strip():
        return KLEIN_COMFY_T2I
    if profile.nag is None:
        raise KleinComfyProfileError(
            f"{profile.display_name} v{profile.version} takes no negative prompt"
        )
    return KLEIN_COMFY_T2I_NAG


def probe_klein_comfy_graph(
    profile: KleinComfyProfile, graph: KleinComfyGraph, object_info: Any
) -> tuple[str, ...]:
    """Problems that stop the frozen graph from running on this ComfyUI; empty when it can be queued."""

    if not isinstance(object_info, Mapping) or not object_info:
        return ("ComfyUI returned no node information",)
    problems = [
        f"ComfyUI has no '{kind}' node"
        for kind in graph.required_node_classes
        if kind not in object_info
    ]
    checks: tuple[tuple[str, str, str], ...] = (
        ("UNETLoader", "unet_name", profile.diffusion_model.filename),
        ("CLIPLoader", "clip_name", profile.text_encoder.filename),
        ("CLIPLoader", "type", CLIP_TYPE),
        ("VAELoader", "vae_name", profile.vae.filename),
        ("KSamplerSelect", "sampler_name", profile.sampler),
        ("BasicScheduler", "scheduler", profile.scheduler),
    )
    for kind, name, expected in checks:
        if kind in object_info and expected not in _input_options(object_info, kind, name):
            problems.append(f"ComfyUI does not list '{expected}' for {kind}.{name}")
    return tuple(problems)


def check_klein_comfy_installation(
    profile: KleinComfyProfile,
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


__all__ = [
    "KLEIN_COMFY_T2I",
    "KLEIN_COMFY_T2I_LORA",
    "KLEIN_COMFY_T2I_NAG",
    "LORA_NODE_CLASSES",
    "NAG_NODE_CLASSES",
    "SAVE_NODE_ID",
    "T2I_NODE_CLASSES",
    "KleinComfyGraph",
    "build_t2i_graph",
    "canonical_sha256",
    "check_klein_comfy_installation",
    "graph_for_klein_comfy_profile",
    "probe_klein_comfy_graph",
    "template_sha256",
]
