"""VARIATION-SEED-REST: the variation seed of the ComfyUI models other than SDXL (Klein, Z-Image, Qwen-Image).

One job's variation is read here once, frozen in its evidence, put into the finished prompt graph and written to the
manifest. The graph's own ``RandomNoise`` (or ``KSampler``) is swapped for the same step with StableNew's noise node,
so a job without a variation sends exactly the graph it always sent.
"""

from __future__ import annotations

import random
from collections.abc import Mapping
from typing import Any

from src.image_backends.seed_variation_settings import SUBSEED_KEYS, variation_problems

VARIATION_NOISE_NODE = "StableNewVariationNoise"
VARIATION_NOISE_FILE = "stablenew_seed_variation.py"
EVIDENCE_KEY = "seed_variation"
#: ``KSampler`` leaves out one step of the schedule for these; the split sampler does not.
_NOT_SPLIT = frozenset({"dpm_2", "dpm_2_ancestral", "uni_pc", "uni_pc_bh2"})


class SeedVariationError(ValueError):
    """The job's variation seed cannot be applied; the message says why."""


def seed_variation_of(request: Any, rng: Any = None) -> dict[str, Any]:
    """``{"seed_variation": {...}}`` for the job's evidence, or ``{}`` when the job has none (strength 0).

    Read in the order the SDXL path reads it: the stage, its extra settings, then the job. An unset or ``-1`` subseed
    is drawn here, once, and recorded. Seed resize is not judged here: the compile switches it off, and a job frozen
    before that keeps the answer its own profile gives.
    """

    stage = request.stage_config if isinstance(request.stage_config, Mapping) else {}
    job = request.execution_config if isinstance(request.execution_config, Mapping) else {}
    sources = [
        part
        for part in (stage, stage.get("extra"), job.get("txt2img"), job)
        if isinstance(part, Mapping)
    ]
    problems = [
        problem
        for part in sources
        for problem in variation_problems({key: part.get(key) for key in SUBSEED_KEYS})
    ]
    if problems:
        raise SeedVariationError(
            "This job's variation seed cannot be used: " + "; ".join(dict.fromkeys(problems))
        )
    values = {
        key: next((part[key] for part in sources if part.get(key) is not None), None)
        for key in SUBSEED_KEYS
    }
    strength = float(values["subseed_strength"] or 0.0)
    if not strength:
        return {}
    requested = -1 if values["subseed"] is None else int(values["subseed"])
    drawn = requested if requested >= 0 else (rng or random.SystemRandom()).randrange(2**32)
    return {
        EVIDENCE_KEY: {
            "subseed": drawn,
            "requested_subseed": requested,
            "subseed_strength": strength,
            "node": VARIATION_NOISE_NODE,
        }
    }


def with_seed_variation(graph: dict[str, Any], evidence: Mapping[str, Any]) -> dict[str, Any]:
    """The prompt graph with the job's variation in it; the same graph when the job has none."""

    variation = evidence.get(EVIDENCE_KEY)
    if not variation:
        return graph
    noises = [key for key, node in graph.items() if node["class_type"] == "RandomNoise"]
    samplers = [key for key, node in graph.items() if node["class_type"] == "KSampler"]
    if len(noises) + len(samplers) != 1:
        raise SeedVariationError("the graph does not have exactly one place for the noise")

    def noise(seed: Any) -> dict[str, Any]:
        return {
            "class_type": VARIATION_NOISE_NODE,
            "inputs": {
                "noise_seed": seed,
                "subseed": variation["subseed"],
                "subseed_strength": variation["subseed_strength"],
            },
        }

    varied = dict(graph)
    if noises:
        varied[noises[0]] = noise(graph[noises[0]]["inputs"]["noise_seed"])
        return varied
    # The sampler keeps its node id, so everything after it still reads its picture from the same place.
    at = samplers[0]
    own = graph[at]["inputs"]
    if own["sampler_name"] in _NOT_SPLIT or own.get("denoise", 1.0) != 1.0:
        raise SeedVariationError(f"the {own['sampler_name']} sampler cannot take a variation seed")
    ids = {name: f"variation_{name}" for name in ("noise", "guider", "pick", "steps")}
    varied[ids["noise"]] = noise(own["seed"])
    varied[ids["guider"]] = {
        "class_type": "CFGGuider",
        "inputs": {key: own[key] for key in ("model", "positive", "negative", "cfg")},
    }
    varied[ids["pick"]] = {
        "class_type": "KSamplerSelect",
        "inputs": {"sampler_name": own["sampler_name"]},
    }
    varied[ids["steps"]] = {
        "class_type": "BasicScheduler",
        "inputs": {
            "model": own["model"],
            "scheduler": own["scheduler"],
            "steps": own["steps"],
            "denoise": 1.0,
        },
    }
    varied[at] = {
        "class_type": "SamplerCustomAdvanced",
        "inputs": {
            "noise": [ids["noise"], 0],
            "guider": [ids["guider"], 0],
            "sampler": [ids["pick"], 0],
            "sigmas": [ids["steps"], 0],
            "latent_image": own["latent_image"],
        },
    }
    return varied


def seed_variation_problems(
    evidence: Mapping[str, Any], object_info: Any, process_manager: Any
) -> list[str]:
    """Why the running ComfyUI cannot draw the job's variation; empty when it can or the job has none."""

    if not evidence.get(EVIDENCE_KEY) or not isinstance(object_info, Mapping):
        return []
    from src.video.owned_comfy_nodes import load_owned_nodes, owned_node_problem

    problem = owned_node_problem(
        object_info,
        VARIATION_NOISE_NODE,
        VARIATION_NOISE_FILE,
        getattr(process_manager, "launched_owned_nodes", None) or {},
        load_owned_nodes(),
    )
    return [f"{VARIATION_NOISE_NODE}: {problem}"] if problem else []


def record_seed_variation(metadata: dict[str, Any], evidence: Mapping[str, Any]) -> None:
    """Write the job's variation into its manifest under the names SDXL and Forge use (nothing without one)."""

    variation = evidence.get(EVIDENCE_KEY)
    if not variation:
        return
    used = {key: variation[key] for key in ("subseed", "subseed_strength")}
    metadata.update(
        used,
        actual_subseed=variation["subseed"],
        requested_subseed=variation["requested_subseed"],
        all_subseeds=[variation["subseed"]],
    )
    metadata["config"].update(used)


__all__ = [
    "EVIDENCE_KEY",
    "SeedVariationError",
    "VARIATION_NOISE_FILE",
    "VARIATION_NOISE_NODE",
    "record_seed_variation",
    "seed_variation_of",
    "seed_variation_problems",
    "with_seed_variation",
]
