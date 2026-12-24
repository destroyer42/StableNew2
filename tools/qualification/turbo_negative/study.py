"""The frozen comparison: prompts, seeds, graphs, run order and digest. Pure; no ComfyUI, no GPU.

Three arms with one prompt and seed per set: ``today`` (CFG 1, no negative), ``guided`` (our node
``StableNewAttentionGuidance``, CFG 1) and ``cfg`` (a true CFG of 2.0 for the first four steps, then CFG 1).

Why ``cfg`` is that: both models are distilled for CFG 1, where a guidance above about 2 burns colours.  The first steps
settle where bodies and limbs are and the later ones their surface, so the negative is given where bodies are decided;
and it doubles four evaluations, not all of them.  ComfyUI's core ``CFGOverride`` does it without a second sampler.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.image_backends.comfy_image_graphs import (
    QWEN_IMAGE_20B_FP8_T2I_V14,
    QWEN_IMAGE_21_TURBO_T2I_V12,
)
from src.video.managed_comfy_runtime import MANAGED_COMFY_MANIFEST_PATH

STUDY_ID = "turbo-negative-1"
NODE_FILE = "stablenew_attention_guidance.py"
TODAY, GUIDED, CFG = "today", "guided", "cfg"
ARMS = (TODAY, GUIDED, CFG)
REFERENCE = "reference"

QWEN, ZIMAGE, QWEN_20B = "qwen-turbo", "zimage-turbo", "qwen-20b"
#: The models with a blind sitting. ``QWEN_20B`` is only a few pictures to look at beside them.
STUDY_MODELS = (QWEN, ZIMAGE)
MODELS = (*STUDY_MODELS, QWEN_20B)
#: Estimates. Qwen from 27.9 s (Turbo) and 131.2 s (20B) a picture in the picker smoke run; Z-Image is a guess.
ESTIMATED_MINUTES = {QWEN: 18, ZIMAGE: 15, QWEN_20B: 10}

#: ComfyUI's NAG defaults (nag_scale 5.0 is a strength of 4.0 in our node), as Klein uses.
GUIDANCE = {"strength": 4.0, "alpha": 0.5, "tau": 1.5}
#: ``end_percent`` lies between the fourth and the fifth step of each model's own schedule.
CFG_OVERRIDE = {
    QWEN: {"cfg": 2.0, "start_percent": 0.0, "end_percent": 0.165},
    ZIMAGE: {"cfg": 2.0, "start_percent": 0.0, "end_percent": 0.35},
}
NEGATIVE = (
    "bad anatomy, deformed body, extra arms, extra legs, extra fingers, missing fingers, fused fingers, "
    "malformed hands, twisted limbs, disconnected limbs"
)

# -- the pass rule, fixed before the run -----------------------------------------------------------------------------

#: At least this many fewer of the 8 pictures with a body fault than ``today``.
FEWER_AT = 3
#: The picture is rated at least as high as ``today`` in at least this many of the 8 sets.
NOT_WORSE_AT = 6
#: At most this many seconds more a picture than ``today`` (mean of the whole job).
MAX_ADDED_SECONDS = 15.0


@dataclass(frozen=True)
class Entry:
    entry_id: str
    prompt: str
    seed: int
    width: int
    height: int


_SQUARE, _TALL = (1024, 1024), (832, 1216)
#: Clothed adults in ordinary scenes; each stresses hands, crossed limbs, two people or a full body.  Every prompt is
#: longer than the negative, so ``guided`` pads the negative and leaves the prompt as it is.
ENTRIES = (
    Entry(
        "guitar",
        "A photograph of a man in his forties wearing a denim shirt, sitting on a kitchen chair and playing an "
        "acoustic guitar, both hands clearly visible on the strings and the neck of the guitar, soft window light",
        3101,
        *_SQUARE,
    ),
    Entry(
        "bench",
        "A full body photograph of a woman in a green wool coat and dark trousers sitting on a park bench with her "
        "legs crossed and her hands folded on her knee, autumn leaves on the ground, overcast afternoon",
        3102,
        *_TALL,
    ),
    Entry(
        "dance",
        "A full body photograph of a man in a grey suit and a woman in a long blue dress dancing together in a "
        "ballroom, holding hands, his other hand on her back, wooden floor, warm evening light",
        3103,
        *_TALL,
    ),
    Entry(
        "bread",
        "A photograph of two bakers in white aprons kneading dough side by side at a floured wooden table, four "
        "hands visible in the dough, small bakery with shelves of bread in the background, morning light",
        3104,
        *_SQUARE,
    ),
    Entry(
        "yoga",
        "A full body photograph of a woman in black leggings and a loose white shirt standing on one leg in the "
        "yoga tree pose on a mat, palms pressed together above her head, bright living room with plants",
        3105,
        *_TALL,
    ),
    Entry(
        "climb",
        "A full body photograph of a man in a red t-shirt and grey trousers climbing an indoor climbing wall, arms "
        "and legs spread wide over coloured holds, seen from behind and below, bright sports hall",
        3106,
        *_TALL,
    ),
    Entry(
        "handshake",
        "A photograph of two women in business suits shaking hands across an office desk, both looking at each "
        "other and smiling, one holds a folder in her other hand, large windows with a city view behind them",
        3107,
        *_SQUARE,
    ),
    Entry(
        "floor",
        "A full body photograph of a young man in jeans and a yellow sweater sitting cross-legged on a rug, arms "
        "crossed over his chest, barefoot, a bookshelf and a floor lamp behind him, quiet evening light",
        3108,
        *_SQUARE,
    ),
)
#: Thrown away: it pays the load of the model files.  ``guided``, so a node that cannot work stops the run at once.
WARM_UP = Entry(
    "warm_up",
    "A photograph of an elderly man in a brown cardigan pouring tea from a white pot into a cup at a small round "
    "table by a window, one hand on the lid of the pot, a newspaper and a plate of biscuits beside him",
    3100,
    *_SQUARE,
)
REFERENCE_ENTRIES = tuple(e for e in ENTRIES if e.entry_id in ("guitar", "dance", "yoga"))

#: Every order of the three arms once, then the first two again: no arm keeps one place, none always comes first.
_ORDERS = (
    (TODAY, GUIDED, CFG),
    (CFG, TODAY, GUIDED),
    (GUIDED, CFG, TODAY),
    (CFG, GUIDED, TODAY),
    (TODAY, CFG, GUIDED),
    (GUIDED, TODAY, CFG),
)


@dataclass(frozen=True)
class Job:
    job_id: str
    model: str
    arm: str
    entry: Entry
    warm_up: bool
    graph: dict[str, Any]
    #: The node whose step messages time the sampling.
    sampler_node: str


def _node(class_type: str, **inputs: Any) -> dict[str, Any]:
    return {"class_type": class_type, "inputs": inputs}


def _add_arm(
    graph: dict[str, Any], model: str, arm: str, sampler: str, guider: str, conds: tuple[list, list]
) -> None:
    """Put ``arm`` between the model and the node ``guider`` that takes model, positive and negative."""

    inputs = graph[guider]["inputs"]
    if arm == GUIDED:
        graph["30"] = _node(
            "StableNewAttentionGuidance",
            model=inputs["model"],
            positive=conds[0],
            negative=conds[1],
            **GUIDANCE,
        )
        inputs.update(model=["30", 0], positive=["30", 1], negative=["30", 2])
        graph["31"] = _node(
            "StableNewAttentionGuidanceReport", latent=[sampler, 0], model=["30", 0]
        )
        graph["8"]["inputs"]["samples"] = ["31", 0]
    elif arm == CFG:
        graph["30"] = _node("CFGOverride", model=inputs["model"], **CFG_OVERRIDE[model])
        inputs["model"] = ["30", 0]
    elif arm != TODAY:
        raise ValueError(f"unknown arm {arm!r}")


def _qwen_graph(arm: str, entry: Entry, prefix: str) -> dict[str, Any]:
    """The live app's own Turbo graph; the other arms only add to it."""

    graph = QWEN_IMAGE_21_TURBO_T2I_V12.build(
        prompt=entry.prompt,
        seed=entry.seed,
        width=entry.width,
        height=entry.height,
        filename_prefix=prefix,
    )
    if arm != TODAY:
        graph["5"]["inputs"]["negative_prompt"] = NEGATIVE
    _add_arm(graph, QWEN, arm, "13", "12", (["5", 0], ["5", 1]))
    return graph


