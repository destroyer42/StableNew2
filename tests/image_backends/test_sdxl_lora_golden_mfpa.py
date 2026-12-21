"""MFP-A golden test: in-limit SDXL jobs compile byte for byte the same before and after the SDXL LoRA fit rule.

The expected values in ``golden/sdxl_lora_golden.json`` were captured on main before MFP-A changed anything.
Set ``MFPA_WRITE_GOLDEN=1`` only to re-capture them on purpose.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import Mock

import pytest

from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.image_backends import ImageExecutionRequest
from src.image_backends.comfy_image_graphs import SDXL_T2I, SdxlGraphSlots
from src.image_backends.comfy_sdxl_profile import resolve_sdxl_comfy_plan
from src.image_backends.webui_family_backend import WebUIFamilyImageBackend

GOLDEN = Path(__file__).parent / "golden" / "sdxl_lora_golden.json"
SDXL_LOOKUP = Mock(
    return_value=CompatibilityProfile(CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ())
)
CASES = {
    "no_lora": "a castle on a hill",
    "one_lora": "a castle <lora:detail:0.8> on a hill",
    "four_loras_edges": (
        "a castle <lora:a:-2.0> <lora:b:2.0> <lora:c:0.5> <lyco:d:-0.25>, sunset"
    ),
    "eight_loras": "castle " + " ".join(f"<lora:l{i}:{0.1 * (i + 1):.1f}>" for i in range(8)),
}


def _comfy(prompt: str) -> dict:
    plan = resolve_sdxl_comfy_plan(
        model_name="juggernaut.safetensors",
        stage_config={},
        execution_config={},
        prompt=prompt,
        negative_prompt="blurry",
        sampler="Euler a",
        scheduler="Karras",
        steps=24,
        cfg_scale=6.5,
        width=1024,
        height=768,
        seed=1234,
        family_lookup=SDXL_LOOKUP,
    )
    slots = SdxlGraphSlots(
        checkpoint="juggernaut.safetensors",
        positive=plan.positive,
        negative=plan.negative,
        seed=plan.seed,
        steps=plan.steps,
        cfg=plan.cfg_scale,
        sampler=plan.sampling.sampler,
        scheduler=plan.sampling.scheduler,
        width=plan.width,
        height=plan.height,
        clip_skip=plan.clip_skip,
        loras=tuple((f"{item.name}.safetensors", item.weight) for item in plan.loras),
        vae="",
        filename_prefix="stablenew/job/txt2img",
    )
    return SDXL_T2I.build(slots)


def _forge(prompt: str) -> dict:
    request = ImageExecutionRequest(
        backend_id="forge_webui",
        stage_name="txt2img",
        stage_config={},
        output_dir=Path("out"),
        prompt=prompt,
        negative_prompt="blurry",
        selected_model="juggernaut.safetensors",
        sampler="Euler a",
        scheduler="Karras",
        steps=24,
        cfg_scale=6.5,
        width=1024,
        height=768,
        seed=1234,
    )
    return json.loads(
        json.dumps(WebUIFamilyImageBackend._txt2img_executor_config(request), default=str)
    )


def _compile_all() -> dict:
    return {
        name: {"comfy_graph": _comfy(prompt), "forge_config": _forge(prompt)}
        for name, prompt in CASES.items()
    }


def test_in_limit_sdxl_jobs_compile_byte_for_byte_as_before() -> None:
    compiled = json.dumps(_compile_all(), indent=1, sort_keys=True)
    if os.environ.get("MFPA_WRITE_GOLDEN") == "1":
        GOLDEN.write_text(compiled + "\n", encoding="utf-8")
        pytest.skip("golden re-captured")
    assert compiled + "\n" == GOLDEN.read_text(encoding="utf-8")
