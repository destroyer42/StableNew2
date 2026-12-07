"""The eight jobs of the Z9 check, compiled offline on the product path. Nothing here contacts Forge or a GPU.

Two clothed adult subjects, each with a fixed seed, in four arms: no LoRA (the control), each pinned LoRA alone at 0.8,
and both at 0.7 + 0.7. All controls run first, so they come from a transformer that no LoRA has patched.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from src.image_backends.forge_zimage_profile import ZIMAGE_BF16_PROFILE_V5

SCHEMA = "stablenew.z9-bf16-lora.v1"
PROFILE = ZIMAGE_BF16_PROFILE_V5
WIDTH, HEIGHT = PROFILE.geometries[0]
#: A LoRA picture must differ from its control by at least this mean absolute difference per channel (0 to 255).
#: The FP8 mechanics run measured 24 to 48 between arms (ZIMAGE-LORA section 5.1).
MIN_MEAN_DIFF = 5.0
#: prompt id -> (seed, text). Adults, fully dressed; nothing about the body.
PROMPTS: dict[str, tuple[int, str]] = {
    "keeper": (
        20261207,
        "documentary photograph of a middle-aged lighthouse keeper wearing a buttoned yellow raincoat, a wool scarf, "
        "dark waterproof trousers and boots, standing on a stone pier on an overcast morning, full-length view",
    ),
    "baker": (
        20261208,
        "photograph of an elderly baker wearing a long-sleeved white jacket buttoned to the collar, a canvas apron and "
        "dark trousers, placing round loaves on a wooden rack in a bakery, soft window light, waist-up view",
    ),
}
FIRST, SECOND = (asset.logical_name for asset in PROFILE.loras)
#: arm id -> the (LoRA, strength) tags it adds. "control" is first and adds none.
ARMS: dict[str, tuple[tuple[str, float], ...]] = {
    "control": (),
    "first-08": ((FIRST, 0.8),),
    "second-08": ((SECOND, 0.8),),
    "both-07": ((FIRST, 0.7), (SECOND, 0.7)),
}


@dataclass(frozen=True)
class Picture:
    arm: str
    prompt_id: str

    @property
    def job_id(self) -> str:
        return f"z9-{self.prompt_id}-{self.arm}"

    @property
    def control_id(self) -> str:
        return f"z9-{self.prompt_id}-control"

    @property
    def seed(self) -> int:
        return PROMPTS[self.prompt_id][0]

    @property
    def loras(self) -> tuple[tuple[str, float], ...]:
        return ARMS[self.arm]

    @property
    def prompt(self) -> str:
        tags = [f"<lora:{name}:{strength:g}>" for name, strength in self.loras]
        return " ".join([PROMPTS[self.prompt_id][1], *tags])


def all_pictures() -> list[Picture]:
    """Run order: arm by arm, controls first."""

    return [Picture(arm, prompt_id) for arm in ARMS for prompt_id in PROMPTS]


def compile_picture(picture: Picture) -> Any:
    """One ordinary txt2img job; fresh work, so it freezes the newest full-precision profile version itself."""

    from src.pipeline.cli_njr_builder import build_cli_njr

    config = {
        "txt2img": {
            "model": PROFILE.transformer.filename,
            "seed": picture.seed,
            "width": WIDTH,
            "height": HEIGHT,
        },
        "pipeline": {"txt2img_enabled": True},
    }
    return build_cli_njr(
        prompt=picture.prompt, config=config, batch_size=1, run_name=picture.job_id
    )


def verify_record(picture: Picture, record: Any) -> None:
    """Refuse a record that is not exactly this picture on the full-precision v5 profile, or that admission rejects."""

    from src.image_backends.exact_model_profile import resolve_model_profile
    from src.image_backends.forge_zimage_profile import validate_zimage_njr
    from src.image_backends.operation_compatibility import assess_njr
    from src.pipeline.image_admission import require_image_admission

    def refuse(why: str) -> None:
        raise ValueError(f"{picture.job_id}: {why}")

    if resolve_model_profile(record.backend_options) is not PROFILE:
        refuse(f"not frozen on {PROFILE.reference()}")
    if record.backend_options["image"]["backend_id"] != PROFILE.backend_id:
        refuse(f"not compiled for {PROFILE.backend_id}; set Forge as the image backend")
    if record.stage_chain_labels != ["txt2img"]:
        refuse(f"stage chain {record.stage_chain_labels}")
    recipe = (record.steps, record.cfg_scale, record.sampler_name, record.scheduler)
    if recipe != (PROFILE.steps, PROFILE.cfg_scale, PROFILE.sampler, PROFILE.scheduler):
        refuse(f"the locked recipe is not on the record: {recipe}")
    if (record.positive_prompt, record.negative_prompt) != (picture.prompt, ""):
        refuse("the prompt was changed by the compile")
    flags = record.config.get("pipeline") or {}
    if flags.get("apply_global_positive_txt2img") or flags.get("apply_global_negative_txt2img"):
        refuse("the global prompt terms are not switched off")
    if (record.seed, record.config.get("width"), record.config.get("height")) != (
        picture.seed,
        WIDTH,
        HEIGHT,
    ):
        refuse("seed or size differs from the plan")
    validate_zimage_njr(record)
    if not assess_njr(record).ready:
        refuse("operation compatibility refuses the record")
    require_image_admission(record)


def compile_all() -> list[tuple[Picture, Any]]:
    pairs = [(picture, compile_picture(picture)) for picture in all_pictures()]
    for picture, record in pairs:
        verify_record(picture, record)
    return pairs


def describe(picture: Picture, record: Any) -> dict[str, Any]:
    """The printable plan row; also what the digest covers (no ids that differ between compiles, no paths)."""

    pins = {asset.logical_name: asset.sha256 for asset in PROFILE.loras}
    return {
        "job_id": picture.job_id,
        "arm": picture.arm,
        "prompt_id": picture.prompt_id,
        "positive_prompt": record.positive_prompt,
        "negative_prompt": record.negative_prompt,
        "seed": record.seed,
        "size": [record.config.get("width"), record.config.get("height")],
        "recipe": [record.steps, record.cfg_scale, record.sampler_name, record.scheduler],
        "shift": PROFILE.distilled_cfg_scale,
        "model": record.base_model,
        "model_sha256": PROFILE.transformer.sha256,
        "model_profile": dict(record.backend_options["image"]["model_profile"]),
        "backend_id": record.backend_options["image"]["backend_id"],
        "stages": list(record.stage_chain_labels),
        "loras": [
            {"name": name, "strength": strength, "sha256": pins[name]}
            for name, strength in picture.loras
        ],
    }


def plan_digest(rows: Sequence[dict[str, Any]]) -> str:
    """What the operator approves: the compiled intent of every picture, in run order, and the pass threshold."""

    body = {"schema": SCHEMA, "min_mean_diff": MIN_MEAN_DIFF, "pictures": list(rows)}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
