"""An entirely black picture from ComfyUI is a failed one: it is refused, never saved as good.

A damaged model file, a wrong precision or a faulty built-in VAE makes the decoder return "not a number" everywhere,
which ComfyUI saves as black. Such a picture has every channel of every pixel at 3 or less (``black_share``). A dark
night picture always has some pixel above that, so only a share of exactly 1 is refused.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.image_backends.comfy_face_pass import black_share


class ComfyImageExecutionError(RuntimeError):
    """The one dispatched prompt did not produce a valid result (``code`` says why)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def refuse_black_picture(source: Path, request: Any) -> None:
    """Fail a new picture or a picture-to-picture result that is all black (the face pass has its own check)."""

    from PIL import Image

    from src.image_backends.comfy_sdxl_profile import is_sdxl_comfy_selection

    if request.stage_name not in ("txt2img", "img2img"):
        return
    with Image.open(source) as image:
        if black_share(image, Image.new("L", image.size, 255)) < 1.0:
            return
    advice = (
        "Try another VAE or another CLIP skip, or make it on Forge."
        if is_sdxl_comfy_selection(request.backend_options, request.selected_model)
        else "Check this model's files, or try another model."
    )
    raise ComfyImageExecutionError(
        "black_picture",
        "ComfyUI made an entirely black picture, so it was not saved. Likely causes: a damaged model file, a wrong "
        f"precision or a faulty built-in VAE. {advice} ComfyUI's own copy stays in its output folder.",
    )


__all__ = ["ComfyImageExecutionError", "refuse_black_picture"]
