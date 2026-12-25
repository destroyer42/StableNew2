"""The study: twelve people-free prompts, one seed each, and the same job on Forge and on ComfyUI.

Both arms are text-to-image NJRs compiled by the CLI compiler with the same prompt, seed, size and steps. The last two
pairs carry one LoRA the profile pins, so the LoRA path is compared too. Nothing in this module touches a GPU.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.image_backends.comfy_zimage_profile import ZIMAGE_COMFY_FP8_V1
from src.pipeline.job_models_v2 import NormalizedJobRecord
from tools.qualification.klein_comfy.study import (
    ARMS,
    COMFY,
    FORGE,
    Entry,
    compile_record,
    phase_dir,
    plan_digest,
)

STUDY_ID = "zimage-comfy"
PROFILE = ZIMAGE_COMFY_FP8_V1
_LORA = f" <lora:{PROFILE.loras[0].logical_name}:0.6>"

ENTRIES: tuple[Entry, ...] = (
    Entry(
        "watch", "a brass pocket watch on a dark wooden table, soft window light", 2101, 1024, 1024
    ),
    Entry(
        "room", "a reading room with a green velvet armchair and a tall bookshelf", 2102, 768, 1024
    ),
    Entry(
        "lake",
        "a mountain lake at sunrise with mist over the water and pine forest",
        2103,
        1024,
        1024,
    ),
    Entry("ramen", "a rustic bowl of ramen with a soft egg, scallions and steam", 2104, 1024, 1024),
    Entry(
        "sign",
        'a hand-painted wooden sign that reads "OPEN LATE" above a shop door',
        2105,
        768,
        1024,
    ),
    Entry("alley", "an empty cobblestone alley after rain, glowing shop windows", 2106, 768, 1024),
    Entry(
        "pears",
        "a still life of three ripe pears and a ceramic jug, oil painting",
        2107,
        1024,
        1024,
    ),
    Entry("motorcycle", "a vintage red motorcycle parked in a sunlit garage", 2108, 1024, 1024),
    Entry(
        "lighthouse",
        "a white lighthouse on a cliff in a storm, long exposure photograph",
        2109,
        768,
        1344,
    ),
    Entry(
        "greenhouse", "a glass greenhouse full of ferns, wide view, morning light", 2110, 1344, 768
    ),
    Entry(
        "teapot_lora",
        "a blue glazed teapot on a linen cloth, studio photograph" + _LORA,
        2111,
        1024,
        1024,
    ),
    Entry(
        "bridge_lora", "a stone bridge over a river in autumn, soft light" + _LORA, 2112, 1024, 1024
    ),
)


def arm_config(arm: str, entry: Entry) -> dict[str, Any]:
    """The CLI config of one job: the locked recipe on both arms; only the model and the engine differ."""

    if arm not in ARMS:
        raise ValueError(f"unknown arm {arm!r}")
    recipe = PROFILE if arm == COMFY else PROFILE.forge
    return {
        "txt2img": {
            "model": PROFILE.model_name if arm == COMFY else PROFILE.forge.transformer.filename,
            "seed": entry.seed,
            "width": entry.width,
            "height": entry.height,
            "steps": recipe.steps,
            "cfg_scale": recipe.cfg_scale,
            "sampler_name": recipe.sampler,
            "scheduler": recipe.scheduler,
            "batch_size": 1,
            "n_iter": 1,
        },
        "pipeline": {"txt2img_enabled": True},
        "prompt_optimizer": {"enabled": False},
        "backend_options": {"image": {"backend_id": "comfyui" if arm == COMFY else "forge_webui"}},
        "apply_global_negative_txt2img": False,
        "apply_global_positive_txt2img": False,
    }


def build_records(arm: str, root: Path) -> list[NormalizedJobRecord]:
    output_dir = phase_dir(root, arm) / "output"
    return [
        compile_record(
            entry, arm_config(arm, entry), f"{STUDY_ID}-{arm}-{entry.entry_id}", output_dir
        )
        for entry in ENTRIES
    ]


def job_rows(arm: str, records: list[NormalizedJobRecord]) -> list[dict[str, Any]]:
    return [
        {"job_id": record.job_id, "arm": arm, "entry_id": entry.entry_id, "seed": entry.seed}
        for record, entry in zip(records, ENTRIES, strict=True)
    ]


__all__ = [
    "ARMS",
    "COMFY",
    "ENTRIES",
    "FORGE",
    "PROFILE",
    "STUDY_ID",
    "arm_config",
    "build_records",
    "job_rows",
    "phase_dir",
    "plan_digest",
]
