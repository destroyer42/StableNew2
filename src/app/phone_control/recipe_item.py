"""What a finished picture was made with, read back to save it as a recipe."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.app.phone_control.plan import ControlContext
from src.app.phone_control.sections_recipes import NEW_PICTURE_TARGETS
from src.pipeline.image_engine_choice import reuse_for_new_picture


def picture_values(
    context: ControlContext, path: Path, target: str
) -> tuple[dict[str, Any], str, str]:
    """What a picture was made with, for ``target``'s keys, its checkpoint and why that was not translated for ComfyUI.

    The seed is the picture's own.
    """

    from src.app.review_gateway_settings import SETTINGS, recorded_values
    from src.utils.reused_model import reused_model_and_vae

    payload = context.host.gateway_recorded(path) if context.host is not None else {}
    values = recorded_values(target if target in SETTINGS else "another_model", payload)
    values.pop("seed", None)
    model, _vae = reused_model_and_vae(payload)
    model, note = str(model or ""), ""
    if target in NEW_PICTURE_TARGETS:  # rework forms work on an existing picture and keep the name
        model, note = reuse_for_new_picture(model, payload or {})
    return values, model, note
