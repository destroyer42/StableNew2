"""Which prompt steps a newly compiled picture job states in its provenance metadata (the compiler core calls this)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from src.image_backends.comfy_sdxl_prompts import PROMPT_STEPS_KEY, PROMPT_STEPS_VERSION
from src.image_backends.image_backend_types import (
    COMFY_IMAGE_BACKEND_ID,
    resolve_image_backend_id,
)


def stamp_prompt_steps(
    metadata: Mapping[str, Any],
    backend_options: Mapping[str, Any],
    model_name: str | None,
    stages: Sequence[str],
) -> dict[str, Any]:
    """``metadata`` with the ComfyUI SDXL prompt steps' version for such a job, and without it for every other one."""

    from src.image_backends.comfy_ideogram46_profile import is_ideogram46_selection
    from src.image_backends.comfy_klein_profile import is_klein_comfy_selection
    from src.image_backends.comfy_sdxl_img2img import ADETAILER, SDXL_COMFY_CHAINS
    from src.image_backends.comfy_sdxl_profile import is_sdxl_comfy_selection
    from src.image_backends.comfy_zimage_profile import is_zimage_comfy_selection

    stamped = {key: value for key, value in metadata.items() if key != PROMPT_STEPS_KEY}
    if (
        tuple(stages) in SDXL_COMFY_CHAINS
        # The face pass alone runs Forge's own prompt steps, marked or not.
        and tuple(stages) != (ADETAILER,)
        and resolve_image_backend_id(backend_options) == COMFY_IMAGE_BACKEND_ID
        and not is_klein_comfy_selection(backend_options, model_name)
        and not is_ideogram46_selection(backend_options, model_name)
        and not is_zimage_comfy_selection(backend_options, model_name)
        and is_sdxl_comfy_selection(backend_options, model_name)
    ):
        stamped[PROMPT_STEPS_KEY] = PROMPT_STEPS_VERSION
    return stamped


__all__ = ["stamp_prompt_steps"]
