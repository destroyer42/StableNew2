"""Negative words of a pack that names Forge's Klein file while ComfyUI makes the picture (KLEIN-FORGE-NAME-NEGATIVE).

Forge's Klein takes no negative prompt, ComfyUI's twin does. The compiler renames the job to the twin only after its
words are written (``on_fixed_engine``), so the words are kept for the model that will run. "Automatic" picks the
engine later still, from the finished job, so ``build_for_engine`` compiles such a prompt with ComfyUI's words first and
keeps the jobs only when ComfyUI was really picked for all of them (LORA-FITS-LEFT).
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Callable, Mapping
from typing import Any

from src.image_backends.comfy_klein_profile import klein_comfy_twin
from src.image_backends.forge_klein_profile import model_profile_for_model
from src.image_backends.image_backend_types import (
    COMFY_IMAGE_BACKEND_ID,
    configured_image_backend_id,
    resolve_image_backend_id,
)
from src.image_backends.model_backend_routing import required_backend_for_model
from src.image_backends.model_policy import FAMILY_FLUX2_KLEIN
from src.pipeline import image_engine_choice
from src.pipeline.image_engine_choice import image_engine_is_automatic, names_image_engine
from src.pipeline.njr_core_v26 import thaw_json

log = logging.getLogger(__name__)


def comfy_twin_name(
    model: str | None, source_config: Mapping[str, Any], loras: Any, *, for_comfy: bool = False
) -> str | None:
    """The ComfyUI model whose word rules apply, or ``None`` when the job keeps its own model's.

    ``for_comfy``: under Automatic, answer as if ComfyUI is picked. Automatic sends a job with a LoRA to Forge, so such a
    job keeps its own model's rules there; with ComfyUI fixed it gets ComfyUI's, and its LoRA is chosen by them too.
    """

    name = str(model or "")
    if "klein" not in name.lower() or required_backend_for_model(name) is not None:
        return None
    options = source_config.get("backend_options")
    if names_image_engine(options):
        engine = resolve_image_backend_id(options)
    elif image_engine_is_automatic():
        if loras or not for_comfy:
            return None
        engine = COMFY_IMAGE_BACKEND_ID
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

    twin = comfy_twin_name(
        model, source_config, loras, for_comfy=getattr(evidence, "words_for_comfy", False)
    )
    return evidence.policy_for_job(twin or model, source_config), twin


def _automatic_may_pick_comfy(
    model: str | None, source_config: Mapping[str, Any], loras: Any
) -> bool:
    """Whether a prompt is worth compiling with ComfyUI's words: Automatic decides, and Klein is proven there."""

    proven = image_engine_choice.ProvenFeature(
        FAMILY_FLUX2_KLEIN, "txt2img", image_engine_choice.BASE
    )
    return (
        proven in image_engine_choice.PROVEN_ON_COMFYUI
        and not names_image_engine(source_config.get("backend_options"))
        and image_engine_is_automatic()
        and comfy_twin_name(model, source_config, loras, for_comfy=True) is not None
    )


def build_for_engine(
    build: Callable[..., list[Any]], prompt: Any, evidence: Any, model: str | None
) -> list[Any]:
    """The jobs of one prepared prompt, with the words the engine that makes the picture takes.

    A negative prompt that is not proven on ComfyUI sends the first try to Forge; the prompt is then compiled with
    Forge's words, as every prompt was before, and the adaptation note says what those rules left out.
    """

    if _automatic_may_pick_comfy(model, prompt.source_config, prompt.intent.loras):
        evidence.words_for_comfy = True
        try:
            trial = copy.deepcopy(prompt)
            records = build(trial.entry, evidence=evidence, prepared=trial)
        except (ValueError, RuntimeError, LookupError) as error:
            log.info("ComfyUI's words do not fit this job: %s", error)
            records = []
        finally:
            evidence.words_for_comfy = False
        if records and all(
            resolve_image_backend_id(thaw_json(record.workload.backend_options))
            == COMFY_IMAGE_BACKEND_ID
            for record in records
        ):
            return records
    return build(prompt.entry, evidence=evidence, prepared=prompt)


def restore_negative(projected: dict[str, Any], before: Mapping[str, Any]) -> dict[str, Any]:
    """``projected`` (Forge's view of the job) with the negative words it had before the projection."""

    if "negative_prompt" in before:
        projected["negative_prompt"] = before["negative_prompt"]
    section, earlier = projected.get("txt2img"), before.get("txt2img")
    if isinstance(section, dict) and isinstance(earlier, Mapping) and "negative_prompt" in earlier:
        section["negative_prompt"] = earlier["negative_prompt"]
    return projected
