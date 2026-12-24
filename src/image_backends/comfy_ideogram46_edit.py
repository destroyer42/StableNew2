"""IMG-IDEOGRAM46-EDIT: the one source picture of an Ideogram 4.6 edit on ComfyUI (pure contracts plus file hashing).

An edit job is one ``img2img`` stage on profile version 3. Its stage configuration carries ``ideogram46_source``: the file,
with the SHA-256 and size it had when the item was made. It is also the job's only input picture and sets the output size.
The whole picture is made anew (the source steers it) and Snapback, where this ComfyUI has it, puts the unchanged pixels
back. There is no LoRA, negative prompt, mask or second picture with an edit.
"""

from __future__ import annotations

import os
import struct
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.image_backends.comfy_ideogram46_profile import (
    IDEOGRAM46_EDIT_PROFILE,
    IDEOGRAM46_EDIT_STAGES,
    Ideogram46Profile,
    Ideogram46ProfileError,
    frozen_ideogram46_profile,
    validate_ideogram46_config,
)
from src.image_backends.comfy_klein_edit import KleinReference, file_sha256, runs_klein_edit
from src.image_backends.comfy_qwen_edit import runs_qwen_edit
from src.image_backends.ideogram4_caption import is_authored_caption
from src.image_backends.image_backend_types import resolve_image_backend_id

IDEOGRAM46_EDIT_METADATA_KEY = "ideogram46_single_reference_edit"
IDEOGRAM46_SOURCE_KEY = "ideogram46_source"
IDEOGRAM46_EDIT_DENOISE = 1.0
#: The reference grid: the graph makes the edit at the source size floored to this multiple.
EDIT_MULTIPLE = 32
EDIT_MIN_SIDE = 256
EDIT_MAX_SIDE = 1536
#: The model holds the source and the result at once, so half of the largest text-to-image size the trial ran (1536x1536).
EDIT_MAX_PIXELS = 1536 * 1536 // 2
#: Said wherever the edit is offered.
EDIT_LIMITS_TEXT = f"sides from {EDIT_MIN_SIDE} to {EDIT_MAX_SIDE} pixels and at most {EDIT_MAX_PIXELS / 1e6:.2f} megapixels"
#: Keys of the edit's own stage that the text-to-image check does not know.
_EDIT_KEYS = frozenset({IDEOGRAM46_SOURCE_KEY, "denoising_strength", "extra", "width", "height"})
_MASK_KEYS = ("mask_image_path", "mask_path", "image_edit_inputs")


def check_edit_size(profile: Ideogram46Profile, width: Any, height: Any) -> tuple[int, int]:
    whole = type(width) is int and type(height) is int
    if (
        not whole
        or min(width, height) < EDIT_MIN_SIDE
        or max(width, height) > EDIT_MAX_SIDE
        or width * height > EDIT_MAX_PIXELS
    ):
        raise Ideogram46ProfileError(
            f"The picture to edit is {width}x{height}; {profile.display_name} edits pictures with {EDIT_LIMITS_TEXT}."
        )
    return width, height


def check_edit_instruction(profile: Ideogram46Profile, prompt: Any) -> str:
    text = str(prompt or "").strip()
    if not text:
        raise Ideogram46ProfileError(
            "Describe the edit: the Ideogram 4.6 edit instruction is empty."
        )
    if "<lora:" in text.lower():
        raise Ideogram46ProfileError(f"{profile.display_name} takes no LoRA with an edit.")
    if is_authored_caption(text):
        raise Ideogram46ProfileError(
            "Describe the edit in plain words: an Ideogram 4.6 edit takes no JSON caption."
        )
    return text


