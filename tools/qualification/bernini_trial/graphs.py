"""The two Bernini-R API graphs (rv2v repair and r2v new clip), rebuilt from ComfyUI's own template (pure; no I/O).

Both are the template's turbo path: high-noise and low-noise models with the speed LoRA (3 and 1.5), six steps split at 3,
``res_multistep``, CFG 1, the Chinese negative. rv2v connects ``source_video``; r2v leaves it open. The one reference picture is
wired as ``reference_images.reference_image_0``. Not a product workflow.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from tools.qualification.bernini_trial import plan as plan_mod
from tools.qualification.qwen_edit_graph import graph_digest

Graph = dict[str, dict[str, Any]]

__all__ = ["Graph", "build_graph", "graph_digest", "graph_problems", "input_names", "loaded_files"]

CLASSES = (
    "CLIPLoader",
    "VAELoader",
    "UNETLoader",
    "LoraLoaderModelOnly",
    "CLIPTextEncode",
    "LoadImage",
    "LoadVideo",
    "GetVideoComponents",
    "BerniniConditioning",
    "BasicScheduler",
    "SplitSigmas",
    "KSamplerSelect",
    "SamplerCustom",
    "VAEDecode",
    "CreateVideo",
    "SaveVideo",
)
REFERENCE_SLOT = "reference_images.reference_image_0"


def _link(node: str, index: int = 0) -> list[Any]:
    return [node, index]


def input_names(clip: plan_mod.Clip) -> dict[str, str]:
    """The names the uploaded input files get in ComfyUI's input folder (the picture, and the source clip for rv2v)."""

    names = {"picture": f"bernini_trial_{clip.case}_picture.png"}
    if clip.task == "rv2v":
        names["source"] = f"bernini_trial_{clip.case}_drifted.mp4"
    return names


def build_graph(plan: Mapping[str, Any], clip: plan_mod.Clip) -> Graph:
    recipe, models = plan["recipe"], plan["models"]
    names = input_names(clip)
    width, height = int(plan["size"][0]), int(plan["size"][1])
    prompt = plan_mod.prompt_for(plan, clip)
    lora = models["lora"]["filename"]
    conditioning: dict[str, Any] = {
        "positive": _link("7"),
        "negative": _link("8"),
        "vae": _link("2"),
        "width": width,
        "height": height,
        "length": int(clip.frames),
        "batch_size": int(recipe["batch_size"]),
        "ref_max_size": int(recipe["ref_max_size"]),
        REFERENCE_SLOT: _link("9"),
    }
    graph: Graph = {
        "1": {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": models["text_encoder"]["filename"],
                "type": recipe["clip_type"],
                "device": "default",
            },
        },
        "2": {"class_type": "VAELoader", "inputs": {"vae_name": models["vae"]["filename"]}},
        "3": {
            "class_type": "UNETLoader",
            "inputs": {"unet_name": models["high_noise"]["filename"], "weight_dtype": "default"},
        },
        "4": {
            "class_type": "UNETLoader",
            "inputs": {"unet_name": models["low_noise"]["filename"], "weight_dtype": "default"},
        },
        "5": {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {
                "model": _link("3"),
                "lora_name": lora,
                "strength_model": float(recipe["lora_strength_high"]),
            },
        },
        "6": {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {
                "model": _link("4"),
                "lora_name": lora,
                "strength_model": float(recipe["lora_strength_low"]),
            },
        },
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": _link("1")}},
        "8": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": recipe["negative"], "clip": _link("1")},
        },
        "9": {"class_type": "LoadImage", "inputs": {"image": names["picture"]}},
        "13": {
            "class_type": "BasicScheduler",
            "inputs": {
                "model": _link("4"),
                "scheduler": recipe["scheduler"],
                "steps": int(recipe["steps"]),
                "denoise": 1.0,
            },
        },
        "14": {
            "class_type": "SplitSigmas",
            "inputs": {"sigmas": _link("13"), "step": int(recipe["split_step"])},
        },
        "15": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": recipe["sampler"]}},
        "16": {
            "class_type": "SamplerCustom",
            "inputs": {
                "model": _link("5"),
                "add_noise": True,
                "noise_seed": int(clip.seed),
                "cfg": float(recipe["cfg"]),
                "positive": _link("12", 0),
                "negative": _link("12", 1),
                "sampler": _link("15"),
                "sigmas": _link("14", 0),
                "latent_image": _link("12", 2),
            },
        },
        "17": {
            "class_type": "SamplerCustom",
            "inputs": {
                "model": _link("6"),
                "add_noise": bool(recipe["low_pass"]["add_noise"]),
                "noise_seed": int(recipe["low_pass"]["noise_seed"]),
                "cfg": float(recipe["cfg"]),
                "positive": _link("12", 0),
                "negative": _link("12", 1),
                "sampler": _link("15"),
                "sigmas": _link("14", 1),
                "latent_image": _link("16", 0),
            },
        },
        "18": {
            "class_type": "VAEDecode",
            "inputs": {"samples": _link("17", 0), "vae": _link("2")},
        },
        "19": {
            "class_type": "CreateVideo",
            "inputs": {"images": _link("18"), "fps": float(plan["fps"])},
        },
        "20": {
            "class_type": "SaveVideo",
            "inputs": {
                "video": _link("19"),
                "filename_prefix": f"video/bernini_trial_{clip.clip_id}",
                "format": "auto",
                "codec": "auto",
            },
        },
    }
    if clip.task == "rv2v":
        graph["10"] = {"class_type": "LoadVideo", "inputs": {"file": names["source"]}}
        graph["11"] = {"class_type": "GetVideoComponents", "inputs": {"video": _link("10")}}
        conditioning["source_video"] = _link("11", 0)
    graph["12"] = {"class_type": "BerniniConditioning", "inputs": conditioning}
    return graph


