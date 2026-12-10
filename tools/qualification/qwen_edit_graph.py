"""The Qwen-Image-Edit-2511 ComfyUI API-format graph, shared by the qualification harnesses (pure; no I/O, no network).

One graph and one digest rule for every package that edits a picture with 2511: IDENT-SCREEN (``tools/qualification/ident_screen``)
builds it today and MODEL-EDIT-800 imports it (design ``docs/work_packages/IDENT-SCREEN_qwen_klein_identity_screen.md`` section 5,
owner decision OD-ID5). It is the core ComfyUI blueprint ``Image Edit (Qwen 2511)`` of the managed install (EDIT-CAM section 2.3)
with the Lightning step LoRA laid on the model, and it uses core nodes only. It is not a product workflow and is not registered
in the workflow catalog.

Wiring: ``UNETLoader -> LoraLoaderModelOnly -> ModelSamplingAuraFlow -> CFGNorm`` is the model; ``TextEncodeQwenImageEditPlus``
takes the instruction and up to three pictures (the node itself rescales them to about one megapixel for the vision and the
reference-latent paths) for the positive and, with an empty instruction, the negative; ``KSampler`` runs from an
``EmptySD3LatentImage`` of the requested size (``latent="empty"``, the picture size is then the plan's size) or from the first
picture encoded after ``FluxKontextImageScale`` (``latent="reference"``, the blueprint's own wiring, whose size is the scaler's
preferred size).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

Graph = dict[str, dict[str, Any]]

#: The core node classes the graph uses (a test pins them against the managed install's source when it is present).
CORE_CLASSES = (
    "UNETLoader",
    "LoraLoaderModelOnly",
    "ModelSamplingAuraFlow",
    "CFGNorm",
    "CLIPLoader",
    "VAELoader",
    "LoadImage",
    "FluxKontextImageScale",
    "TextEncodeQwenImageEditPlus",
    "EmptySD3LatentImage",
    "VAEEncode",
    "KSampler",
    "VAEDecode",
    "SaveImage",
)
MAX_IMAGES = 3
LATENT_MODES = ("empty", "reference")


def _link(node: str, index: int = 0) -> list[Any]:
    return [node, index]


def build_qwen_edit_graph(
    *,
    unet: str,
    clip: str,
    vae: str,
    lora: str | None,
    images: Sequence[str],
    prompt: str,
    seed: int,
    width: int,
    height: int,
    prefix: str,
    steps: int = 4,
    cfg: float = 1.0,
    sampler: str = "euler",
    scheduler: str = "simple",
    shift: float = 3.1,
    cfg_norm: float = 1.0,
    lora_strength: float = 1.0,
    negative: str = "",
    latent: str = "empty",
) -> Graph:
    """The 2511 edit graph for one picture. ``images`` are the names ``LoadImage`` finds in its input folder (1 to 3)."""

    if not 1 <= len(images) <= MAX_IMAGES:
        raise ValueError(f"2511 takes 1 to {MAX_IMAGES} pictures, got {len(images)}")
    if latent not in LATENT_MODES:
        raise ValueError(f"latent must be one of {LATENT_MODES}")
    graph: Graph = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": unet, "weight_dtype": "default"}},
        "4": {
            "class_type": "CLIPLoader",
            "inputs": {"clip_name": clip, "type": "qwen_image", "device": "default"},
        },
        "5": {"class_type": "VAELoader", "inputs": {"vae_name": vae}},
    }
    model = _link("1")
    if lora:
        graph["2"] = {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {"model": model, "lora_name": lora, "strength_model": float(lora_strength)},
        }
        model = _link("2")
    graph["3"] = {
        "class_type": "ModelSamplingAuraFlow",
        "inputs": {"model": model, "shift": float(shift)},
    }
    graph["6"] = {
        "class_type": "CFGNorm",
        "inputs": {"model": _link("3"), "strength": float(cfg_norm)},
    }

    loaded: list[str] = []
    for index, name in enumerate(images):
        node = str(10 + index)
        graph[node] = {"class_type": "LoadImage", "inputs": {"image": name}}
        loaded.append(node)

    def encode(text: str) -> dict[str, Any]:
        inputs: dict[str, Any] = {"clip": _link("4"), "prompt": text, "vae": _link("5")}
        for index, node in enumerate(loaded, start=1):
            inputs[f"image{index}"] = _link(node)
        return {"class_type": "TextEncodeQwenImageEditPlus", "inputs": inputs}

    graph["20"] = encode(prompt)
    graph["21"] = encode(negative)
    if latent == "reference":
        graph["22"] = {"class_type": "FluxKontextImageScale", "inputs": {"image": _link(loaded[0])}}
        graph["23"] = {
            "class_type": "VAEEncode",
            "inputs": {"pixels": _link("22"), "vae": _link("5")},
        }
    else:
        graph["23"] = {
            "class_type": "EmptySD3LatentImage",
            "inputs": {"width": int(width), "height": int(height), "batch_size": 1},
        }
    graph["30"] = {
        "class_type": "KSampler",
        "inputs": {
            "model": _link("6"),
            "seed": int(seed),
            "steps": int(steps),
            "cfg": float(cfg),
            "sampler_name": sampler,
            "scheduler": scheduler,
            "positive": _link("20"),
            "negative": _link("21"),
            "latent_image": _link("23"),
            "denoise": 1.0,
        },
    }
    graph["31"] = {"class_type": "VAEDecode", "inputs": {"samples": _link("30"), "vae": _link("5")}}
    graph["32"] = {
        "class_type": "SaveImage",
        "inputs": {"images": _link("31"), "filename_prefix": prefix},
    }
    return graph


def graph_digest(graph: Mapping[str, Any]) -> str:
    """SHA-256 of the graph's canonical JSON: the one digest rule for every edit graph of the qualification tools."""

    text = json.dumps(graph, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def loaded_files(graph: Mapping[str, Any]) -> dict[str, list[str]]:
    """The model files the graph loads, by the ComfyUI model folder that must hold them (pictures are not listed)."""

    keys = {
        "UNETLoader": ("unet_name", "diffusion_models"),
        "LoraLoaderModelOnly": ("lora_name", "loras"),
        "CLIPLoader": ("clip_name", "text_encoders"),
        "VAELoader": ("vae_name", "vae"),
    }
    found: dict[str, list[str]] = {}
    for node in graph.values():
        spec = keys.get(node["class_type"])
        if spec:
            found.setdefault(spec[1], []).append(str(node["inputs"][spec[0]]))
    return found