def freeze_edit_source(profile: Ideogram46Profile, path: str | Path) -> KleinReference:
    """The picture as it is now; refuses one that is missing, unreadable or outside the edit's sizes."""

    from PIL import Image, ImageOps

    source = Path(path)
    if not source.is_file():
        raise Ideogram46ProfileError(f"The picture to edit was not found: {source.name}")
    try:
        with Image.open(source) as image:
            # ComfyUI turns a photo upright by its EXIF note before it uses it, so the upright size is the real one.
            width, height = ImageOps.exif_transpose(image).size
    except (OSError, ValueError, SyntaxError, struct.error, Image.DecompressionBombError) as exc:
        raise Ideogram46ProfileError(f"The picture to edit cannot be read: {source.name}") from exc
    check_edit_size(profile, width, height)
    return KleinReference(str(source), file_sha256(source), width, height)


def _path_key(path: Any) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def ideogram46_edit_source(
    profile: Ideogram46Profile,
    stage: Mapping[str, Any],
    *,
    input_paths: Sequence[Any],
    prompt: str,
    negative: str = "",
    declared_loras: Any = None,
) -> KleinReference:
    """Check one frozen edit stage and return its source picture. Reads no file."""

    name = profile.display_name
    if not profile.edits:
        raise Ideogram46ProfileError(f"{name} v{profile.version} supports only txt2img")
    check_edit_instruction(profile, prompt)
    if declared_loras:
        raise Ideogram46ProfileError(f"{name} takes no LoRA with an edit.")
    extra = stage.get("extra")
    extra = extra if isinstance(extra, Mapping) else {}
    merged = {**stage, **extra}
    if any(merged.get(key) for key in _MASK_KEYS):
        raise Ideogram46ProfileError(f"{name} takes no mask with an edit.")
    for section in (stage, extra):
        validate_ideogram46_config(
            profile,
            {key: value for key, value in section.items() if key not in _EDIT_KEYS},
            negative=negative,
        )
        denoise = section.get("denoising_strength")
        if denoise is not None and float(denoise) != IDEOGRAM46_EDIT_DENOISE:
            raise Ideogram46ProfileError(
                f"{name} edits at denoise {IDEOGRAM46_EDIT_DENOISE:g} only"
            )
    frozen = merged.get(IDEOGRAM46_SOURCE_KEY)
    frozen = frozen if isinstance(frozen, Mapping) else {}
    path, sha256 = str(frozen.get("path") or ""), str(frozen.get("sha256") or "").lower()
    if not path or len(sha256) != 64:
        raise Ideogram46ProfileError(
            f"{name} edits a picture only as an explicit edit with its frozen file and SHA-256"
        )
    width, height = check_edit_size(profile, frozen.get("width"), frozen.get("height"))
    if [_path_key(item) for item in input_paths] != [_path_key(path)]:
        raise Ideogram46ProfileError(
            f"{name} edits exactly one input picture, and it must be the one the edit was made for"
        )
    for key, expected in (("width", width), ("height", height)):
        if merged.get(key) not in (None, expected):
            raise Ideogram46ProfileError(f"{name} makes an edit at the picture's own size")
    return KleinReference(path, sha256, width, height)


def edit_source_from_njr(profile: Ideogram46Profile, njr: Any) -> KleinReference:
    if getattr(njr, "positive_embeddings", None) or getattr(njr, "negative_embeddings", None):
        raise Ideogram46ProfileError(f"{profile.display_name} takes no embeddings")
    stage = next(
        (
            s
            for s in getattr(njr, "stage_chain", None) or ()
            if s.stage_type in IDEOGRAM46_EDIT_STAGES and getattr(s, "enabled", False)
        ),
        None,
    )
    if stage is None:
        raise Ideogram46ProfileError(f"{profile.display_name} has no enabled edit stage")
    return ideogram46_edit_source(
        profile,
        stage.to_dict(),
        input_paths=list(getattr(njr, "input_image_paths", None) or ()),
        prompt=str(getattr(njr, "positive_prompt", "") or ""),
        negative=str(getattr(njr, "negative_prompt", "") or ""),
        declared_loras=getattr(njr, "lora_tags", None),
    )


