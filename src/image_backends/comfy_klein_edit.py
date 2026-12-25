"""COMFY-KLEIN-EDIT part 2: the reference pictures of a Klein 4B edit on ComfyUI (pure contracts plus file hashing).

An edit job is one ``img2img`` stage on profile version 4 or 6 (6 takes any size FLUX.2 does). Its stage configuration carries ``klein_references``: one or two
files in a fixed order, each with the SHA-256 and size it had when the item was made. The first is the picture being edited,
it is also the job's only input picture and it sets the output size. The second is kept out of the job's input pictures,
because the runner makes one output for each of those.

As on Forge, the whole picture is made anew (denoise 1.0): the references steer it, they are not painted over. There is no
LoRA, negative prompt, mask or resize with an edit.
"""

from __future__ import annotations

import hashlib
import os
import struct
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_EDIT_PROFILE,
    KLEIN_EDIT_STAGES,
    KleinComfyProfile,
    KleinComfyProfileError,
    frozen_klein_comfy_profile,
    validate_klein_comfy_config,
)
from src.image_backends.forge_klein_profile import MODE_SINGLE_REFERENCE_EDIT
from src.image_backends.image_backend_types import resolve_image_backend_id
from src.image_backends.size_range import size_allowed, size_refusal

KLEIN_REFERENCES_KEY = "klein_references"
MODE_TWO_REFERENCE_EDIT = "two_reference_edit"
KLEIN_EDIT_DENOISE = 1.0
#: Keys of the edit's own stage that the text-to-image check does not know.
_EDIT_KEYS = frozenset({KLEIN_REFERENCES_KEY, "denoising_strength", "extra"})
_MASK_KEYS = ("mask_image_path", "mask_path", "image_edit_inputs")


@dataclass(frozen=True, slots=True)
class KleinReference:
    path: str
    sha256: str
    width: int
    height: int

    @property
    def name(self) -> str:
        return Path(self.path).name

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "sha256": self.sha256,
            "width": self.width,
            "height": self.height,
        }


def edit_mode(references: Sequence[Any]) -> str:
    return MODE_TWO_REFERENCE_EDIT if len(references) == 2 else MODE_SINGLE_REFERENCE_EDIT


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def freeze_reference(profile: KleinComfyProfile, path: str | Path, label: str) -> KleinReference:
    """The file as it is now; refuses one that is missing, unreadable or not one of the model's sizes."""

    from PIL import Image, ImageOps

    source = Path(path)
    if not source.is_file():
        raise KleinComfyProfileError(f"The {label} was not found: {source}")
    try:
        with Image.open(source) as image:
            # ComfyUI turns a photo upright by its EXIF note before it uses it, so the upright size is the real one.
            width, height = ImageOps.exif_transpose(image).size
    except (
        OSError,
        ValueError,
        SyntaxError,
        struct.error,
        Image.DecompressionBombError,
    ) as exc:  # what Pillow raises
        raise KleinComfyProfileError(f"Cannot read the {label} '{source}': {exc}") from exc
    _check_size(profile, width, height, label)
    return KleinReference(str(source), file_sha256(source), int(width), int(height))


def _check_size(profile: KleinComfyProfile, width: Any, height: Any, label: str) -> None:
    if not size_allowed(profile.geometries, profile.size_range, width, height):
        reason = size_refusal(profile.geometries, profile.size_range, width, height)
        raise KleinComfyProfileError(f"The {label} does not fit {profile.display_name}: {reason}")


def _parse(profile: KleinComfyProfile, value: Any) -> tuple[KleinReference, ...]:
    if not isinstance(value, Iterable) or isinstance(value, (str, bytes, Mapping)):
        raise KleinComfyProfileError(
            f"{profile.display_name} edits a picture only as an explicit edit with its frozen reference pictures"
        )
    entries = list(value)
    if not 1 <= len(entries) <= profile.max_references:
        raise KleinComfyProfileError(
            f"{profile.display_name} takes one to {profile.max_references} reference pictures"
        )
    found: list[KleinReference] = []
    for position, entry in enumerate(entries, 1):
        item = entry if isinstance(entry, Mapping) else {}
        path, sha256 = str(item.get("path") or ""), str(item.get("sha256") or "").lower()
        if not path or len(sha256) != 64:
            raise KleinComfyProfileError(
                f"Reference picture {position} has no frozen file and SHA-256; nothing is edited unverified"
            )
        width, height = item.get("width"), item.get("height")
        _check_size(profile, width, height, f"reference picture {position}")
        found.append(KleinReference(path, sha256, int(str(width)), int(str(height))))
    return tuple(found)


