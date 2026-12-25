"""COMFY-FACEPASS row 3: what SDXL img2img on ComfyUI adds to the txt2img leg (Forge's start step, the input picture).

The face pass reuses all of it: a redraw is this img2img with a mask on the latent.
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.image_backends.forge_klein_profile import KleinProfileError

IMG2IMG = "img2img"
ADETAILER = "adetailer"
_PICTURE_CHAINS = (("txt2img",), (IMG2IMG,), ("txt2img", IMG2IMG))
#: The stage chains the SDXL leg runs: a picture chain, the face pass after one, or the face pass on an existing picture.
SDXL_COMFY_CHAINS = (
    *_PICTURE_CHAINS,
    (ADETAILER,),
    *((*chain, ADETAILER) for chain in _PICTURE_CHAINS),
)


class SdxlImg2ImgError(KleinProfileError):
    """Img2img work that the ComfyUI backend cannot run as Forge would (the message says why)."""


def img2img_start_step(steps: int, denoise: float) -> int:
    """The first step Forge runs: it takes ``t + 1`` steps from the end, ``t = int(min(denoise, 0.999) * steps)``."""

    return max(0, steps - int(min(denoise, 0.999) * steps) - 1)


def stage_settings(stage: Mapping[str, Any]) -> dict[str, Any]:
    """The stage's settings with its ``extra`` values on top, as the Forge request reads them."""

    settings = dict(stage or {})
    extra = settings.pop("extra", None)
    if isinstance(extra, Mapping):
        settings.update(extra)
    return settings


def img2img_negative(
    settings: Mapping[str, Any], job_negative: Any, metadata: Mapping[str, Any] | None = None
) -> str:
    """The stage's own negative prompt plus its adjustment.

    Without its own, a job whose ``metadata`` states the prompt steps sends none, as Forge does; an older job keeps
    the job's negative.
    """

    from src.image_backends.comfy_sdxl_prompts import PROMPT_STEPS_KEY

    if (metadata or {}).get(PROMPT_STEPS_KEY) is not None:
        job_negative = ""
    own = settings.get("negative_prompt")
    base = str((job_negative if own is None else own) or "")
    adjust = str(settings.get("negative_adjust") or "").strip()
    return f"{base} {adjust}".strip() if adjust else base


def img2img_problems(settings: Mapping[str, Any]) -> list[str]:
    """What stops this img2img stage from running as Forge would run it (empty when nothing does)."""

    from src.pipeline.image_edit_inputs import KEY

    problems = []
    if any(settings.get(key) for key in ("mask_image_path", "mask_path", KEY)):
        problems.append("masked edits and outpainting need Forge")
    denoise = settings.get("denoising_strength")
    if isinstance(denoise, bool) or not isinstance(denoise, int | float) or not 0 <= denoise <= 1:
        problems.append(f"denoising_strength {denoise!r} must be a number from 0 to 1")
    return problems


def runs_sdxl_img2img(backend_options: Any, model_name: Any, stages: Iterable[str]) -> bool:
    """An SDXL-leg chain with img2img or the face pass, the exception to ComfyUI's text-to-image-only stage list.

    The model's family is not checked here: ``validate_sdxl_comfy_njr`` refuses a checkpoint that is not SDXL.
    """

    from src.image_backends.comfy_sdxl_profile import is_sdxl_comfy_selection
    from src.image_backends.image_backend_types import (
        COMFY_IMAGE_BACKEND_ID,
        resolve_image_backend_id,
    )

    names = tuple(stages)
    return (
        not {IMG2IMG, ADETAILER}.isdisjoint(names)
        and names in SDXL_COMFY_CHAINS
        and resolve_image_backend_id(backend_options) == COMFY_IMAGE_BACKEND_ID
        and is_sdxl_comfy_selection(backend_options, model_name)
    )


@dataclass(frozen=True, slots=True)
class InputPicture:
    path: Path
    sha256: str
    width: int
    height: int

    @property
    def upload_name(self) -> str:
        """Made from the content: ComfyUI keeps one file per name."""

        return f"stablenew_sdxl_{self.sha256[:32]}{self.path.suffix.lower() or '.png'}"

    def evidence(self) -> dict[str, Any]:
        return {"sha256": self.sha256, "width": self.width, "height": self.height}


def inspect_input_picture(path: Any, size: tuple[Any, ...] | None) -> InputPicture:
    """Refuse a picture the two engines would read differently: transparency, a rotation tag, or not ``size`` when given."""

    from PIL import Image

    source = Path(str(path))
    try:
        data = source.read_bytes()
        with Image.open(source) as image:
            width, height = image.size
            rotated = image.getexif().get(0x0112, 1) not in (0, 1)
            clear = "transparency" in image.info or (
                "A" in image.getbands() and image.getchannel("A").getextrema() != (255, 255)
            )
            readable = image.mode in ("RGB", "RGBA", "L", "LA", "P")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise SdxlImg2ImgError(f"The input picture {source.name} cannot be read: {exc}") from exc
    problem = ""
    if size is not None and (width, height) != tuple(size):
        wanted = "x".join(str(side) for side in size)
        problem = f"is {width}x{height}, but the img2img stage asks for {wanted}"
    elif rotated:
        problem = "carries a rotation tag"
    elif clear:
        problem = "has transparent parts"
    elif not readable:
        problem = "is not an 8-bit picture"
    if problem:
        raise SdxlImg2ImgError(
            f"SDXL on the ComfyUI image backend cannot use the input picture {source.name}: it {problem}"
        )
    return InputPicture(source, hashlib.sha256(data).hexdigest(), width, height)


def upload_input_picture(client: Any, picture: InputPicture, temp_root: str | None) -> str:
    """Give ComfyUI the picture and return the name ``LoadImage`` finds it under."""

    folder = Path(tempfile.mkdtemp(prefix="stablenew-sdxl-input-", dir=temp_root))
    try:
        copy = folder / picture.upload_name
        shutil.copyfile(picture.path, copy)
        stored = client.upload_image(copy, expected_sha256=picture.sha256) or {}
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    name = str(stored.get("name") or "").strip()
    if not name:
        raise SdxlImg2ImgError(f"ComfyUI did not accept the input picture {picture.path.name}")
    subfolder = str(stored.get("subfolder") or "").strip().strip("/\\")
    return f"{subfolder}/{name}" if subfolder else name


__all__ = [
    "ADETAILER",
    "IMG2IMG",
    "SDXL_COMFY_CHAINS",
    "InputPicture",
    "SdxlImg2ImgError",
    "img2img_negative",
    "img2img_problems",
    "img2img_start_step",
    "inspect_input_picture",
    "runs_sdxl_img2img",
    "stage_settings",
    "upload_input_picture",
]