def verify_edit_source(source: KleinReference) -> None:
    """The file must still be exactly the one the edit was made for."""

    path = Path(source.path)
    if not path.is_file():
        raise Ideogram46ProfileError(f"The picture to edit is missing: {source.name}")
    if file_sha256(path) != source.sha256:
        raise Ideogram46ProfileError(
            f"The picture to edit changed after the edit was made, so nothing was edited: {source.name}"
        )


def runs_ideogram46_edit(backend_options: Any, stages: Iterable[str]) -> bool:
    """Whether ComfyUI runs these stages as an Ideogram 4.6 edit; only its frozen edit profile there counts."""

    if tuple(stages) != IDEOGRAM46_EDIT_STAGES or not isinstance(backend_options, Mapping):
        return False
    try:
        profile = frozen_ideogram46_profile(backend_options)
    except Ideogram46ProfileError:
        return False
    return (
        profile is not None
        and profile.edits
        and resolve_image_backend_id(backend_options) == profile.backend_id
    )


def runs_comfy_edit(backend_options: Any, stages: Iterable[str]) -> bool:
    """The exceptions to ComfyUI's text-to-image-only stage list: a frozen Klein, Ideogram 4.6 or Qwen edit."""

    names = tuple(stages)
    return (
        runs_klein_edit(backend_options, names)
        or runs_ideogram46_edit(backend_options, names)
        or runs_qwen_edit(backend_options, names)
    )


def edit_output_size(source: KleinReference, *, snapback: bool) -> tuple[int, int]:
    """Snapback brings the result back to the source's size; without it the result keeps the 32-pixel grid."""

    if snapback:
        return source.width, source.height
    return (
        source.width // EDIT_MULTIPLE * EDIT_MULTIPLE,
        source.height // EDIT_MULTIPLE * EDIT_MULTIPLE,
    )


def ideogram46_edit_config(source: KleinReference) -> dict[str, Any]:
    """The complete, frozen reprocess configuration of one edit."""

    profile = IDEOGRAM46_EDIT_PROFILE
    recipe = {
        "model": profile.model_name,
        "steps": profile.steps,
        "cfg_scale": profile.cfg_scale,
        "sampler_name": profile.sampler,
        "scheduler": profile.scheduler,
        "width": source.width,
        "height": source.height,
    }
    return {
        **recipe,
        "img2img": {
            **recipe,
            "denoising_strength": IDEOGRAM46_EDIT_DENOISE,
            IDEOGRAM46_SOURCE_KEY: source.to_dict(),
        },
        "model_name": profile.model_name,
        "negative_prompt": "",
        "prompt_optimizer": {"enabled": False},
        "pipeline": {
            "txt2img_enabled": False,
            "img2img_enabled": True,
            "apply_global_positive_txt2img": False,
            "apply_global_negative_txt2img": False,
            "apply_global_negative_img2img": False,
            "apply_global_negative_adetailer": False,
            "apply_global_negative_upscale": False,
        },
        "global_positive_prompt": "",
        "global_negative_prompt": "",
        "global_prompt_policy_source": "frozen_njr",
        "backend_options": {
            "image": {"backend_id": profile.backend_id, "model_profile": profile.reference()}
        },
    }


__all__ = [
    "EDIT_LIMITS_TEXT",
    "EDIT_MAX_PIXELS",
    "EDIT_MAX_SIDE",
    "EDIT_MIN_SIDE",
    "IDEOGRAM46_EDIT_METADATA_KEY",
    "IDEOGRAM46_SOURCE_KEY",
    "check_edit_instruction",
    "check_edit_size",
    "edit_output_size",
    "edit_source_from_njr",
    "freeze_edit_source",
    "ideogram46_edit_config",
    "ideogram46_edit_source",
    "runs_comfy_edit",
    "runs_ideogram46_edit",
    "verify_edit_source",
]
