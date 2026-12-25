"""What a finished picture was made with, read back to save it as a recipe, and which model a picture recipe is for."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.app.phone_control.plan import ControlContext
from src.app.phone_control.sections_recipes import NEW_PICTURE_TARGETS, model_label
from src.generation_profiles.contract import IDENTITY_EXACT, GenerationProfile, ModelIdentity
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


def same_model(saved: ModelIdentity, current: ModelIdentity) -> bool:
    """An exact model is compared by its profile: its recipes hold a title, a picture names the file."""

    if IDENTITY_EXACT in (saved.kind, current.kind):
        return saved.key == current.key
    return model_label(saved.display_name) == model_label(current.display_name)


def model_title(service: Any, model: str, *recipes: Any) -> str:
    """The model as a person reads it: the first of ``recipes`` that is a picture recipe says it, else its name does."""

    held = next((recipe for recipe in recipes if isinstance(recipe, GenerationProfile)), None)
    identity = held.model if held is not None else service.resolve(model).identity
    return model_label(identity.display_name)
