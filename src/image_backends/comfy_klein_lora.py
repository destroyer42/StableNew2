"""COMFY-KLEIN-EDIT (LoRA part): which LoRA FLUX.2 Klein 4B takes on ComfyUI.

The same evidence rule, weight range and one-LoRA limit as the Forge profile (``forge_klein_lora``). ComfyUI skips layers it
cannot place and only logs it, so a file is also judged by its header before it is queued: it must have Klein's blocks at
Klein 4B's width, and no text-encoder layers (the graph's loader applies the model part only).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from src.image_backends.comfy_klein_profile import KleinComfyProfile
from src.image_backends.comfy_qwen_image_lora import _header_shapes, strip_lora_tags
from src.image_backends.forge_klein_lora import (
    KLEIN_4B_RULE,
    KleinLoraDecision,
    LoraResolver,
    LoraTag,
    RegistryLoraResolver,
    evaluate_klein_loras,
    frozen_selection_problems,
)

#: The transformer's hidden size (``double_blocks.0.img_attn.qkv`` of the pinned file takes 3072 inputs; Klein 9B has 4096).
KLEIN_4B_WIDTH = 3072
_BLOCK = re.compile(r"(?:double_blocks|single_blocks|transformer_blocks)[._]\d+[._]")
_TEXT_ENCODER = re.compile(r"^(?:lora_te\d*_|text_encoders?\d*\.|text_model\.|conditioner\.)")
_WIDTH_LAYER = re.compile(
    r"(?:(?:img|txt)_attn[._]qkv|attn[._]to_[qkv]|single_blocks[._]\d+[._]linear1|to_qkv_mlp_proj)"
    r"\.(?:lora_down|lora_A|lora_A\.default|lora\.down|lora_linear_layer\.down)\.weight$"
)


def selection_from_config(config: Any) -> Any:
    """The pack's frozen LoRA choice, or ``None`` for a job without one."""

    metadata = config.get("metadata") if isinstance(config, Mapping) else None
    return metadata.get("klein_lora_selection") if isinstance(metadata, Mapping) else None


def klein_comfy_lora_selection(
    profile: KleinComfyProfile,
    prompt: str,
    *,
    declared: Sequence[tuple[str, float]] = (),
    resolver: LoraResolver | None = None,
    selection: Mapping[str, Any] | None = None,
) -> tuple[list[str], tuple[KleinLoraDecision, ...], tuple[LoraTag, ...]]:
    """Problems, decisions and tags of a job's LoRAs. ``selection`` is the pack's frozen choice, checked as on Forge."""

    if not profile.max_loras:
        return [], (), ()
    problems, decisions, tags = evaluate_klein_loras(
        max_loras=profile.max_loras,
        prompt=prompt,
        declared=declared,
        resolver=resolver or RegistryLoraResolver(),
        rule=KLEIN_4B_RULE,
    )
    problems = [problem.replace("Forge", "ComfyUI") for problem in problems]
    problems.extend(frozen_selection_problems(selection, profile.reference(), decisions, tags))
    if tags and not strip_lora_tags(prompt):
        problems.append("the prompt has no text besides its LoRA tags")
    return problems, decisions, tags


def klein_lora_shape_problem(path: str | Path) -> str:
    """Why ComfyUI would not apply all of this file to Klein 4B ("" when it would). Reads the header only."""

    try:
        shapes = _header_shapes(path)
    except ValueError:
        return "its file cannot be read as a .safetensors LoRA"
    if not any(_BLOCK.search(key) for key in shapes):
        return "its file has no layers that FLUX.2 Klein 4B has"
    if any(_TEXT_ENCODER.match(key) for key in shapes):
        return "its file also changes the text encoder, which this workflow does not apply"
    widths = {shape[-1] for key, shape in shapes.items() if shape and _WIDTH_LAYER.search(key)}
    other = widths - {KLEIN_4B_WIDTH}
    if other:
        return f"its layers are {max(other)} wide and FLUX.2 Klein 4B needs {KLEIN_4B_WIDTH}"
    return ""


__all__ = [
    "KLEIN_4B_WIDTH",
    "klein_comfy_lora_selection",
    "klein_lora_shape_problem",
    "selection_from_config",
]
