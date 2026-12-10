"""The stage I ComfyUI graphs: Q1 and Q2 (Qwen-Image-Edit-2511 with the Lightning LoRA) and K2 (Klein with two reference pictures).

Pure: no I/O and no network. The Qwen graph is the shared builder ``tools/qualification/qwen_edit_graph.py``; the Klein graph
follows the PR-IMG-115 Klein edit graph (``img_backend_qual_100.comfy_graphs._klein_graph``) with one ``ReferenceLatent`` per
picture, chained, so the pose picture reaches the model as a second reference. Neither graph is a product workflow.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from tools.qualification import qwen_edit_graph
from tools.qualification.ident_screen import plan as plan_mod
from tools.qualification.img_backend_qual_100 import comfy_graphs

Graph = dict[str, dict[str, Any]]

#: The core node classes the Klein graph uses (the Qwen graph's are ``qwen_edit_graph.CORE_CLASSES``).
KLEIN_CLASSES = (
    "UNETLoader",
    "CLIPLoader",
    "VAELoader",
    "CLIPTextEncode",
    "LoadImage",
    "VAEEncode",
    "ReferenceLatent",
    "BasicGuider",
    "KSamplerSelect",
    "BasicScheduler",
    "RandomNoise",
    "EmptyFlux2LatentImage",
    "SamplerCustomAdvanced",
    "VAEDecode",
    "SaveImage",
)
graph_digest = qwen_edit_graph.graph_digest
loaded_files = qwen_edit_graph.loaded_files


def _link(node: str, index: int = 0) -> list[Any]:
    return [node, index]


def _filename(plan: Mapping[str, Any], key: str) -> str:
    return str(plan["models"][key]["filename"])


def prefix_for(job: plan_mod.Job) -> str:
    return job.job_id


def build_klein_graph(
    *,
    unet: str,
    clip: str,
    vae: str,
    images: list[str],
    prompt: str,
    seed: int,
    width: int,
    height: int,
    prefix: str,
    steps: int = 4,
    sampler: str = "euler",
    scheduler: str = "simple",
) -> Graph:
    """Klein 4B edit: the prompt conditioning is passed through one ``ReferenceLatent`` per picture, the first picture first."""

    if not images:
        raise ValueError("the Klein graph needs at least one picture")
    graph: Graph = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": unet, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip, "type": "flux2"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": vae}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": _link("2")}},
    }
    conditioning = _link("4")
    for index, name in enumerate(images):
        load, encode, ref = str(10 + index), str(20 + index), str(30 + index)
        graph[load] = {"class_type": "LoadImage", "inputs": {"image": name}}
        graph[encode] = {
            "class_type": "VAEEncode",
            "inputs": {"pixels": _link(load), "vae": _link("3")},
        }
        graph[ref] = {
            "class_type": "ReferenceLatent",
            "inputs": {"conditioning": conditioning, "latent": _link(encode)},
        }
        conditioning = _link(ref)
    graph["40"] = {
        "class_type": "BasicGuider",
        "inputs": {"model": _link("1"), "conditioning": conditioning},
    }
    graph["41"] = {"class_type": "KSamplerSelect", "inputs": {"sampler_name": sampler}}
    graph["42"] = {
        "class_type": "BasicScheduler",
        "inputs": {
            "model": _link("1"),
            "scheduler": scheduler,
            "steps": int(steps),
            "denoise": 1.0,
        },
    }
    graph["43"] = {"class_type": "RandomNoise", "inputs": {"noise_seed": int(seed)}}
    graph["44"] = {
        "class_type": "EmptyFlux2LatentImage",
        "inputs": {"width": int(width), "height": int(height), "batch_size": 1},
    }
    graph["45"] = {
        "class_type": "SamplerCustomAdvanced",
        "inputs": {
            "noise": _link("43"),
            "guider": _link("40"),
            "sampler": _link("41"),
            "sigmas": _link("42"),
            "latent_image": _link("44"),
        },
    }
    graph["46"] = {
        "class_type": "VAEDecode",
        "inputs": {"samples": _link("45", 0), "vae": _link("3")},
    }
    graph["47"] = {
        "class_type": "SaveImage",
        "inputs": {"images": _link("46"), "filename_prefix": prefix},
    }
    return graph


def build_graph(plan: Mapping[str, Any], job: plan_mod.Job) -> Graph:
    """The graph for one job: the arm's family, models, recipe and prompt from the plan, the job's seed, pictures by input name."""

    spec = plan["arms"][job.arm]
    recipe = plan["recipe"]
    width, height = int(recipe["width"]), int(recipe["height"])
    images = plan_mod.input_names(plan, job)
    prompt = plan_mod.prompt_for(plan, job)
    prefix = prefix_for(job)
    if spec["family"] == "qwen":
        q = recipe["qwen"]
        return qwen_edit_graph.build_qwen_edit_graph(
            unet=_filename(plan, "qwen_unet"),
            clip=_filename(plan, "qwen_text_encoder"),
            vae=_filename(plan, "qwen_vae"),
            lora=_filename(plan, "qwen_lora"),
            images=images,
            prompt=prompt,
            seed=job.seed,
            width=width,
            height=height,
            prefix=prefix,
            steps=int(q["steps"]),
            cfg=float(q["cfg"]),
            sampler=str(q["sampler"]),
            scheduler=str(q["scheduler"]),
            shift=float(q["shift"]),
            cfg_norm=float(q["cfg_norm"]),
            lora_strength=float(q["lora_strength"]),
            negative=str(q["negative"]),
            latent=str(q["latent"]),
        )
    if spec["family"] == "klein":
        k = recipe["klein"]
        return build_klein_graph(
            unet=_filename(plan, "klein_unet"),
            clip=_filename(plan, "klein_text_encoder"),
            vae=_filename(plan, "klein_vae"),
            images=images,
            prompt=prompt,
            seed=job.seed,
            width=width,
            height=height,
            prefix=prefix,
            steps=int(k["steps"]),
            sampler=str(k["sampler"]),
            scheduler=str(k["scheduler"]),
        )
    raise ValueError(f"arm {job.arm} has no graph family {spec['family']!r}")


def classes_of(graph: Mapping[str, Any]) -> set[str]:
    return {str(node["class_type"]) for node in graph.values()}


def classes_missing(graph: Graph, node_ids: set[str]) -> list[str]:
    """Node classes the graph uses that the ComfyUI source does not define (``node_ids`` from ``scan_source_node_ids``)."""

    return comfy_graphs.validate_graph_classes(graph, node_ids)


def graph_problems(graph: Graph, object_info: Mapping[str, Any]) -> list[str]:
    """The fail-closed check against a live ``/object_info`` (classes, inputs, model files the runtime lists)."""

    return comfy_graphs.validate_graph(graph, object_info)


def arm_graph_digests(plan: Mapping[str, Any]) -> dict[str, str]:
    """``job_id -> graph digest`` of every job (the plan pins them so a changed prompt, seed or model is visible)."""

    return {job.job_id: graph_digest(build_graph(plan, job)) for job in plan_mod.all_jobs(plan)}