def klein_edit_references(
    profile: KleinComfyProfile,
    stage: Mapping[str, Any],
    *,
    input_paths: Sequence[Any],
    prompt: str,
    negative: str = "",
    declared_loras: Any = None,
) -> tuple[KleinReference, ...]:
    """Check one frozen edit stage and return its references in order. Reads no file."""

    name = profile.display_name
    if not profile.max_references:
        raise KleinComfyProfileError(f"{name} v{profile.version} supports only txt2img")
    if declared_loras or "<lora:" in prompt.lower():
        raise KleinComfyProfileError(f"{name} takes no LoRA with an edit")
    if negative.strip():
        raise KleinComfyProfileError(f"{name} takes no negative prompt with an edit")
    extra = stage.get("extra")
    merged = {**stage, **(extra if isinstance(extra, Mapping) else {})}
    if any(merged.get(key) for key in _MASK_KEYS):
        raise KleinComfyProfileError(f"{name} takes no mask with an edit")
    for section in (stage, extra if isinstance(extra, Mapping) else {}):
        validate_klein_comfy_config(
            profile, {key: value for key, value in section.items() if key not in _EDIT_KEYS}
        )
        denoise = section.get("denoising_strength")
        if denoise is not None and float(denoise) != KLEIN_EDIT_DENOISE:
            raise KleinComfyProfileError(f"{name} edits at denoise {KLEIN_EDIT_DENOISE:g} only")
    references = _parse(profile, merged.get(KLEIN_REFERENCES_KEY))
    first = references[0]
    if [_path_key(path) for path in input_paths] != [_path_key(first.path)]:
        raise KleinComfyProfileError(
            f"{name} edits exactly one input picture, and it must be the job's first reference picture"
        )
    for key, expected in (("width", first.width), ("height", first.height)):
        if merged.get(key) not in (None, expected):
            raise KleinComfyProfileError(f"{name} makes an edit at the edited picture's own size")
    return references


def _path_key(path: Any) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def verify_reference_files(references: Sequence[KleinReference]) -> None:
    """Every file must still be exactly the one the item was made with."""

    for position, reference in enumerate(references, 1):
        path = Path(reference.path)
        if not path.is_file():
            raise KleinComfyProfileError(
                f"Reference picture {position} is missing: {reference.name}"
            )
        actual = file_sha256(path)
        if actual != reference.sha256:
            raise KleinComfyProfileError(
                f"Reference picture {position} ({reference.name}) changed after the job was made (frozen SHA-256 "
                f"{reference.sha256}, current {actual}); nothing was edited"
            )


def runs_klein_edit(backend_options: Any, stages: Iterable[str]) -> bool:
    """Whether ComfyUI runs these stages as a Klein edit: the one exception to its text-to-image-only stage list.

    Only a frozen edit profile on ComfyUI counts, so no other model's work on an existing picture moves there.
    """

    if tuple(stages) != KLEIN_EDIT_STAGES or not isinstance(backend_options, Mapping):
        return False
    try:
        profile = frozen_klein_comfy_profile(backend_options)
    except KleinComfyProfileError:
        return False
    return (
        profile is not None
        and bool(profile.max_references)
        and resolve_image_backend_id(backend_options) == profile.backend_id
    )


def klein_comfy_edit_config(references: Sequence[KleinReference]) -> dict[str, Any]:
    """The complete, frozen reprocess configuration of one edit on ComfyUI (the twin of Forge's ``klein_edit_config``)."""

    profile = KLEIN_COMFY_EDIT_PROFILE
    recipe = {
        "model": profile.model_name,
        "steps": profile.steps,
        "cfg_scale": profile.cfg_scale,
        "sampler_name": profile.sampler,
        "scheduler": profile.scheduler,
        "width": references[0].width,
        "height": references[0].height,
    }
    return {
        **recipe,
        "img2img": {
            **recipe,
            "denoising_strength": KLEIN_EDIT_DENOISE,
            KLEIN_REFERENCES_KEY: [reference.to_dict() for reference in references],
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
    "KLEIN_REFERENCES_KEY",
    "MODE_TWO_REFERENCE_EDIT",
    "KleinReference",
    "edit_mode",
    "file_sha256",
    "freeze_reference",
    "klein_comfy_edit_config",
    "klein_edit_references",
    "runs_klein_edit",
    "verify_reference_files",
]
