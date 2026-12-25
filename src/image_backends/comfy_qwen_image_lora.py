"""IMG-LORA-FAMILIES 2: the LoRA rules of the Qwen-Image profiles that take LoRAs.

Read from the managed ComfyUI 0.38.0 and 0.48.2, which agree: ``comfy/lora.py`` maps Qwen-Image LoRA keys for the 20B and the
2.1 model class; ``comfy/ops.py`` dequantizes an int8 weight before a LoRA is added and quantizes it again after, and
``comfy/model_patcher.py`` does the same for fp8 through a cast and a rounding. The two models do not share a shape (20B is
3072 wide, 2.1 is 4096). ComfyUI only logs a LoRA of the wrong shape and still makes the picture without it, so the file's own
header is checked here before the job starts.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any

from src.assets.compatibility import ModelFamily
from src.image_backends.comfy_qwen_image_catalog import QWEN_IMAGE_LIGHTNING_8_STEP
from src.image_backends.forge_klein_lora import (
    KleinLoraDecision,
    LoraFitRule,
    LoraResolver,
    LoraTag,
    RegistryLoraResolver,
    _evidence_items,
    _names_family_other_than,
    _remedy,
    _squash,
    evaluate_klein_loras,
)
from src.prompting.lora_syntax import LORA_OR_LYCO, compile_tag

if TYPE_CHECKING:
    from src.image_backends.comfy_qwen_image_profile import QwenImageProfile

_LORA_TAG = compile_tag(LORA_OR_LYCO)
#: ``Qwen 2.1`` is the wording of public download pages; it squashes to ``qwen21``.
_VALUE_21 = re.compile(r"^(?:(?:[a-z0-9]+/)?qwenimage21.*|qwen21)$")
_VALUE_QWEN_IMAGE = re.compile(r"^(?:[a-z0-9]+/)?qwenimage.*$")
_names_other_family = _names_family_other_than("Qwen-Image")
#: ``qwen_image_2`` is what one training tool writes into 2.1 LoRAs. Like a bare ``Qwen`` it does not name the model.
_TRAINER_LABEL = "qwenimage2"


def _not_20b(raw: Any) -> bool:
    value = _squash(raw)
    return _names_other_family(raw) or value == _TRAINER_LABEL or _VALUE_21.match(value) is not None


def _not_21(raw: Any) -> bool:
    value = _squash(raw)
    return _names_other_family(raw) or (
        value != _TRAINER_LABEL
        and _VALUE_QWEN_IMAGE.match(value) is not None
        and _VALUE_21.match(value) is None
    )


_BLOCK = re.compile(r"transformer_blocks[._]\d+[._]")
_ATTENTION_INPUT = re.compile(
    r"transformer_blocks[._]\d+[._]attn[._]to_[qkv]"
    r"\.(?:lora_down|lora_A|lora_A\.default|lora\.down|lora_linear_layer\.down)\.weight$"
)
_MAX_HEADER = 100 * 1024 * 1024
_WIDTH_20B = 3072
_WIDTH_21 = 4096


def _header_shapes(path: str | Path) -> dict[str, tuple[int, ...]]:
    """Every tensor's shape, from the file's header alone. Raises ``ValueError`` for a file that cannot be read."""

    try:
        with open(path, "rb") as handle:
            size = int.from_bytes(handle.read(8), "little")
            if not 0 < size <= _MAX_HEADER:
                raise ValueError("not a safetensors file")
            header = json.loads(handle.read(size))
        return {
            str(key): tuple(item["shape"]) for key, item in header.items() if key != "__metadata__"
        }
    except (OSError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("not a readable safetensors file") from exc


def _attention_widths(shapes: dict[str, tuple[int, ...]]) -> set[int]:
    return {shape[-1] for key, shape in shapes.items() if shape and _ATTENTION_INPUT.search(key)}


def _proves_21(record: Any) -> tuple[str, str] | None:
    """A file labelled ``Qwen`` or ``qwen_image_2`` (no model named) is a 2.1 LoRA when its layers are 4096 wide.

    There is no such proof for 20B: the Edit and Layered models are other models of the same shape.
    """

    if not any(
        _squash(raw) in ("qwen", _TRAINER_LABEL) for _source, raw in _evidence_items(record)
    ):
        return None
    for location in getattr(record, "locations", None) or ():
        path = getattr(location, "path", None)
        if path is None:
            continue
        try:
            widths = _attention_widths(_header_shapes(path))
        except ValueError:
            continue
        return ("file_header", f"{_WIDTH_21} wide") if widths == {_WIDTH_21} else None
    return None


#: ``Qwen/Qwen-Image`` is the 20B model's published name. A bare ``Qwen`` does not say which model is meant, and the Edit and
#: Layered models are other models of the same shape: all of those are unverified, never accepted on the name alone.
QWEN_IMAGE_20B_RULE = LoraFitRule(
    label="Qwen-Image 20B",
    values=frozenset({"qwenimage", "qwen/qwenimage", "qwenimage20b"}),
    normalize=_squash,
    names_other=_not_20b,
    registry_family=ModelFamily.QWEN_IMAGE,
    remedy=_remedy("Qwen-Image"),
)
#: Normal and Turbo are the same transformer, so one adapter format fits both.
QWEN_IMAGE_21_RULE = LoraFitRule(
    label="Qwen-Image 2.1",
    values=frozenset(
        {"qwen21", "qwenimage21", "qwen/qwenimage21", "qwenimage21turbo", "qwen/qwenimage21turbo"}
    ),
    normalize=_squash,
    names_other=_not_21,
    registry_family=ModelFamily.QWEN_IMAGE,
    remedy=_remedy("Qwen-Image-2.1"),
    file_proof=_proves_21,
)


def is_step_lora(name: Any) -> bool:
    """Whether a LoRA name is the step file a profile adds by itself (never the operator's to pick)."""

    stem = PureWindowsPath(str(name or "")).name.lower().removesuffix(".safetensors")
    return stem == QWEN_IMAGE_LIGHTNING_8_STEP.lora.filename.lower().removesuffix(".safetensors")


def qwen_lora_rule(profile: QwenImageProfile) -> LoraFitRule:
    return QWEN_IMAGE_20B_RULE if profile.structural_transformer else QWEN_IMAGE_21_RULE


def strip_lora_tags(prompt: str) -> str:
    """The text the encoder gets. A prompt without a tag comes back unchanged, byte for byte."""

    text = str(prompt or "")
    if _LORA_TAG.search(text) is None:
        return text
    return re.sub(r"[ \t]{2,}", " ", _LORA_TAG.sub(" ", text)).strip(" ,\t\r\n")


def qwen_lora_selection(
    profile: QwenImageProfile,
    prompt: str,
    resolver: LoraResolver | None = None,
    declared: Sequence[tuple[str, float]] = (),
) -> tuple[list[str], tuple[KleinLoraDecision, ...], tuple[LoraTag, ...]]:
    """Problems, decisions and tags of a prompt; nothing for a version that takes no LoRA. Nothing is dropped."""

    if not profile.max_loras or (not declared and _LORA_TAG.search(str(prompt or "")) is None):
        return [], (), ()
    problems, decisions, tags = evaluate_klein_loras(
        max_loras=profile.max_loras,
        prompt=prompt,
        declared=declared,
        resolver=resolver or RegistryLoraResolver(),
        rule=qwen_lora_rule(profile),
    )
    problems = [problem.replace("Forge", "ComfyUI") for problem in problems]
    names = [tag.name.lower() for tag in tags]
    fast = profile.fast
    problems.extend(
        f"LoRA '{name}' is the {fast.steps}-step file StableNew adds by itself: "
        f"remove it and choose {fast.steps} steps"
        for name in dict.fromkeys(names)
        if fast is not None and is_step_lora(name)
    )
    problems.extend(
        f"LoRA '{name}' is requested more than once"
        for name in sorted({name for name in names if names.count(name) > 1})
    )
    return problems, decisions, tags


def lora_shape_problem(profile: QwenImageProfile, path: str | Path) -> str:
    """Why this file's layers cannot be added to the profile's model ("" when they can). Reads the header only."""

    expected = _WIDTH_20B if profile.structural_transformer else _WIDTH_21
    label = qwen_lora_rule(profile).label
    try:
        shapes = _header_shapes(path)
    except ValueError:
        return "its file cannot be read as a .safetensors LoRA"
    if not any(_BLOCK.search(key) for key in shapes):
        return f"its file has no layers that {label} has"
    other = _attention_widths(shapes) - {expected}
    if other:
        return f"its layers are {max(other)} wide and {label} needs {expected}"
    return ""


__all__ = [
    "QWEN_IMAGE_20B_RULE",
    "QWEN_IMAGE_21_RULE",
    "is_step_lora",
    "lora_shape_problem",
    "qwen_lora_rule",
    "qwen_lora_selection",
    "strip_lora_tags",
]
