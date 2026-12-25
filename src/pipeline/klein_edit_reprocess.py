"""FLUX.2 Klein single-reference edit as a normal Review/reprocess job (PR-IMG-116).

Review requests the edit explicitly (``ReprocessSourceItem.metadata[KLEIN_EDIT_METADATA_KEY]``); it is
never inferred from an image's name or content. The result is an ordinary immutable reprocess NJR
whose stage chain is exactly ``img2img`` on ``forge_webui``, frozen to the newest Klein profile and carrying
exactly one source image. There is no multi-reference and no ``ImageStitch Integrated`` payload.

An item can ask for ComfyUI instead (COMFY-KLEIN-EDIT part 2): its request is then the mapping
``{"engine": "comfyui"}``, with ``"second_reference": path`` for a second reference picture. Every other request stays on
Forge, unchanged.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.image_backends.comfy_klein_edit import (
    edit_mode,
    freeze_reference,
    klein_comfy_edit_config,
    klein_edit_references,
)
from src.image_backends.comfy_klein_profile import KLEIN_COMFY_EDIT_PROFILE, KLEIN_EDIT_STAGES
from src.image_backends.forge_klein_profile import (
    KLEIN_EDIT_METADATA_KEY,
    MODE_SINGLE_REFERENCE_EDIT,
    KleinProfileError,
    klein_edit_config,
    latest_klein_profile,
    validate_klein_intent,
)
from src.image_backends.image_backend_types import (
    COMFY_IMAGE_BACKEND_ID,
    FORGE_IMAGE_BACKEND_ID,
    configured_image_backend_id,
)

if TYPE_CHECKING:
    from src.pipeline.reprocess_builder import ReprocessSourceItem


def is_klein_edit_item(item: Any) -> bool:
    metadata = getattr(item, "metadata", None)
    return isinstance(metadata, dict) and bool(metadata.get(KLEIN_EDIT_METADATA_KEY))


#: Said wherever the edit on Forge is offered.
_SIZES = latest_klein_profile().size_range
assert _SIZES is not None  # versions 1 and 2 have only their two listed sizes
KLEIN_EDIT_LIMITS_TEXT = _SIZES.describe()


def _image_size(path: Path) -> tuple[int, int]:
    from PIL import Image

    try:
        with Image.open(path) as image:
            return int(image.width), int(image.height)
    except Exception as exc:
        raise KleinProfileError(f"Cannot read the source image '{path}': {exc}") from exc


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _comfy_request(item: Any) -> Mapping[str, Any] | None:
    """The item's request when it asks for ComfyUI; ``None`` for Forge, which has no second reference picture."""

    request = item.metadata.get(KLEIN_EDIT_METADATA_KEY) if item.metadata else None
    if not isinstance(request, Mapping):
        return None
    engine = str(request.get("engine") or FORGE_IMAGE_BACKEND_ID)
    if engine == COMFY_IMAGE_BACKEND_ID:
        return request
    if engine != FORGE_IMAGE_BACKEND_ID:
        raise KleinProfileError(f"A Klein edit runs on Forge or ComfyUI, not on '{engine}'.")
    if request.get("second_reference"):
        raise KleinProfileError("A second reference picture needs ComfyUI; Forge edits from one.")
    return None


def _prepare_comfy_edit_item(
    item: ReprocessSourceItem, stages: list[str], request: Mapping[str, Any]
) -> tuple[ReprocessSourceItem, dict[str, Any]]:
    """Freeze one ComfyUI edit: both files, their hashes and their order."""

    profile = KLEIN_COMFY_EDIT_PROFILE
    if tuple(stages) != KLEIN_EDIT_STAGES:
        raise KleinProfileError(f"{profile.display_name} edits a picture with img2img only.")
    prompt = str(item.prompt or "")
    if not prompt.strip():
        raise KleinProfileError("Describe the edit: the Klein edit prompt is empty.")
    if item.image_edit is not None:
        raise KleinProfileError(f"{profile.display_name} takes no mask with an edit.")
    references = [freeze_reference(profile, item.input_image_path, "picture to edit")]
    second = request.get("second_reference")
    if second:
        references.append(freeze_reference(profile, str(second), "second reference picture"))
    config = klein_comfy_edit_config(references)
    klein_edit_references(
        profile, config["img2img"], input_paths=[item.input_image_path], prompt=prompt
    )
    first = references[0]
    metadata = dict(item.metadata or {})
    metadata[KLEIN_EDIT_METADATA_KEY] = {
        "engine": COMFY_IMAGE_BACKEND_ID,
        "model_profile": profile.reference(),
        "mode": edit_mode(references),
        "source_image_name": first.name,
        "source_image_sha256": first.sha256,
        "source_width": first.width,
        "source_height": first.height,
        **(
            {
                "second_reference": references[1].path,
                "second_reference_sha256": references[1].sha256,
            }
            if second
            else {}
        ),
    }
    frozen = replace(
        item,
        negative_prompt="",
        model=profile.model_name,
        vae=None,
        config={},
        metadata=metadata,
        image_edit=None,
    )
    return frozen, config


def check_klein_edit_source(
    source: Path, stages: list[str], *, backend_id: str | None = None
) -> tuple[int, int]:
    """The size of a picture the edit on Forge can take, or ``KleinProfileError`` with every reason it cannot.

    The engine is the configured one: this edit never picks another by itself.
    """

    profile = latest_klein_profile()
    if not source.is_file():
        raise KleinProfileError(f"Source image not found: {source}")
    width, height = _image_size(source)
    validate_klein_intent(
        profile,
        backend_id=backend_id or configured_image_backend_id(),
        stage_names=stages,
        model_name=profile.transformer.filename,
        sampler=profile.sampler,
        scheduler=profile.scheduler,
        steps=profile.steps,
        cfg_scale=profile.cfg_scale,
        width=width,
        height=height,
        negative_prompt="",
    )
    return width, height


def prepare_klein_edit_item(
    item: ReprocessSourceItem,
    stages: list[str],
    *,
    backend_id: str | None = None,
) -> tuple[ReprocessSourceItem, dict[str, Any]]:
    """Return the frozen item and reprocess config for one Klein edit, or raise ``KleinProfileError``.

    Validation runs here so the operator gets the reason in the Review dialog before anything is queued.
    """

    comfy = _comfy_request(item)
    if comfy is not None:
        return _prepare_comfy_edit_item(item, stages, comfy)
    profile = latest_klein_profile()
    source = Path(item.input_image_path)
    width, height = check_klein_edit_source(source, stages, backend_id=backend_id)
    if not str(item.prompt or "").strip():
        raise KleinProfileError("Describe the edit: the Klein edit prompt is empty.")
    metadata = dict(item.metadata or {})
    metadata[KLEIN_EDIT_METADATA_KEY] = {
        "model_profile": profile.reference(),
        "mode": MODE_SINGLE_REFERENCE_EDIT,
        "source_image_name": source.name,
        "source_image_sha256": _sha256(source),
        "source_width": width,
        "source_height": height,
    }
    frozen = replace(
        item,
        negative_prompt="",
        model=profile.transformer.filename,
        vae=None,
        config={},
        metadata=metadata,
        image_edit=None,
    )
    return frozen, klein_edit_config(width=width, height=height)


__all__ = [
    "KLEIN_EDIT_LIMITS_TEXT",
    "check_klein_edit_source",
    "is_klein_edit_item",
    "prepare_klein_edit_item",
]
