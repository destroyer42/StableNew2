"""Upscaler requests of the WebUI client beyond one picture: the scoped tile size and shared requests."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import requests

from src.utils import get_logger
from src.utils.retry_policy_v2 import UPSCALE_RETRY_POLICY

logger = get_logger(__name__)


class UpscalerRequestsMixin:
    """Part of ``SDWebUIClient``; the options gate and the HTTP call are the client's own."""

    _await_options_write_allowed: Any
    _request_context: Any
    get_options: Any
    _unavailable_upscaler_reason: Any

    #: Whether the extras endpoint applies the face restore visibilities (Forge accepts and ignores them).
    extras_face_restore_supported = True

    @contextmanager
    def scoped_upscaler_tile(self, tile_size: int) -> Iterator[str | None]:
        """Run the body with this upscaler tile size, then put the engine's own back.

        The extras endpoint takes no tile size, so the engine's option is written around the request. Yields ``None``
        when it applies, else why it does not; the body runs either way.
        """

        try:
            options = self.get_options()
        except (RuntimeError, ValueError, requests.RequestException) as exc:
            yield f"the engine's options could not be read ({exc})"
            return
        before = {key: options[key] for key in ("ESRGAN_tile", "DAT_tile") if key in options}
        if not before:
            yield "this engine has no tile size option"
            return
        if all(value == tile_size for value in before.values()):
            yield None
            return
        refused = self._write_tile_options(dict.fromkeys(before, tile_size))
        try:
            yield refused
        finally:
            # Also after a failed write: it may have reached the engine.
            if problem := self._write_tile_options(before):
                logger.warning(
                    "Could not put the engine's tile size back to %s: %s", before, problem
                )

    def _write_tile_options(self, values: dict[str, Any]) -> str | None:
        can_send, reason = self._await_options_write_allowed()
        if not can_send:
            return f"the engine's options may not be written now ({reason})"
        try:
            with self._request_context(
                "post", "/sdapi/v1/options", json=values, timeout=15
            ) as response:
                return None if response is not None else "the engine did not take the tile size"
        except (RuntimeError, requests.RequestException) as exc:
            return f"the engine did not take the tile size ({exc})"

    def upscale_images(
        self,
        images_base64: list[str],
        upscaler: str,
        upscaling_resize: float,
        gfpgan_visibility: float = 0.0,
        codeformer_visibility: float = 0.0,
        codeformer_weight: float = 0.5,
        timeout: float = 300.0,
    ) -> list[str]:
        """Upscale several pictures in one request, in order. Raises unless every picture came back."""

        if unavailable := self._unavailable_upscaler_reason(upscaler):
            raise ValueError(unavailable)
        payload = {
            "resize_mode": 0,
            "upscaling_resize": upscaling_resize,
            "upscaler_1": upscaler,
            "imageList": [
                {"data": f"data:image/png;base64,{image}", "name": f"{index}.png"}
                for index, image in enumerate(images_base64)
            ],
            "gfpgan_visibility": gfpgan_visibility,
            "codeformer_visibility": codeformer_visibility,
            "codeformer_weight": codeformer_weight,
        }
        with self._request_context(
            "post",
            "/sdapi/v1/extra-batch-images",
            json=payload,
            stage="upscale",
            policy=UPSCALE_RETRY_POLICY,
            timeout=timeout,
        ) as response:
            data = response.json() if response is not None else {}
        images = data.get("images") if isinstance(data, dict) else None
        if not isinstance(images, list) or len(images) != len(images_base64):
            raise ValueError("the engine did not return one picture for each input")
        return images
