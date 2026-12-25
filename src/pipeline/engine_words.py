"""Negative words of a pack that names Forge's Klein file while ComfyUI makes the picture (KLEIN-FORGE-NAME-NEGATIVE).

Forge's Klein takes no negative prompt, ComfyUI's twin does. The compiler renames the job to the twin only after its
words are written (``on_fixed_engine``), so the words are kept for the model that will run. "Automatic" picks the
engine later still and is not covered.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.image_backends.comfy_klein_profile import klein_comfy_twin
from src.image_backends.forge_klein_profile import model_profile_for_model
from src.image_backends.image_backend_types import (
    COMFY_IMAGE_BACKEND_ID,
    configured_image_backend_id,
    resolve_image_backend_id,
)
from src.image_backends.model_backend_routing import required_backend_for_model
from src.pipeline.image_engine_choice import image_engine_is_automatic, names_image_engine


def comfy_twin_name(model: str | None, source_config: Mapping[str, Any], loras: Any) -> str | None:
    """The ComfyUI model whose word rules apply, or ``None`` when the job keeps its own model's.

    A job with a LoRA keeps them: ``on_fixed_engine`` refuses it, and the twin's rules would drop the LoRA instead.
    """

    name = str(model or "")
    if loras or "klein" not in name.lower() or required_backend_for_model(name) is not None:
        return None
    options = source_config.get("backend_options")
    if names_image_engine(options):
        engine = resolve_image_backend_id(options)
    elif image_engine_is_automatic():
        return None
    else:
        engine = configured_image_backend_id()
    if engine != COMFY_IMAGE_BACKEND_ID:
        return None
    twin = klein_comfy_twin(name, model_profile_for_model(name))
    return twin.model_name if twin is not None and twin.supports_negative_prompt else None


def words_policy(
    evidence: Any, model: str | None, source_config: Mapping[str, Any], loras: Any
) -> tuple[Any, str | None]:
    """The policy the prompt's words are compiled with, and the ComfyUI twin it came from (``None``: none)."""

    twin = comfy_twin_name(model, source_config, loras)
    return evidence.policy_for_job(twin or model, source_config), twin


def restore_negative(projected: dict[str, Any], before: Mapping[str, Any]) -> dict[str, Any]:
    """``projected`` (Forge's view of the job) with the negative words it had before the projection."""

    if "negative_prompt" in before:
        projected["negative_prompt"] = before["negative_prompt"]
    section, earlier = projected.get("txt2img"), before.get("txt2img")
    if isinstance(section, dict) and isinstance(earlier, Mapping) and "negative_prompt" in earlier:
        section["negative_prompt"] = earlier["negative_prompt"]
    return projected
