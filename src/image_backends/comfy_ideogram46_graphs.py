"""IMG-IDEOGRAM46: the frozen Ideogram 4.6 Comfy graphs, the caption step and the install check (pure; no Comfy import).

Three API-format Comfy prompts, each one immutable version: ``t2i`` (the picture), ``edit`` (one existing picture changed
by an instruction) and ``magic`` (the 4.6 prompt writer, a separate request before the picture). Only typed slots are substituted (caption or prompt, seed, width, height, the output
filename prefix); every node, link and other value is fixed. Any change is a new version; ``template_sha256`` pins each.
The node values are the working graphs of the 2026-12-20 GPU trial (no negative prompt, no CFG).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.image_backends.comfy_ideogram46_profile import (
    IDEOGRAM46_PROFILE_V1,
    IDEOGRAM46_PROFILE_V2,
    IDEOGRAM46_PROFILE_V3,
    Ideogram46Plan,
    Ideogram46Profile,
    Ideogram46ProfileError,
)
from src.image_backends.comfy_image_readiness import (
    ComfyInstallationStatus,
    ModelFolders,
    _check_asset,
    _input_options,
    _sha256,
    comfy_model_folders,
    listed_option,
)

#: The node whose ``images`` output is the job's one picture (shared with the other Comfy image graphs).
SAVE_NODE_ID = "9"
#: The node whose text output is the prompt writer's caption.
CAPTION_NODE_ID = "52"
#: The job's own LoRAs (model only) take node ids 20, 21, ... in the order the prompt names them.
LORA_NODE_CLASS = "LoraLoaderModelOnly"
LORA_NODE_START = 20
MAGIC_MAX_LENGTH = 2048
MAGIC_TEMPERATURE = 0.7
MAGIC_TOP_K = 20
MAGIC_TOP_P = 0.8
MAGIC_STRENGTH_MODEL = 0
MAGIC_STRENGTH_CLIP = 1
T2I_NODE_CLASSES: tuple[str, ...] = (
    "UNETLoader",
    "CLIPLoader",
    "VAELoader",
    "KSamplerSelect",
    "RandomNoise",
    "CLIPTextEncode",
    "BasicGuider",
    "Ideogram4Scheduler",
    "EmptyFlux2LatentImage",
    "SamplerCustomAdvanced",
    "VAEDecode",
    "SaveImage",
)
#: Optional: older ComfyUI versions do not have it. The edit then runs without it, and its record says so.
SNAPBACK_NODE_CLASS = "Ideogram46Snapback"
EDIT_NODE_CLASSES: tuple[str, ...] = (
    *(kind for kind in T2I_NODE_CLASSES if kind != "EmptyFlux2LatentImage"),
    "LoadImage",
    "ResizeImageMaskNode",
    "ReferenceMultiLatent",
    "GetImageSize",
)
MAGIC_NODE_CLASSES: tuple[str, ...] = (
    "UNETLoader",
    "CLIPLoader",
    "LoraLoader",
    "Ideogram46MagicPrompt",
    "PreviewAny",
)


def _n(kind: str, **inputs: Any) -> dict[str, Any]:
    return {"class_type": kind, "inputs": inputs}


def _loaders(profile: Ideogram46Profile) -> dict[str, dict[str, Any]]:
    return {
        "1": _n("UNETLoader", unet_name=profile.diffusion_model.filename, weight_dtype="default"),
        "2": _n(
            "CLIPLoader",
            clip_name=profile.text_encoder.filename,
            type="ideogram4",
            device="default",
        ),
    }


def build_t2i_graph(
    profile: Ideogram46Profile,
    *,
    caption: str,
    width: int,
    height: int,
    seed: int,
    filename_prefix: str,
    loras: Sequence[tuple[str, float]] = (),
) -> dict[str, dict[str, Any]]:
    """The picture graph: the caption goes to the text encoder as it is (no negative branch, no CFG).

    ``loras`` (ComfyUI's file name, weight) are chained between the model loader and the guider; without one the graph is
    byte for byte the one without the slot.
    """

    if len(loras) > profile.max_loras:
        raise Ideogram46ProfileError(
            f"{profile.display_name} v{profile.version} takes at most {profile.max_loras} LoRAs"
        )
    nodes = _loaders(profile)
    model = "1"
    for index, (name, weight) in enumerate(loras):
        node_id = str(LORA_NODE_START + index)
        nodes[node_id] = _n(
            LORA_NODE_CLASS, model=[model, 0], lora_name=name, strength_model=weight
        )
        model = node_id
    nodes["3"] = _n("VAELoader", vae_name=profile.vae.filename)
    nodes["5"] = _n("CLIPTextEncode", text=caption, clip=["2", 0])
    nodes["6"] = _n("BasicGuider", model=[model, 0], conditioning=["5", 0])
    nodes["7"] = _n("KSamplerSelect", sampler_name=profile.sampler)
    nodes["8"] = _n("RandomNoise", noise_seed=seed)
    nodes["10"] = _n(
        "Ideogram4Scheduler",
        steps=profile.steps,
        width=width,
        height=height,
        mu=1.25,
        std=2.25,
        alpha=0.25,
    )
    nodes["11"] = _n("EmptyFlux2LatentImage", width=width, height=height, batch_size=1)
    nodes["12"] = _n(
        "SamplerCustomAdvanced",
        noise=["8", 0],
        guider=["6", 0],
        sampler=["7", 0],
        sigmas=["10", 0],
        latent_image=["11", 0],
    )
    nodes["13"] = _n("VAEDecode", samples=["12", 0], vae=["3", 0])
    nodes[SAVE_NODE_ID] = _n("SaveImage", images=["13", 0], filename_prefix=filename_prefix)
    return nodes


def build_edit_graph(
    profile: Ideogram46Profile,
    *,
    caption: str,
    image: str,
    seed: int,
    filename_prefix: str,
    snapback: bool,
) -> dict[str, dict[str, Any]]:
    """The trial's edit graph. ``image`` is the uploaded name of the picture to edit, which also sets the size.

    ``snapback`` puts back the pixels the edit did not change, from the picture before its resize to the 32-pixel grid.
    """

    if not profile.edits:
        raise Ideogram46ProfileError(f"{profile.display_name} v{profile.version} has no edit graph")
    nodes = _loaders(profile)
    nodes["3"] = _n("VAELoader", vae_name=profile.vae.filename)
    nodes["5"] = _n("CLIPTextEncode", text=caption, clip=["2", 0])
    nodes["14"] = _n("LoadImage", image=image)
    nodes["15"] = _n(
        "ResizeImageMaskNode",
        **{
            "input": ["14", 0],
            "resize_type": "stretch to multiple",
            "resize_type.multiple": 32,
            "scale_method": "lanczos",
        },
    )
    nodes["16"] = _n(
        "ReferenceMultiLatent",
        **{
            "positive": ["5", 0],
            "vae": ["3", 0],
            "resolution": "keep resolution",
            "images.image0": ["15", 0],
        },
    )
    nodes["17"] = _n("GetImageSize", image=["15", 0])
    nodes["6"] = _n("BasicGuider", model=["1", 0], conditioning=["16", 0])
    nodes["7"] = _n("KSamplerSelect", sampler_name=profile.sampler)
    nodes["8"] = _n("RandomNoise", noise_seed=seed)
    nodes["10"] = _n(
        "Ideogram4Scheduler",
        steps=profile.steps,
        width=["17", 0],
        height=["17", 1],
        mu=1.25,
        std=2.25,
        alpha=0.25,
    )
    nodes["12"] = _n(
        "SamplerCustomAdvanced",
        noise=["8", 0],
        guider=["6", 0],
        sampler=["7", 0],
        sigmas=["10", 0],
        latent_image=["16", 2],
    )
    nodes["13"] = _n("VAEDecode", samples=["12", 0], vae=["3", 0])
    result = "13"
    if snapback:
        result = "18"
        nodes[result] = _n(
            SNAPBACK_NODE_CLASS,
            image=["13", 0],
            reference=["14", 0],
            change_threshold=15.0,
            blur=8.0,
            feather=60.0,
            shade_match=True,
        )
    nodes[SAVE_NODE_ID] = _n("SaveImage", images=[result, 0], filename_prefix=filename_prefix)
    return nodes


def build_magic_graph(
    profile: Ideogram46Profile,
    *,
    prompt: str,
    width: int,
    height: int,
    seed: int,
    image: str | None = None,
) -> dict[str, dict[str, Any]]:
    """The prompt writer: the model's LoRA on the text encoder only (``strength_model`` 0, ``strength_clip`` 1).

    ``image`` is the uploaded picture to edit: the writer looks at it and writes an edit instruction instead.
    """

    nodes = _loaders(profile)
    nodes["4"] = _n(
        "LoraLoader",
        model=["1", 0],
        clip=["2", 0],
        lora_name=profile.magic_lora.filename,
        strength_model=MAGIC_STRENGTH_MODEL,
        strength_clip=MAGIC_STRENGTH_CLIP,
    )
    nodes["7"] = _n(
        "Ideogram46MagicPrompt",
        clip=["4", 1],
        prompt=prompt,
        width=width,
        height=height,
        seed=seed,
        max_length=MAGIC_MAX_LENGTH,
        temperature=MAGIC_TEMPERATURE,
        top_k=MAGIC_TOP_K,
        top_p=MAGIC_TOP_P,
    )
    if image is not None:
        nodes["14"] = _n("LoadImage", image=image)
        nodes["7"]["inputs"]["images.image1"] = ["14", 0]
    nodes[CAPTION_NODE_ID] = _n("PreviewAny", source=["7", 0])
    return nodes


def canonical_sha256(graph: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(graph, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class Ideogram46Graph:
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


def _template(profile: Ideogram46Profile) -> dict[str, Any]:
    return {
        "t2i": canonical_sha256(
            build_t2i_graph(
                profile,
                caption="",
                width=1024,
                height=1024,
                seed=0,
                filename_prefix="x",
                loras=(("<lora>", 1.0),) if profile.max_loras else (),
            )
        ),
        "magic": canonical_sha256(
            build_magic_graph(profile, prompt="", width=1024, height=1024, seed=0)
        ),
    }


def _edit_template(profile: Ideogram46Profile) -> dict[str, str]:
    """The edit's two hashes, with neutral slot values: its picture graph (with Snapback) and its prompt writer."""

    return {
        "edit": canonical_sha256(
            build_edit_graph(
                profile, caption="", image="x.png", seed=0, filename_prefix="x", snapback=True
            )
        ),
        "magic": canonical_sha256(
            build_magic_graph(profile, prompt="", width=1024, height=1024, seed=0, image="x.png")
        ),
    }


# Pinned as literals, not hashed at import: importing this module must not call sha256 (the asset registry's
# no-rehash tests count every sha256 call in the process). A test recomputes both with _template().
IDEOGRAM46_T2I = Ideogram46Graph(
    IDEOGRAM46_PROFILE_V1.graph_id,
    "1.0.0",
    T2I_NODE_CLASSES,
    "b9e4e089288c6b205b6cf6cfe2c676ef4b4302aa0e77aa18f5b4853ae36d7e92",
)
#: v1.1.0 is v1.0.0 with the LoRA slot; its hash is of the graph with one neutral LoRA.
IDEOGRAM46_T2I_LORA = Ideogram46Graph(
    IDEOGRAM46_PROFILE_V2.graph_id,
    "1.1.0",
    T2I_NODE_CLASSES,
    "3cd2cef65a70ec63f216354875bc9765f5587334ffe5599c5ccc4f2fb4cc42a9",
)
IDEOGRAM46_MAGIC = Ideogram46Graph(
    "ideogram_46_magic_prompt",
    "1.0.0",
    MAGIC_NODE_CLASSES,
    "3b6e91117a1da3ee06343f2f708b5e405006eab904620f72d97eea03b86a4fdc",
)


IDEOGRAM46_EDIT = Ideogram46Graph(
    IDEOGRAM46_PROFILE_V3.graph_id,
    "1.0.0",
    EDIT_NODE_CLASSES,
    "6aff4a9327fb5b2ad83375323e4f0f127bde7ea84e88bc5c530bfdd70dc6c416",
)
#: The same prompt writer, shown the picture to edit.
IDEOGRAM46_EDIT_MAGIC = Ideogram46Graph(
    "ideogram_46_edit_magic_prompt",
    "1.0.0",
    (*MAGIC_NODE_CLASSES, "LoadImage"),
    "4d570dd2c424b3a85cbda4c949ac483b75cbcf8c825eb530f3bd76c5802c7df2",
)


def graph_for_ideogram46_profile(profile: Ideogram46Profile) -> Ideogram46Graph:
    for graph in (IDEOGRAM46_T2I, IDEOGRAM46_T2I_LORA, IDEOGRAM46_EDIT):
        if (profile.graph_id, profile.graph_version) == (graph.graph_id, graph.version):
            return graph
    raise Ideogram46ProfileError(f"No frozen graph for {profile.display_name} v{profile.version}")


def listed_loras(
    files: Sequence[Mapping[str, Any]], object_info: Any
) -> tuple[list[str], list[tuple[str, float]]]:
    """Problems, and each LoRA file as (the spelling this ComfyUI lists, weight)."""

    problems: list[str] = []
    loras: list[tuple[str, float]] = []
    for item in files:
        name = str(item["comfy_name"])
        spelling = listed_option(object_info, LORA_NODE_CLASS, "lora_name", name)
        if spelling is None:
            problems.append(f"ComfyUI does not list the LoRA '{name}'")
        else:
            loras.append((spelling, float(item["weight"])))
    return problems, loras


def probe_ideogram46_graph(
    profile: Ideogram46Profile, graph: Ideogram46Graph, object_info: Any, *, magic: bool
) -> tuple[str, ...]:
    """Problems that stop the frozen graph(s) from running on this ComfyUI; empty when they can be queued."""

    if not isinstance(object_info, Mapping) or not object_info:
        return ("ComfyUI returned no node information",)
    needed = dict.fromkeys((*graph.required_node_classes, *(MAGIC_NODE_CLASSES if magic else ())))
    problems = [f"ComfyUI has no '{kind}' node" for kind in needed if kind not in object_info]
    checks: tuple[tuple[str, str, str], ...] = (
        ("UNETLoader", "unet_name", profile.diffusion_model.filename),
        ("CLIPLoader", "clip_name", profile.text_encoder.filename),
        ("CLIPLoader", "type", "ideogram4"),
        ("VAELoader", "vae_name", profile.vae.filename),
    )
    if magic:
        checks += (("LoraLoader", "lora_name", profile.magic_lora.filename),)
    for kind, name, expected in checks:
        if kind in object_info and expected not in _input_options(object_info, kind, name):
            problems.append(f"ComfyUI does not list '{expected}' for {kind}.{name}")
    return tuple(problems)


def caption_from_history(entry: Any) -> str:
    """The prompt writer's text from a finished prompt's history entry; raises when it is missing or empty."""

    outputs = entry.get("outputs") if isinstance(entry, Mapping) else None
    node = outputs.get(CAPTION_NODE_ID) if isinstance(outputs, Mapping) else None
    texts = node.get("text") if isinstance(node, Mapping) else None
    text = (
        str(texts[0]).strip()
        if isinstance(texts, Sequence) and texts and not isinstance(texts, str)
        else ""
    )
    if not text:
        raise Ideogram46ProfileError("The Ideogram 4.6 prompt writer returned no caption")
    return text


def check_ideogram46_installation(
    profile: Ideogram46Profile,
    *,
    folders: ModelFolders | None = None,
    include_caption: bool = True,
    verify_sha256: bool = False,
    hasher: Callable[[Path], str] = _sha256,
) -> ComfyInstallationStatus:
    """Check the pinned files in the configured Comfy model folders without loading weights. Never raises."""

    try:
        resolved = comfy_model_folders(("loras",)) if folders is None else folders
    except (OSError, ValueError) as exc:
        return ComfyInstallationStatus(False, (f"Local model identity cannot be verified: {exc}",))
    assets = (*profile.assets, *(profile.caption_assets if include_caption else ()))
    problems: list[str] = []
    paths: dict[str, str] = {}
    for asset in assets:
        path, asset_problems = _check_asset(asset, resolved, verify_sha256, hasher)
        problems.extend(asset_problems)
        if path is not None:
            paths[asset.filename] = path
    ready = not problems
    return ComfyInstallationStatus(
        ready, tuple(problems), paths, sha256_verified=ready and verify_sha256
    )


__all__ = [
    "CAPTION_NODE_ID",
    "EDIT_NODE_CLASSES",
    "IDEOGRAM46_EDIT",
    "IDEOGRAM46_EDIT_MAGIC",
    "IDEOGRAM46_MAGIC",
    "IDEOGRAM46_T2I",
    "IDEOGRAM46_T2I_LORA",
    "LORA_NODE_CLASS",
    "SAVE_NODE_ID",
    "SNAPBACK_NODE_CLASS",
    "Ideogram46Graph",
    "Ideogram46Plan",
    "build_edit_graph",
    "build_magic_graph",
    "build_t2i_graph",
    "canonical_sha256",
    "caption_from_history",
    "check_ideogram46_installation",
    "graph_for_ideogram46_profile",
    "listed_loras",
    "probe_ideogram46_graph",
]
