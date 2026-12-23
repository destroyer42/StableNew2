"""The ComfyUI graphs of the four tests. Inside a test the arms differ only in the thing under test.

The Qwen graphs are the app's own frozen ones; the Wan graph is the app's plain A14B 2+2 step template as the camera-control
harness compiles it (never the three-stage schedule). The app has no ComfyUI graph for Z-Image, so that one is written here
with the app's recipe (Euler, Beta, shift 9, CFG 1) and the 8 steps the control file was made for.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from src.image_backends.comfy_image_graphs import SAVE_NODE_ID, graph_for_profile
from src.image_backends.comfy_qwen_image_profile import (
    LATEST_QWEN_IMAGE_20B_FP8_PROFILE,
    QWEN_IMAGE_21_PROFILE_V3,
)
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_V1
from src.video.video_backend_types import VideoExecutionRequest
from src.video.workflow_compiler import WorkflowCompiler
from tools.qualification.bernini_trial.graphs import loaded_files
from tools.qualification.model_sets_4 import plan as plan_mod
from tools.qualification.wan_move.plan import a14b_spec

Graph = dict[str, dict[str, Any]]
QWEN_20B_FILE = "qwenImage_qwenImageFp8E4m3fn.safetensors"
QWEN_20B_VAE = "qwenImage_qwenImageVAE.safetensors"
#: The LoRA page's settings, stated there for V1.0 of the same LoRA (it gives none of its own for V2.0).
LIGHTNING = {"steps": 8, "cfg": 1.0, "shift": 3.0, "strength": 1.0}
CONTROL_STEPS = 8
FIXED_SAVE = "fixed_save"
PREFIX = "model_sets_4"


def _lora(model: list[Any], name: str, strength: float = 1.0) -> dict[str, Any]:
    return {
        "class_type": "LoraLoaderModelOnly",
        "inputs": {"model": model, "lora_name": name, "strength_model": strength},
    }


def vae_graph(case: Mapping[str, Any], job: plan_mod.Job) -> Graph:
    """One sampler; its latent goes to the normal VAE and to the texture-fix VAE."""

    width, height = case["size"]
    graph = graph_for_profile(QWEN_IMAGE_21_PROFILE_V3).build(
        prompt=case["prompt"], seed=job.seed, width=width, height=height, filename_prefix=PREFIX
    )
    samples = graph["8"]["inputs"]["samples"]
    graph["fixed_vae"] = {
        "class_type": "VAELoader",
        "inputs": {"vae_name": plan_mod.TEXTURE_VAE},
    }
    graph["fixed_decode"] = {
        "class_type": "VAEDecode",
        "inputs": {"samples": samples, "vae": ["fixed_vae", 0]},
    }
    graph[FIXED_SAVE] = {
        "class_type": "SaveImage",
        "inputs": {"images": ["fixed_decode", 0], "filename_prefix": PREFIX},
    }
    return graph


def lightning_graph(case: Mapping[str, Any], job: plan_mod.Job) -> Graph:
    width, height = case["size"]
    graph = graph_for_profile(LATEST_QWEN_IMAGE_20B_FP8_PROFILE).build(
        prompt=case["prompt"],
        seed=job.seed,
        width=width,
        height=height,
        filename_prefix=PREFIX,
        diffusion_model=QWEN_20B_FILE,
        vae=QWEN_20B_VAE,
    )
    if job.arm == plan_mod.LIGHT8:
        graph["lightning"] = _lora(["1", 0], plan_mod.LIGHTNING_LORA, LIGHTNING["strength"])
        graph["2"]["inputs"].update(model=["lightning", 0], shift=LIGHTNING["shift"])
        graph["7"]["inputs"].update(steps=LIGHTNING["steps"], cfg=LIGHTNING["cfg"])
    return graph


def control_graph(case: Mapping[str, Any], job: plan_mod.Job) -> Graph:
    recipe = ZIMAGE_PROFILE_V1
    width, height = case["size"]
    graph: Graph = {
        "model": {
            "class_type": "UNETLoader",
            "inputs": {"unet_name": recipe.transformer.filename, "weight_dtype": "default"},
        },
        "shift": {
            "class_type": "ModelSamplingAuraFlow",
            "inputs": {"model": ["model", 0], "shift": recipe.distilled_cfg_scale},
        },
        "clip": {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": recipe.text_encoder.filename,
                "type": "lumina2",
                "device": "default",
            },
        },
        "vae": {"class_type": "VAELoader", "inputs": {"vae_name": recipe.vae.filename}},
        "positive": {
            "class_type": "CLIPTextEncode",
            "inputs": {"clip": ["clip", 0], "text": case["prompt"]},
        },
        "negative": {
            "class_type": "ConditioningZeroOut",
            "inputs": {"conditioning": ["positive", 0]},
        },
        "latent": {
            "class_type": "EmptySD3LatentImage",
            "inputs": {"width": width, "height": height, "batch_size": 1},
        },
        "sampler": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["shift", 0],
                "positive": ["positive", 0],
                "negative": ["negative", 0],
                "latent_image": ["latent", 0],
                "seed": job.seed,
                "steps": CONTROL_STEPS,
                "cfg": recipe.cfg_scale,
                "sampler_name": "euler",
                "scheduler": "beta",
                "denoise": 1.0,
            },
        },
        "decode": {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["sampler", 0], "vae": ["vae", 0]},
        },
        "save": {
            "class_type": "SaveImage",
            "inputs": {"images": ["decode", 0], "filename_prefix": PREFIX},
        },
    }
    if job.arm != plan_mod.NO_CONTROL:
        graph["pose"] = {
            "class_type": "LoadImage",
            "inputs": {"image": plan_mod.input_name(case)},
        }
        graph["patch"] = {
            "class_type": "ModelPatchLoader",
            "inputs": {"name": plan_mod.CONTROL_PATCH},
        }
        graph["control"] = {
            "class_type": "ZImageFunControlnet",
            "inputs": {
                "model": ["shift", 0],
                "model_patch": ["patch", 0],
                "vae": ["vae", 0],
                "strength": job.strength,
                "image": ["pose", 0],
            },
        }
        graph["sampler"]["inputs"]["model"] = ["control", 0]
    return graph


def orbit_graph(plan: Mapping[str, Any], case: Mapping[str, Any], job: plan_mod.Job) -> Graph:
    width, height = case["size"]
    spec = a14b_spec()
    request = VideoExecutionRequest(
        backend_id=spec.backend_id,
        stage_name="video_workflow",
        stage_config={
            "seed": job.seed,
            "frame_count": plan["frames"],
            "source_preparation": {"target_dimensions": {"width": width, "height": height}},
        },
        output_dir=Path(PREFIX),
        input_image_path=Path(plan_mod.input_name(case)),
        prompt=case["prompt"],
        negative_prompt=spec.backend_defaults["default_negative_prompt"],
        job_id=PREFIX,
        workflow_id=spec.workflow_id,
        workflow_version=spec.workflow_version,
        workflow_inputs={},
    )
    compiled = WorkflowCompiler().compile(spec, request).backend_payload["prompt"]
    graph: Graph = {
        key: {"class_type": node["class_type"], "inputs": dict(node["inputs"])}
        for key, node in compiled.items()
    }
    samplers = [n for n in graph.values() if n["class_type"] == "KSamplerAdvanced"]
    if len(samplers) != 2:
        raise ValueError(f"the plain graph has {len(samplers)} sampler passes, not two")
    if job.arm == plan_mod.WITH_ORBIT:
        for expert, name in plan_mod.ORBIT_LORAS.items():
            loader = next(
                key
                for key, node in graph.items()
                if node["class_type"] == "UNETLoader"
                and f"{expert}_noise" in node["inputs"]["unet_name"]
            )
            user = next(
                node for node in graph.values() if node["inputs"].get("model") == [loader, 0]
            )
            graph[f"orbit_{expert}"] = _lora([loader, 0], name)
            user["inputs"]["model"] = [f"orbit_{expert}", 0]
    return graph


def build_graph(plan: Mapping[str, Any], job: plan_mod.Job) -> Graph:
    case = plan_mod.case_of(plan, job.case)
    if plan["test"] == plan_mod.VAE:
        return vae_graph(case, job)
    if plan["test"] == plan_mod.LIGHTNING:
        return lightning_graph(case, job)
    if plan["test"] == plan_mod.CONTROL:
        return control_graph(case, job)
    return orbit_graph(plan, case, job)


def save_nodes(plan: Mapping[str, Any], graph: Mapping[str, Any]) -> dict[str, str]:
    """Result arm -> the node that saves it (the VAE test only); the other tests have one save node."""

    if plan["test"] == plan_mod.VAE:
        return {plan_mod.STOCK: SAVE_NODE_ID, plan_mod.FIXED: FIXED_SAVE}
    found = [key for key, node in graph.items() if node["class_type"] == "SaveImage"]
    if len(found) != 1:
        raise ValueError(f"the graph has {len(found)} save nodes, not one")
    return {"": found[0]}


def missing_files(graph: Mapping[str, Any], folders: Mapping[str, list[Path]]) -> list[str]:
    """Model files the graph loads that are in none of ComfyUI's search folders (file check only)."""

    wanted = loaded_files(graph)
    return sorted(
        f"missing model file: {kind}/{name}"
        for kind, names in wanted.items()
        for name in names
        if not any((folder / name).is_file() for folder in folders.get(kind, []))
    )
