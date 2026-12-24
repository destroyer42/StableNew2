"""The extras (upscaler model only) request of the ``upscale`` stage: tile size, face restore and shared requests."""

from __future__ import annotations

import base64
import logging
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image
from requests import HTTPError  # type: ignore[import-untyped]

from src.pipeline.card_settings import (
    BATCH_REQUEST_KEY,
    BATCH_RESULTS_KEY,
    BATCH_UPCOMING_KEY,
    FACE_RESTORER_KEY,
    UPSCALER_TILE_KEY,
)

if TYPE_CHECKING:
    from src.pipeline.executor import Pipeline

logger = logging.getLogger("src.pipeline.executor")

#: Pictures in one batch request. All of them are held in memory at both ends.
MAX_BATCH_REQUEST = 8


def _warning(setting: str, reason: str) -> dict[str, Any]:
    logger.warning("Upscale %s had no effect: %s", setting, reason)
    return {"type": "setting_without_effect", "setting": setting, "reasons": [reason]}


def _same_size_inputs(
    self: Pipeline, paths: list[Any], size: tuple[int, int] | None
) -> list[tuple[str, str]]:
    """The next inputs that can share this picture's request: only same-sized ones, as the scale was admitted for it."""

    found: list[tuple[str, str]] = []
    for path in paths:
        if size is None or len(found) >= MAX_BATCH_REQUEST - 1:
            break
        encoded = self._load_image_base64(Path(path))
        if not encoded:
            break
        try:
            with Image.open(BytesIO(base64.b64decode(encoded))) as picture:
                if picture.size != size:
                    break
        except (OSError, ValueError):
            break
        found.append((str(Path(path)), encoded))
    return found


def send_extras_upscale(
    self: Pipeline,
    *,
    config: dict[str, Any],
    input_path: Path,
    image_base64: str,
    size: tuple[int, int] | None,
    request: dict[str, Any],
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Send one picture (or, in batch mode, it and the next ones) and return its response and any warnings.

    ``request`` holds the client's upscale arguments; the face restore choice is written into it, so the caller records
    what was sent.
    """

    warnings: list[dict[str, Any]] = []
    restorer = config.get(FACE_RESTORER_KEY)
    if restorer:
        field = "gfpgan_visibility" if restorer == "GFPGAN" else "codeformer_visibility"
        request[field] = 1.0
        if not getattr(self.client, "extras_face_restore_supported", True):
            warnings.append(
                _warning(
                    "face restore",
                    "Forge repairs faces only when the upscale redraws the picture (img2img mode)",
                )
            )
    held = config.get(BATCH_RESULTS_KEY)
    if held is None:
        held = {}
    waiting = held.pop(str(input_path), None)
    if waiting is not None and waiting[0] == request:
        return {"image": waiting[1]}, warnings
    held.clear()

    tile = config.get(UPSCALER_TILE_KEY)
    scope = self.client.scoped_upscaler_tile(int(tile)) if tile else nullcontext(None)
    with scope as refused:
        if refused:
            warnings.append(_warning("tile size", str(refused)))
        if config.get(BATCH_REQUEST_KEY):
            following = _same_size_inputs(self, list(config.get(BATCH_UPCOMING_KEY) or ()), size)
            if following:
                try:
                    images = self.client.upscale_images(
                        images_base64=[image_base64, *(encoded for _, encoded in following)],
                        timeout=300.0 * (len(following) + 1),
                        **request,
                    )
                except (HTTPError, ValueError) as exc:
                    logger.warning(
                        "The batch upscale of %d pictures failed, sending them one at a time: %s",
                        len(following) + 1,
                        exc,
                    )
                else:
                    for (path, _), image in zip(following, images[1:], strict=True):
                        held[path] = (dict(request), image)
                    return {"image": images[0]}, warnings
        response = self.client.upscale_image(
            image_base64=image_base64, **request, timeout=300.0, raise_on_error=True
        )
    return response, warnings