def _zimage_graph(arm: str, entry: Entry, prefix: str) -> dict[str, Any]:
    """Z-Image has no ComfyUI graph in the app: this is its Forge recipe (Euler, Beta, 9 steps, CFG 1, shift 9)."""

    graph = {
        "1": _node(
            "UNETLoader",
            unet_name="zImageTurboQuantized_fp8ScaledE4m3fnKJ.safetensors",
            weight_dtype="default",
        ),
        "2": _node("ModelSamplingAuraFlow", model=["1", 0], shift=9.0),
        "3": _node(
            "CLIPLoader",
            clip_name="qwen3_4b_2964436.safetensors",
            type="lumina2",
            device="default",
        ),
        "4": _node("VAELoader", vae_name="flux1AE_v10.safetensors"),
        "5": _node("CLIPTextEncode", clip=["3", 0], text=entry.prompt),
        "6": _node("EmptySD3LatentImage", width=entry.width, height=entry.height, batch_size=1),
        "10": _node("CLIPTextEncode", clip=["3", 0], text="" if arm == TODAY else NEGATIVE),
        "7": _node(
            "KSampler",
            model=["2", 0],
            positive=["5", 0],
            negative=["10", 0],
            latent_image=["6", 0],
            seed=entry.seed,
            steps=9,
            cfg=1.0,
            sampler_name="euler",
            scheduler="beta",
            denoise=1.0,
        ),
        "8": _node("VAEDecode", samples=["7", 0], vae=["4", 0]),
        "9": _node("SaveImage", images=["8", 0], filename_prefix=prefix),
    }
    _add_arm(graph, ZIMAGE, arm, "7", "7", (["5", 0], ["10", 0]))
    return graph