def loaded_files(graph: Mapping[str, Any]) -> dict[str, list[str]]:
    """Model files the graph loads, by ComfyUI model folder."""

    out: dict[str, list[str]] = {
        "diffusion_models": [],
        "loras": [],
        "text_encoders": [],
        "vae": [],
    }
    for node in graph.values():
        cls, inputs = node["class_type"], node["inputs"]
        if cls == "UNETLoader":
            out["diffusion_models"].append(inputs["unet_name"])
        elif cls == "LoraLoaderModelOnly":
            out["loras"].append(inputs["lora_name"])
        elif cls == "CLIPLoader":
            out["text_encoders"].append(inputs["clip_name"])
        elif cls == "VAELoader":
            out["vae"].append(inputs["vae_name"])
    return {key: sorted(set(value)) for key, value in out.items() if value}


def _combo_options(spec: Any) -> list[str] | None:
    """The option list of a ComfyUI combo input spec (old ``[[...], {}]`` or new ``["COMBO", {"options": [...]}]``)."""

    if not isinstance(spec, list) or not spec:
        return None
    head = spec[0]
    if isinstance(head, list):
        return [str(item) for item in head]
    if head == "COMBO" and len(spec) > 1 and isinstance(spec[1], Mapping):
        options = spec[1].get("options")
        if isinstance(options, list):
            return [str(item) for item in options]
    return None


UPLOADED_INPUTS = frozenset({("LoadImage", "image"), ("LoadVideo", "file")})


def graph_problems(graph: Mapping[str, Any], object_info: Mapping[str, Any]) -> list[str]:
    """Fail-closed check against a live ``/object_info``: every class exists, every combo value is listed.

    The autogrow reference slot is not a top-level input of the class, so it is left to the server's own validation.
    """

    problems: list[str] = []
    for node_id, node in sorted(graph.items()):
        cls = node["class_type"]
        info = object_info.get(cls)
        if info is None:
            problems.append(f"node {node_id}: class {cls} is not defined by this ComfyUI")
            continue
        specs: dict[str, Any] = {}
        for group in ("required", "optional"):
            specs.update((info.get("input") or {}).get(group) or {})
        for name, value in node["inputs"].items():
            if isinstance(value, list) or name == REFERENCE_SLOT:
                continue
            if (cls, name) in UPLOADED_INPUTS:
                continue  # the harness uploads these itself, so they are not listed yet
            if name not in specs:
                problems.append(f"node {node_id} ({cls}): unknown input {name}")
                continue
            options = _combo_options(specs[name])
            if options is not None and str(value) not in options:
                problems.append(f"node {node_id} ({cls}): {name}={value!r} is not in its list")
    return problems
