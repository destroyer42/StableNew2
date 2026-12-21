"""The CNET-SDXL-QUAL plan: references, prompts, seeds, arms, the job list and the pass rule (no GPU, no network).

Design: ``docs/work_packages/CNET-SDXL-QUAL_canny_depth.md``. Four drawn scenes x two controls (Canny, Depth) x three arms
(no ControlNet, weight 0.5, weight 0.9) = 24 jobs. Each (reference, control) pair has its own seed, shared by its three arms.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

STUDY_ID = "cnq"
CHECKPOINT = "juggernautXL_ragnarokBy.safetensors"
NEGATIVE_PROMPT = "blurry, low quality, distorted, deformed, text, watermark, people, nsfw"
RECIPE: Mapping[str, Any] = {
    "width": 1024,
    "height": 1024,
    "steps": 34,
    "cfg_scale": 6.1,
    "sampler_name": "DPM++ 2M",
    "scheduler": "Karras",
    "clip_skip": 2,
    "vae": "",
    "batch_size": 1,
    "enable_hr": False,
}
STAGES = ["txt2img"]

#: control -> (modality, the ControlNet model name the admission policy knows)
CONTROLS: Mapping[str, tuple[str, str]] = {
    "canny": ("canny", "diffusers_xl_canny_full"),
    "depth": ("depth", "diffusers_xl_depth_full"),
}
#: arm -> unit weight (``None``: no ControlNet). Run order interleaves these (see ``jobs``).
ARMS: Mapping[str, float | None] = {"A0": None, "A5": 0.5, "A9": 0.9}
GUIDANCE_START, GUIDANCE_END = 0.0, 1.0

#: reference id -> (label, prompt). The prompt changes subject and style so that following the layout is visible.
REFERENCES: Mapping[str, tuple[str, str]] = {
    "building": (
        "building front",
        "a stone town hall in winter at dusk, snow on the roof, warm lit windows, long exposure photograph",
    ),
    "room": (
        "room interior",
        "a bright scandinavian living room with a wooden table, a tall window and a bookshelf, soft watercolor painting",
    ),
    "still": (
        "still life",
        "a ceramic fruit bowl, a green glass bottle and a clay jug on a rustic table, rich oil painting",
    ),
    "street": (
        "street",
        "a narrow old european street with tall houses and iron lamp posts on a rainy night, cinematic photograph",
    ),
}

#: The pass rule (design, "Pass rule"): thresholds used by ``--verdict``.
PASS_YES_MIN = 3  # of 4 references, weight 0.9 rated "yes"
PASS_QUALITY_DROP = 1.0  # mean quality of A9 may be at most this far below A0
BASELINE_YES_MAX = 2  # A0 "yes" on 3 of 4 means the prompts are too weak
GPU_MINUTES = (22, 32)  # an estimate with no measured basis: 24 SDXL pictures plus one Forge start


@dataclass(frozen=True)
class Job:
    reference: str
    control: str
    arm: str
    seed: int

    @property
    def job_id(self) -> str:
        return f"{STUDY_ID}-{self.reference}-{self.control}-{self.arm.lower()}"

    @property
    def prompt(self) -> str:
        return REFERENCES[self.reference][1]

    @property
    def weight(self) -> float | None:
        return ARMS[self.arm]


def seed_for(reference: str, control: str) -> int:
    digest = hashlib.sha256(f"{reference}|{control}".encode()).hexdigest()
    return int(digest[:8], 16) % 2_000_000_000


def jobs(arms: Sequence[str] | None = None) -> list[Job]:
    """Every job in run order: reference, then control, then the arms together (so the arms interleave in time)."""

    chosen = [a for a in ARMS if arms is None or a in arms]
    return [
        Job(reference, control, arm, seed_for(reference, control))
        for reference in REFERENCES
        for control in CONTROLS
        for arm in chosen
    ]


def plan_document() -> dict[str, Any]:
    """The static plan (what a person approves): the checkpoint, recipe, prompts, seeds, arms and the job list."""

    return {
        "study": STUDY_ID,
        "checkpoint": CHECKPOINT,
        "recipe": dict(RECIPE),
        "negative_prompt": NEGATIVE_PROMPT,
        "controls": {k: list(v) for k, v in CONTROLS.items()},
        "arms": dict(ARMS),
        "guidance": [GUIDANCE_START, GUIDANCE_END],
        "references": {k: {"label": v[0], "prompt": v[1]} for k, v in REFERENCES.items()},
        "jobs": [
            {
                "job_id": j.job_id,
                "reference": j.reference,
                "control": j.control,
                "arm": j.arm,
                "seed": j.seed,
            }
            for j in jobs()
        ],
    }


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)


def digest_of(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("ascii")).hexdigest()


def plan_digest() -> str:
    return digest_of(plan_document())
