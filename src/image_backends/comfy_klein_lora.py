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

from src.image_backends.comfy_klein_profile import KleinComfyProfile, klein_comfy_twin
from src.image_backends.comfy_qwen_image_lora import _header_shapes, strip_lora_tags
from src.image_backends.forge_klein_lora import (
    KLEIN_4B_RULE,
    KleinLoraDecision,
    LoraResolver,
    LoraTag,
    RegistryLoraResolver,
    _evidence_items,
    evaluate_klein_loras,
    frozen_selection_problems,
    is_undecided_klein_value,
)
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V3

#: The transformer's hidden size (``double_blocks.0.img_attn.qkv`` of the pinned file takes 3072 inputs). Black Forest
#: Labs' published ``flux2`` model code gives 3072 for Klein 4B, 4096 for Klein 9B and 6144 for FLUX.2 [dev].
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


def _selection_reference(profile: KleinComfyProfile, selection: Any) -> Mapping[str, Any]:
    """The profile the pack's choice must name: this one, or the Forge Klein 4B profile that this one runs for.

    A pack makes its choice before the engine is picked, so it names Forge's profile. Both engines judge a LoRA by the same
    rule (``KLEIN_4B_RULE``), and the file, strength and hash are still checked against fresh evidence.
    """

    chosen = selection.get("profile_ref") if isinstance(selection, Mapping) else None
    forge_file = KLEIN_PROFILE_V3.transformer.filename
    if isinstance(chosen, Mapping) and klein_comfy_twin(forge_file, chosen) is not None:
        return dict(chosen)
    return profile.reference()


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
    problems.extend(
        frozen_selection_problems(
            selection, _selection_reference(profile, selection), decisions, tags
        )
    )
    if tags and not strip_lora_tags(prompt):
        problems.append("the prompt has no text besides its LoRA tags")
    return problems, decisions, tags


def _layer_widths(shapes: Mapping[str, tuple[int, ...]]) -> set[int]:
    return {shape[-1] for key, shape in shapes.items() if shape and _WIDTH_LAYER.search(key)}


def klein_4b_width_proof(record: Any) -> tuple[str, str] | None:
    """A file whose label says FLUX.2 or Klein but no size is a Klein 4B LoRA when its layers are 3072 wide.

    Without such a label the width proves nothing: FLUX.1 is 3072 wide too.
    """

    if not any(is_undecided_klein_value(raw) for _source, raw in _evidence_items(record)):
        return None
    for location in getattr(record, "locations", None) or ():
        path = getattr(location, "path", None)
        if path is None:
            continue
        try:
            shapes = _header_shapes(path)
        except ValueError:
            continue
        widths = _layer_widths({key: shape for key, shape in shapes.items() if _BLOCK.search(key)})
        return ("file_header", f"{KLEIN_4B_WIDTH} wide") if widths == {KLEIN_4B_WIDTH} else None
    return None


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
    other = _layer_widths(shapes) - {KLEIN_4B_WIDTH}
    if other:
        return f"its layers are {max(other)} wide and FLUX.2 Klein 4B needs {KLEIN_4B_WIDTH}"
    return ""


__all__ = [
    "KLEIN_4B_WIDTH",
    "klein_4b_width_proof",
    "klein_comfy_lora_selection",
    "klein_lora_shape_problem",
    "selection_from_config",
]