def _reference_graph(entry: Entry, prefix: str) -> dict[str, Any]:
    return QWEN_IMAGE_20B_FP8_T2I_V14.build(
        prompt=entry.prompt,
        seed=entry.seed,
        width=entry.width,
        height=entry.height,
        filename_prefix=prefix,
        negative_prompt=NEGATIVE,
    )


def job_order(model: str) -> list[tuple[str, Entry]]:
    if model == QWEN_20B:
        return [(REFERENCE, entry) for entry in REFERENCE_ENTRIES]
    return [
        (arm, entry)
        for number, entry in enumerate(ENTRIES)
        for arm in _ORDERS[number % len(_ORDERS)]
    ]


def build_jobs(model: str) -> list[Job]:
    """Every picture of one model's run, in run order, the warm-up first."""

    if model not in MODELS:
        raise ValueError(f"unknown model {model!r}")
    first = REFERENCE if model == QWEN_20B else GUIDED
    jobs = []
    for number, (arm, entry) in enumerate([(first, WARM_UP), *job_order(model)]):
        job_id = f"{model}-{number:02d}-{entry.entry_id}-{arm}"
        prefix = f"turbo_negative/{job_id}"
        if model == QWEN:
            graph = _qwen_graph(arm, entry, prefix)
        elif model == ZIMAGE:
            graph = _zimage_graph(arm, entry, prefix)
        else:
            graph = _reference_graph(entry, prefix)
        sampler = next(
            key
            for key, node in graph.items()
            if node["class_type"] in ("KSampler", "SamplerCustomAdvanced")
        )
        jobs.append(Job(job_id, model, arm, entry, entry is WARM_UP, graph, sampler))
    return jobs


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def model_dir(root: Path, model: str) -> Path:
    return root / model


def plan_digest(model: str) -> str:
    """Covers every graph in order, the pinned ComfyUI, our node's bytes and the pass rule."""

    manifest: Mapping[str, Any] = read_json(MANAGED_COMFY_MANIFEST_PATH)
    document = {
        "study": STUDY_ID,
        "model": model,
        "comfyui": manifest["upstream"]["revision"],
        "node": manifest["custom_nodes"]["owned_files"][NODE_FILE],
        "rule": [FEWER_AT, NOT_WORSE_AT, MAX_ADDED_SECONDS],
        "jobs": [[job.job_id, job.arm, job.graph] for job in build_jobs(model)],
    }
    return sha256_text(json.dumps(document, sort_keys=True, separators=(",", ":")))


def plan(model: str) -> dict[str, Any]:
    jobs = build_jobs(model)
    return {
        "study": STUDY_ID,
        "model": model,
        "jobs": len(jobs),
        "order": [f"{job.entry.entry_id}:{job.arm}" for job in jobs],
        "guidance": GUIDANCE,
        "cfg_override": CFG_OVERRIDE.get(model),
        "rule": {
            "fewer_at": FEWER_AT,
            "not_worse_at": NOT_WORSE_AT,
            "max_added_seconds": MAX_ADDED_SECONDS,
        },
        "plan_sha256": plan_digest(model),
        "estimated_gpu_minutes": ESTIMATED_MINUTES[model],
    }
