"""IDEOGRAM46-LORA-SLOT: which LoRAs Ideogram 4.6 takes on ComfyUI, and whether ComfyUI can add the file's layers.

A LoRA made for Ideogram 4 also loads on 4.6 (GPU check of 2026-12-22: no unloaded keys, and the picture changes), so both
names fit here; Ideogram 4 itself still refuses a 4.6 LoRA (``ideogram4_lora``). The managed ComfyUI (0.48.2,
``comfy/lora.py``) has no Ideogram key map of its own: only its two general spellings reach the model. A file in another
spelling (Diffusers' ``transformer.layers...``) or of another width is logged and skipped, and the picture is made without
it, so the file's own header is checked before the job starts.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.image_backends.comfy_qwen_image_lora import _header_shapes
from src.image_backends.comfy_sdxl_assets import SdxlAssetError, SdxlAssetResolver
from src.image_backends.forge_klein_lora import (
    KleinLoraDecision,
    LoraFitRule,
    LoraResolver,
    LoraTag,
    RegistryLoraResolver,
    _names_family_other_than,
    _remedy,
    _squash,
    evaluate_klein_loras,
    normalize_evidence_value,
)
from src.image_backends.ideogram4_lora import _ANY_TAG, _VERSION, IDEOGRAM4_RULE, strip_lora_tags

if TYPE_CHECKING:
    from src.image_backends.comfy_ideogram46_profile import Ideogram46Profile

_WIDTH = 4608
_LAYER = re.compile(
    r"^(?:diffusion_model\.layers\.\d+\.|lora_unet_layers_\d+_)"
    r"(?:attention[._](?:qkv|o)|feed_forward[._]w\d|adaln_modulation)\."
)
_ATTENTION_INPUT = re.compile(r"attention[._]qkv\.lora_(?:A|down)\b")
_names_other_family = _names_family_other_than("Ideogram")


def _not_version_4_or_46(raw: Any) -> bool:
    found = _VERSION.match(normalize_evidence_value(raw))
    return _names_other_family(raw) or (
        found is not None and found.group(1) not in {"4", "4.0", "4.6"}
    )


IDEOGRAM46_RULE = LoraFitRule(
    label="Ideogram 4.6",
    values=IDEOGRAM4_RULE.values
    | {
        "ideogram46",
        "ideogram46dev",
        "ideogramai/ideogram46",
        "ideogramai/ideogram46dev",
        "ideogramai/ideogram46devcomfy",
    },
    normalize=_squash,
    names_other=_not_version_4_or_46,
    remedy=_remedy("Ideogram 4.6"),
)


def ideogram46_lora_selection(
    profile: Ideogram46Profile,
    prompt: str,
    resolver: LoraResolver | None = None,
    declared: Sequence[tuple[str, float]] = (),
) -> tuple[list[str], tuple[KleinLoraDecision, ...], tuple[LoraTag, ...]]:
    """Problems, decisions and tags of a prompt; nothing for a version that takes no LoRA. Nothing is dropped."""

    if not profile.max_loras or (not declared and _ANY_TAG.search(str(prompt or "")) is None):
        return [], (), ()
    problems, decisions, tags = evaluate_klein_loras(
        max_loras=profile.max_loras,
        prompt=prompt,
        declared=declared,
        resolver=resolver or RegistryLoraResolver(),
        rule=IDEOGRAM46_RULE,
    )
    problems = [problem.replace("Forge", "ComfyUI") for problem in problems]
    names = [tag.name.lower() for tag in tags]
    problems.extend(
        f"LoRA '{name}' is requested more than once"
        for name in sorted({name for name in names if names.count(name) > 1})
    )
    return problems, decisions, tags


def ideogram46_shape_problem(path: str | Path) -> str:
    """Why ComfyUI cannot add this file's layers to Ideogram 4.6 ("" when it can). Reads the header only."""

    try:
        shapes = _header_shapes(path)
    except ValueError:
        return "its file cannot be read as a .safetensors LoRA"
    if not any(_LAYER.match(key) for key in shapes):
        return "its file has no layers that ComfyUI can add to Ideogram 4.6"
    widths = {shape[-1] for key, shape in shapes.items() if shape and _ATTENTION_INPUT.search(key)}
    if widths - {_WIDTH}:
        return f"its layers are {max(widths - {_WIDTH})} wide and Ideogram 4.6 needs {_WIDTH}"
    return ""


def ideogram46_lora_files(
    profile: Ideogram46Profile,
    prompt: str,
    *,
    resolver: LoraResolver | None,
    assets: Any | None,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Problems and the job's LoRA files, checked afresh: what they fit, where ComfyUI finds them, and their layers."""

    problems, decisions, tags = ideogram46_lora_selection(profile, prompt, resolver)
    if tags and not strip_lora_tags(prompt):
        problems.append("the prompt has no text besides its LoRA tags")
    files: list[dict[str, Any]] = []
    for tag, decision in zip(tags, decisions, strict=True) if not problems else ():
        try:
            file = (assets or SdxlAssetResolver()).resolve("lora", tag.name)
        except SdxlAssetError as exc:
            problems.append(str(exc).replace(", or switch the Image backend to Forge", ""))
            continue
        shape = ideogram46_shape_problem(file.path)
        if shape:
            problems.append(f"LoRA '{tag.name}' does not fit this model: {shape}")
        files.append({**file.evidence(), "weight": tag.weight, "fit": decision.as_dict()})
    return problems, files


__all__ = [
    "IDEOGRAM46_RULE",
    "ideogram46_lora_files",
    "ideogram46_lora_selection",
    "ideogram46_shape_problem",
]
