"""COMFY-CHOOSER: the one place the "Automatic" picture engine is decided, once, while a job is compiled.

``image_backend_default = "automatic"`` picks ComfyUI only when every feature the job uses is on ``PROVEN_ON_COMFYUI``;
anything unlisted, unknown or unreadable goes to the WebUI engine (Forge, or the operator's A1111 rollback). The record is
stamped with that real engine, never with "automatic", so the queue, hand-over, replay and history need no new case. The
choice and its plain-word reason are saved in ``provenance.metadata[ENGINE_CHOICE_KEY]``.

An engine the job's own options name is a hand pick: the planner does not ask for a choice, and none is made or recorded.
Learning experiments never ask either: their arms must share one engine, so under Automatic they run on the WebUI engine.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Collection, Iterator, Mapping
from dataclasses import replace
from typing import Any, NamedTuple

from src.image_backends.image_backend_types import (
    A1111_IMAGE_BACKEND_ID,
    COMFY_IMAGE_BACKEND_ID,
    FORGE_IMAGE_BACKEND_ID,
    IMAGE_BACKEND_DEFAULT_AUTOMATIC,
    IMAGE_BACKEND_DEFAULT_SETTING,
    configured_webui_image_backend_id,
    normalize_image_backend_default,
    resolve_image_backend_id,
)
from src.image_backends.model_backend_routing import required_backend_for_model
from src.image_backends.model_policy import (
    FAMILY_UNKNOWN,
    RegistryFamilyLookup,
    resolve_model_policy,
)
from src.pipeline.njr_core_v26 import NormalizedJobRecord, WorkloadKind, thaw_json
from src.prompting.lora_syntax import LORA_OR_LYCO, compile_tag

logger = logging.getLogger(__name__)

#: ``provenance.metadata`` key: ``{"mode": "automatic", "engine": <backend id>, "reason": <plain words>}``.
ENGINE_CHOICE_KEY = "image_engine_choice"

#: The feature every enabled stage uses: the plain stage itself.
BASE = "base"


class ProvenFeature(NamedTuple):
    """One thing ComfyUI is proven to do as well as Forge."""

    family: str  # ``model_policy.FAMILY_*``
    stage: str  # ``txt2img``, ``img2img``, ``adetailer``, ``upscale``
    feature: str  # ``BASE`` or a key of ``_FEATURE_WORDS``


#: The proven list. A row is added only with parity evidence (docs/work_packages/COMFY-FIRST_gap_survey.md, section 6).
#: A job needs a row for each stage (``BASE``) and for each feature that stage uses. Before a ControlNet row is added, the
#: PromptPack planner must freeze its units for the chosen engine: today it freezes them for Forge.
PROVEN_ON_COMFYUI: frozenset[ProvenFeature] = frozenset()

_STAGE_WORDS = {
    "txt2img": "text to image",
    "img2img": "image to image",
    "adetailer": "face pass",
    "upscale": "upscale",
}
_FEATURE_WORDS = {
    "lora": "LoRA",
    "embedding": "embedding",
    "negative_prompt": "negative prompt",
    "hires": "hires fix",
    "refiner": "refiner",
    "controlnet": "ControlNet",
    "source_image": "source image",
    "prompt_optimizer": "prompt optimizer",  # only the WebUI path applies it
    "several_images": "several images per job",
    "seed_variation": "seed variation",
    "named_vae": "chosen VAE",
    "hypernetwork": "hypernetwork",
    "extension_scripts": "extension scripts",
}
_ENGINE_WORDS = {FORGE_IMAGE_BACKEND_ID: "Forge", A1111_IMAGE_BACKEND_ID: "A1111"}

#: Switches that say how a job is planned, not what the picture engine must do. Every other switch that is on counts as a
#: feature, so one nobody has listed sends the job to Forge.
_PLANNING_SWITCHES = {"txt2img", "pipeline", "randomization", "randomizer", "matrix"}
_SWITCH_FEATURES = {
    "hr": "hires",
    "hires_fix": "hires",
    "hires": "hires",
    "refiner": "refiner",
    "hypernetworks": "hypernetwork",
    "alwayson_scripts": "extension_scripts",
}
#: Settings that are in use whenever they hold anything at all.
_VALUE_FEATURES = {
    "alwayson_scripts": "extension_scripts",
    "hypernetworks": "hypernetwork",
    "override_settings": "override_settings",
    "styles": "styles",
    "tiling": "tiling",
    "restore_faces": "restore_faces",
}
_COUNT_KEYS = {"images_per_prompt", "batch_size", "n_iter"}
_SEED_VARIATION_KEYS = {"subseed_strength", "seed_resize_from_h", "seed_resize_from_w"}
_NOT_CHOSEN = {"", "none", "automatic", "no vae (model default)"}
_LORA_TAG = compile_tag(LORA_OR_LYCO)
_EMBEDDING_TAG = re.compile(r"<\s*embedding\s*:", re.IGNORECASE)


def image_engine_is_automatic() -> bool:
    """Whether the saved engine setting is "Automatic". An unknown saved value raises, as for every other choice."""

    from src.api.webui_runtime_identity import load_backend_settings

    setting = load_backend_settings().get(IMAGE_BACKEND_DEFAULT_SETTING)
    return normalize_image_backend_default(setting) == IMAGE_BACKEND_DEFAULT_AUTOMATIC


def names_image_engine(backend_options: Any) -> bool:
    """Whether these requested options already name an engine (the rule ``normalize_image_backend_options`` uses)."""

    image = backend_options.get("image") if isinstance(backend_options, Mapping) else None
    return isinstance(image, Mapping) and "backend_id" in image


def recorded_engine_choice(record: NormalizedJobRecord) -> Mapping[str, Any] | None:
    """The saved automatic choice, or ``None`` for a job that had none (every older job)."""

    choice = record.provenance.metadata.get(ENGINE_CHOICE_KEY)
    return choice if isinstance(choice, Mapping) else None


def _text_features(text: Any) -> Iterator[str]:
    if isinstance(text, str) and "<" in text:
        if _LORA_TAG.search(text):
            yield "lora"
        if _EMBEDDING_TAG.search(text):
            yield "embedding"


def _switch_name(key: str) -> str | None:
    for prefix in ("enable_", "use_"):
        if key.startswith(prefix):
            return key.removeprefix(prefix)
    return key.removesuffix("_enabled") if key.endswith("_enabled") else None


def _number(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _section_features(section: Mapping[str, Any]) -> Iterator[str]:
    """The features one configuration section switches on."""

    for raw_key, value in section.items():
        key = str(raw_key).lower()
        yield from _text_features(value)
        if not value or (isinstance(value, Mapping) and value.get("enabled") is False):
            continue
        switch = _switch_name(key)
        if "controlnet" in key or "openpose" in key:
            yield "controlnet"
        elif "lora" in key:
            yield "lora"
        elif key in _VALUE_FEATURES:
            yield _VALUE_FEATURES[key]
        elif key == "hypernetwork":
            if str(value).strip().lower() not in _NOT_CHOSEN:
                yield "hypernetwork"
        elif key in {"vae", "vae_name", "sd_vae"}:
            if str(value).strip().lower() not in _NOT_CHOSEN:
                yield "named_vae"
        elif key in _COUNT_KEYS:
            if _number(value) > 1:
                yield "several_images"
        elif key in _SEED_VARIATION_KEYS:
            if _number(value) > 0:
                yield "seed_variation"
        elif isinstance(value, Mapping):
            if value.get("enabled") and key not in _PLANNING_SWITCHES:
                yield _SWITCH_FEATURES.get(key, key)
        elif switch is not None and switch not in _PLANNING_SWITCHES:
            yield _SWITCH_FEATURES.get(switch, switch)


def features_used(record: NormalizedJobRecord) -> tuple[tuple[str, str], ...]:
    """Every (stage, feature) the job uses, in stage order. Job-wide features belong to the first enabled stage."""

    stages = [stage for stage in record.stages if stage.enabled]
    first = stages[0].stage_type
    workload, provenance = record.workload, record.provenance
    config = thaw_json(workload.config)
    used: list[tuple[str, str]] = [(stage.stage_type, BASE) for stage in stages]
    job_wide: list[str] = [
        *_text_features(workload.positive_prompt),
        *_text_features(workload.negative_prompt),
    ]
    if provenance.lora_tags:
        job_wide.append("lora")
    if provenance.positive_embeddings or provenance.negative_embeddings:
        job_wide.append("embedding")
    if workload.negative_prompt.strip():
        job_wide.append("negative_prompt")
    if workload.input_image_paths:
        job_wide.append("source_image")
    if workload.images_per_prompt > 1 or workload.loop_count > 1:
        job_wide.append("several_images")
    sections = [config, config.get("txt2img"), config.get("pipeline")]
    for section in [*sections, thaw_json(workload.intent_config)]:
        if isinstance(section, Mapping):
            job_wide.extend(_section_features(section))
    used.extend((first, feature) for feature in job_wide)
    for stage in stages:
        used.extend(
            (stage.stage_type, feature) for feature in _section_features(thaw_json(stage.extra))
        )
        if str(stage.vae or "").strip().lower() not in _NOT_CHOSEN:
            used.append((stage.stage_type, "named_vae"))
    return tuple(dict.fromkeys(used))


def _words(stage: str, feature: str) -> str:
    if feature == BASE:
        return _STAGE_WORDS.get(stage, stage)
    return _FEATURE_WORDS.get(feature, feature.replace("_", " "))


def _stamped(record: NormalizedJobRecord, engine: str, reason: str) -> NormalizedJobRecord:
    options = thaw_json(record.workload.backend_options)
    options["image"] = {**(options.get("image") or {}), "backend_id": engine}
    metadata = thaw_json(record.provenance.metadata)
    metadata[ENGINE_CHOICE_KEY] = {"mode": "automatic", "engine": engine, "reason": reason}
    return replace(
        record,
        workload=replace(record.workload, backend_options=options),
        provenance=replace(record.provenance, metadata=metadata),
    )


def _comfy_refusal(record: NormalizedJobRecord) -> str | None:
    """Why ComfyUI itself would refuse this listed job (its own offline admission check), or ``None``."""

    from src.image_backends.comfy_image_backend import ComfyImageBackend

    try:
        ComfyImageBackend().validate_njr_intent(
            record, [stage.stage_type for stage in record.stages if stage.enabled]
        )
    except (ValueError, RuntimeError, LookupError, OSError) as exc:  # a refusal, or a file it could not read
        logger.info("Automatic engine: ComfyUI cannot take the job: %s", exc)
        return str(exc) or type(exc).__name__
    return None


def with_automatic_engine(
    record: NormalizedJobRecord, *, proven: Collection[ProvenFeature] | None = None
) -> NormalizedJobRecord:
    """The record stamped with the engine Automatic picks for it, and the reason. Not a picture job: unchanged."""

    if record.workload_kind is not WorkloadKind.IMAGE:
        return record
    listed = PROVEN_ON_COMFYUI if proven is None else proven
    engine = resolve_image_backend_id(thaw_json(record.workload.backend_options))
    model = record.base_model
    if required_backend_for_model(model) or engine not in {*_ENGINE_WORDS, COMFY_IMAGE_BACKEND_ID}:
        name = "ComfyUI" if engine == COMFY_IMAGE_BACKEND_ID else engine
        return _stamped(record, engine, f"This model runs only on {name}.")
    webui = engine if engine in _ENGINE_WORDS else configured_webui_image_backend_id()
    label = _ENGINE_WORDS.get(webui, webui)
    if (record.workload.backend_options.get("image") or {}).get("model_profile"):
        return _stamped(record, webui, f"This model file runs only on {label}.")
    family = resolve_model_policy(model, family_lookup=RegistryFamilyLookup()).family
    if not family or family == FAMILY_UNKNOWN:
        return _stamped(record, webui, f"{label}, because the model type is not known.")
    missing = [
        _words(stage, feature)
        for stage, feature in features_used(record)
        if ProvenFeature(family, stage, feature) not in listed
    ]
    if missing:
        names = ", ".join(dict.fromkeys(missing))
        return _stamped(
            record,
            webui,
            f"{label}, because this is not proven on ComfyUI yet for this model type: {names}.",
        )
    candidate = _stamped(
        record, COMFY_IMAGE_BACKEND_ID, "ComfyUI, because everything this job uses is proven there."
    )
    refusal = _comfy_refusal(candidate)
    if refusal is not None:
        return _stamped(record, webui, f"{label}, because ComfyUI cannot take this job: {refusal}")
    return candidate


__all__ = [
    "BASE",
    "ENGINE_CHOICE_KEY",
    "PROVEN_ON_COMFYUI",
    "ProvenFeature",
    "features_used",
    "image_engine_is_automatic",
    "names_image_engine",
    "recorded_engine_choice",
    "with_automatic_engine",
]
