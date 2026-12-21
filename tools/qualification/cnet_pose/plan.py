"""The CNET-POSE-QUAL plan: pose maps, prompts, seeds, arms, the job list (no GPU, no network).

Design: ``docs/work_packages/CNET-POSE-QUAL_openpose.md``. Every installed SDXL OpenPose ControlNet model x strengths x pose
maps x seeds, plus a no-ControlNet control arm that shares each (map, seed)'s prompt and seed. The first job is a warm-up
whose picture is never rated or scored. Arms of one (map, seed) are adjacent, so they interleave in time.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

STUDY_ID = "cnp"
CHECKPOINT = "juggernautXL_ragnarokBy.safetensors"
NEGATIVE_PROMPT = "blurry, low quality, distorted, deformed, extra limbs, missing limbs, text, watermark, nsfw, cropped"
RECIPE: Mapping[str, Any] = {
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
MODALITY = "openpose"
STRENGTHS: tuple[float, ...] = (0.6, 0.8, 1.0)
SEEDS_PER_MAP = 2
GUIDANCE_START, GUIDANCE_END = 0.0, 1.0
CONTROL_ARM = "none"
GPU_MINUTES = (
    35,
    55,
)  # an estimate with no measured basis: ~80 SDXL pictures at 832x1216 plus one Forge start

#: Prompts rotate over the maps. All name a full-body person in a plain scene, so the pose is the only thing to follow.
PROMPTS: tuple[str, ...] = (
    "a full body photograph of a person in a plain grey studio, soft window light, simple clothes",
    "a full body portrait of a person in a sunlit city park, summer clothes, natural light, sharp focus",
    "a full body painting of a person in a quiet library, warm lamp light, rich oil painting",
    "a full body photograph of a person on a beach at dusk, casual clothes, cinematic light",
)


@dataclass(frozen=True)
class PoseMap:
    """One pose map of the library index (what the plan needs; the keypoints are for the scorer)."""

    map_id: str
    kind: str  # "drawn" or "image"
    width: int
    height: int
    identity: str  # library identity under models/OpenPose
    sha256: str
    detail: str = ""  # drawn: "<body> yaw<N> pitch<N>"; image: "from an output picture"

    @property
    def size(self) -> tuple[int, int]:
        return (self.width, self.height)


def model_key(model: str) -> str:
    """A short, stable, file-name-safe key for a ControlNet model name."""

    key = re.sub(r"[^a-z0-9]+", "", model.lower().removesuffix(".safetensors"))
    return key[:24] or "model"


def strength_key(strength: float) -> str:
    return f"{round(strength * 100):03d}"


def arm_id(model: str | None, strength: float | None) -> str:
    if model is None or strength is None:
        return CONTROL_ARM
    return f"{model_key(model)}-{strength_key(strength)}"


@dataclass(frozen=True)
class Job:
    map_id: str
    width: int
    height: int
    seed_index: int
    arm: str
    model: str | None
    strength: float | None
    seed: int
    prompt: str
    warmup: bool = False

    @property
    def job_id(self) -> str:
        if self.warmup:
            return f"{STUDY_ID}-warmup"
        return f"{STUDY_ID}-{self.map_id}-s{self.seed_index + 1}-{self.arm}"

    @property
    def size(self) -> tuple[int, int]:
        return (self.width, self.height)


def seed_for(map_id: str, seed_index: int) -> int:
    digest = hashlib.sha256(f"{map_id}|{seed_index}".encode()).hexdigest()
    return int(digest[:8], 16) % 2_000_000_000


def prompt_for(maps: Sequence[PoseMap], map_id: str) -> str:
    ids = [m.map_id for m in maps]
    return PROMPTS[ids.index(map_id) % len(PROMPTS)]


def arms(
    models: Sequence[str], strengths: Sequence[float] = STRENGTHS
) -> list[tuple[str, str | None, float | None]]:
    """The arm list ``[(arm id, model, strength)]``: the control first, then each model's strengths."""

    out: list[tuple[str, str | None, float | None]] = [(CONTROL_ARM, None, None)]
    for model in models:
        for strength in strengths:
            out.append((arm_id(model, strength), model, float(strength)))
    return out


def jobs(
    maps: Sequence[PoseMap],
    models: Sequence[str],
    strengths: Sequence[float] = STRENGTHS,
    seeds_per_map: int = SEEDS_PER_MAP,
) -> list[Job]:
    """The warm-up job, then every job in run order: map, seed, then the arms together."""

    chosen = arms(models, strengths)
    out: list[Job] = []
    if maps and len(chosen) > 1:
        first = maps[0]
        arm, model, strength = chosen[
            -1
        ]  # the strongest arm of the last model: the heaviest path warms the most
        out.append(
            Job(
                first.map_id, first.width, first.height, 0, arm, model, strength,
                seed_for(first.map_id, 0), prompt_for(maps, first.map_id), warmup=True,
            )
        )  # fmt: skip
    for pose in maps:
        for index in range(seeds_per_map):
            for arm, model, strength in chosen:
                out.append(
                    Job(
                        pose.map_id, pose.width, pose.height, index, arm, model, strength,
                        seed_for(pose.map_id, index), prompt_for(maps, pose.map_id),
                    )
                )  # fmt: skip
    return out


def plan_document(
    maps: Sequence[PoseMap], models: Sequence[str], strengths: Sequence[float] = STRENGTHS
) -> dict[str, Any]:
    """The static plan (what a person approves)."""

    return {
        "study": STUDY_ID,
        "checkpoint": CHECKPOINT,
        "recipe": dict(RECIPE),
        "negative_prompt": NEGATIVE_PROMPT,
        "modality": MODALITY,
        "models": list(models),
        "strengths": list(strengths),
        "guidance": [GUIDANCE_START, GUIDANCE_END],
        "seeds_per_map": SEEDS_PER_MAP,
        "prompts": list(PROMPTS),
        "maps": [
            {"map_id": m.map_id, "kind": m.kind, "size": [m.width, m.height], "sha256": m.sha256}
            for m in maps
        ],
        "jobs": [
            {
                "job_id": j.job_id,
                "map": j.map_id,
                "arm": j.arm,
                "seed": j.seed,
                "size": [j.width, j.height],
                "warmup": j.warmup,
            }
            for j in jobs(maps, models, strengths)
        ],
    }


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)


def digest_of(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("ascii")).hexdigest()
