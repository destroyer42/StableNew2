"""COMFY-CHOOSER: the one place the "Automatic" picture engine is decided, once, while a job is compiled.

``image_backend_default = "automatic"`` picks ComfyUI only when every feature the job uses is on ``PROVEN_ON_COMFYUI``;
anything unlisted, unknown or unreadable goes to the WebUI engine (Forge, or the operator's A1111 rollback). The record is
stamped with that real engine, never with "automatic", so the queue, hand-over, replay and history need no new case. The
choice and its plain-word reason are saved in ``provenance.metadata[ENGINE_CHOICE_KEY]``.

An engine the job's own options name is a hand pick: the planner does not ask for a choice, and none is made or recorded.
Learning experiments never ask either: their arms must share one engine, so under Automatic they run on the WebUI engine.

With the engine fixed to ComfyUI, a new picture still naming Forge's Klein is renamed to ComfyUI's entry of the same
files, or refused in plain words (``on_fixed_engine``).

Under every setting, ``followup_engine`` moves a stage on an existing picture (upscale, face pass, image to image) off an
engine that cannot run it, unless the operator named that engine for the new job. The SDXL face and hand pass on a
picture whose own record names ComfyUI stays there (owner, 2026-12-25); when ComfyUI would refuse that pass, it goes
to Forge and the reason is saved (``refused_recorded_pass``).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import replace
from typing import Any, NamedTuple

from src.image_backends.backend_capabilities import capabilities_for
from src.image_backends.comfy_ideogram46_edit import runs_comfy_edit
from src.image_backends.comfy_klein_profile import is_klein_comfy_model_name, klein_comfy_twin
from src.image_backends.comfy_sdxl_img2img import ADETAILER, runs_sdxl_img2img
from src.image_backends.comfy_zimage_profile import (
    ZIMAGE_COMFY_FP8_V2,
    runs_zimage_comfy_rework,
    zimage_comfy_twin,
)
from src.image_backends.forge_klein_profile import model_profile_for_model as klein_reference
from src.image_backends.forge_zimage_profile import zimage_profile_for_model
from src.image_backends.image_backend_types import (
    A1111_IMAGE_BACKEND_ID,
    COMFY_IMAGE_BACKEND_ID,
    DIFFUSERS_IMAGE_BACKEND_ID,
    FORGE_IMAGE_BACKEND_ID,
    IMAGE_BACKEND_DEFAULT_AUTOMATIC,
    IMAGE_BACKEND_DEFAULT_SETTING,
    configured_image_backend_id,
    configured_webui_image_backend_id,
    normalize_image_backend_default,
    normalize_image_backend_options,
    resolve_image_backend_id,
)
from src.image_backends.lora_weight_range import FAMILY_Z_IMAGE
from src.image_backends.model_backend_routing import required_backend_for_model
from src.image_backends.model_policy import (
    FAMILY_FLUX2_KLEIN,
    FAMILY_SDXL,
    FAMILY_UNKNOWN,
    RegistryFamilyLookup,
    resolve_model_policy,
)
from src.image_backends.operation_compatibility import (
    STAGE_UNSUPPORTED,
    OperationAssessment,
    OperationNotSupportedError,
    OperationProblem,
)
from src.pipeline.eye_repair import SWITCH_LABEL, wants_eye_repair
from src.pipeline.njr_core_v26 import NormalizedJobRecord, WorkloadKind, thaw_json
from src.prompting.lora_syntax import LORA_OR_LYCO, compile_tag
from src.utils import reused_model
from src.utils.image_metadata import resolve_rework_baseline

logger = logging.getLogger(__name__)

#: ``provenance.metadata`` key: ``{"mode": "automatic", "engine": <backend id>, "reason": <plain words>}``. A job whose
#: model has another name on ComfyUI also saves ``"model": {"chosen": <Forge name>, "runs": <ComfyUI name>}``.
ENGINE_CHOICE_KEY = reused_model.ENGINE_CHOICE_KEY

#: The feature every enabled stage uses: the plain stage itself.
BASE = "base"


class EngineChoice(NamedTuple):
    """The real engine picked for a job (a backend id, never "automatic") and the plain-word reason."""

    engine: str
    reason: str


class ProvenFeature(NamedTuple):
    """One thing ComfyUI is proven to do as well as Forge."""

    family: str  # ``model_policy.FAMILY_*``
    stage: str  # ``txt2img``, ``img2img``, ``adetailer``, ``upscale``
    feature: str  # ``BASE`` or a key of ``_FEATURE_WORDS``


#: The proven list. A row is added only with parity evidence (docs/work_packages/COMFY-FIRST_gap_survey.md, section 6).
#: A job needs a row for each stage (``BASE``) and for each feature that stage uses. Before a ControlNet row is added, the
#: PromptPack planner must freeze its units for the chosen engine: today it freezes them for Forge.
PROVEN_ON_COMFYUI: frozenset[ProvenFeature] = frozenset(
    {
        # Klein 4B: 13 rated pack pairs, ComfyUI 7.5 points and Forge 5.5 (the rule: 8 pairs, Forge at most 14 of 24).
        ProvenFeature(FAMILY_FLUX2_KLEIN, "txt2img", BASE),
        # Its own rating set passed (PR 1334). Forge's Klein leaves these words out.
        ProvenFeature(FAMILY_FLUX2_KLEIN, "txt2img", "negative_prompt"),
        # SDXL: 24 rated pack pairs on 8 checkpoints, all with a negative prompt: Forge 9.5 points, broken 7 and 7.
        ProvenFeature(FAMILY_SDXL, "txt2img", BASE),
        ProvenFeature(FAMILY_SDXL, "txt2img", "negative_prompt"),
        # 18 of those pairs have a LoRA: Forge 7.5 points, broken 4 and 4.
        ProvenFeature(FAMILY_SDXL, "txt2img", "lora"),
        # 11 of them have seed variation: Forge 4.5 points, broken 1 on ComfyUI and 0 on Forge.
        ProvenFeature(FAMILY_SDXL, "txt2img", "seed_variation"),
        # Z-Image Turbo FP8: 12 rated pairs without a LoRA: 11 the same, ComfyUI better in 1.
        ProvenFeature(FAMILY_Z_IMAGE, "txt2img", BASE),
    }
)

#: Steps StableNew itself does, with the same code, before either engine sees the job. They need no picture evidence, so
#: they are never the reason a job goes to Forge.
SAME_STEP_ON_BOTH: frozenset[ProvenFeature] = frozenset(
    {ProvenFeature(FAMILY_SDXL, "txt2img", "prompt_optimizer")}  # ``comfy_sdxl_prompts``
)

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
    "prompt_optimizer": "prompt optimizer",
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


def _absent_loras(record: NormalizedJobRecord) -> list[str]:
    """The LoRAs the job names whose files are not on the PC: ComfyUI fails such a job, the WebUI leaves them out."""

    from src.pipeline.lora_presence import MissingLoras
    from src.pipeline.prompt_pack_parser import LORA_TAG_RE

    texts = (record.positive_prompt, (record.config or {}).get("global_positive_prompt"))
    named = [match.group(1) for text in texts for match in LORA_TAG_RE.finditer(str(text or ""))]
    missing = MissingLoras()
    return [name for name in dict.fromkeys(named) if missing(name)]


def _comfy_refusal(record: NormalizedJobRecord) -> str | None:
    """Why ComfyUI itself would refuse this listed job (its own offline admission check), or ``None``."""

    from src.image_backends.comfy_image_backend import ComfyImageBackend
    from src.image_backends.comfy_klein_graphs import require_klein_comfy_files
    from src.image_backends.comfy_klein_profile import frozen_klein_comfy_profile
    from src.image_backends.comfy_zimage_graphs import require_zimage_comfy_files
    from src.image_backends.comfy_zimage_profile import frozen_zimage_comfy_profile

    try:
        zimage = frozen_zimage_comfy_profile(record.workload.backend_options)
        if zimage is not None:
            require_zimage_comfy_files(zimage)
        klein = frozen_klein_comfy_profile(record.workload.backend_options)
        if klein is not None:
            require_klein_comfy_files(klein)
        ComfyImageBackend().validate_njr_intent(
            record, [stage.stage_type for stage in record.stages if stage.enabled]
        )
    except (
        ValueError,
        RuntimeError,
        LookupError,
        OSError,
    ) as exc:  # a refusal, or a file it could not read
        logger.info("Automatic engine: ComfyUI cannot take the job: %s", exc)
        return str(exc) or type(exc).__name__
    return None


#: EYE-REPAIR-PASS: no other engine has it, so a job that asks for it is not weighed against the proven list.
_EYES_ON_COMFY = EngineChoice(
    COMFY_IMAGE_BACKEND_ID, f"ComfyUI, because {SWITCH_LABEL} runs only there."
)


def _eye_repair_choice(on_comfy: NormalizedJobRecord) -> EngineChoice:
    """ComfyUI, or a refusal that says why ComfyUI cannot take the job: Forge could not repair the eyes either."""

    refusal = _comfy_refusal(on_comfy)
    if refusal is None:
        return _EYES_ON_COMFY
    model = str(on_comfy.base_model or "This job")
    message = (
        f"{SWITCH_LABEL} runs only on ComfyUI, which cannot take this job: {refusal.rstrip('.')}"
    )
    raise OperationNotSupportedError(
        OperationAssessment(model, False, (OperationProblem(STAGE_UNSUPPORTED, message),))
    )


def eye_repair_engine(record: NormalizedJobRecord, *, named: bool) -> EngineChoice | None:
    """ComfyUI for an eye repair on an existing picture that would run elsewhere; ``None`` keeps the job's engine.

    A Forge or A1111 chosen by hand, for this job or in Settings, is kept: the job's admission then says why not.
    """

    engine = resolve_image_backend_id(thaw_json(record.workload.backend_options))
    if engine == COMFY_IMAGE_BACKEND_ID or named:
        return None
    if not image_engine_is_automatic() and configured_image_backend_id() != COMFY_IMAGE_BACKEND_ID:
        return None
    return _EYES_ON_COMFY


def choose_image_engine(
    record: NormalizedJobRecord,
    *,
    stamp: Callable[[NormalizedJobRecord, EngineChoice], NormalizedJobRecord],
    proven: Collection[ProvenFeature] | None = None,
) -> EngineChoice | None:
    """The engine Automatic picks for this record, and why; ``None`` when it is not a picture job.

    ``stamp`` is the compiler core's own step (only the core rebuilds a record); ComfyUI checks the job as it would run.
    """

    if record.workload_kind is not WorkloadKind.IMAGE:
        return None
    listed = {*(PROVEN_ON_COMFYUI if proven is None else proven), *SAME_STEP_ON_BOTH}
    engine = resolve_image_backend_id(thaw_json(record.workload.backend_options))
    model = record.base_model
    if required_backend_for_model(model) or engine not in {*_ENGINE_WORDS, COMFY_IMAGE_BACKEND_ID}:
        name = "ComfyUI" if engine == COMFY_IMAGE_BACKEND_ID else engine
        return EngineChoice(engine, f"This model runs only on {name}.")
    webui = engine if engine in _ENGINE_WORDS else configured_webui_image_backend_id()
    label = _ENGINE_WORDS.get(webui, webui)
    reference = (record.workload.backend_options.get("image") or {}).get("model_profile")
    zimage = zimage_comfy_twin(model, reference)
    if wants_eye_repair(record):
        return _eye_repair_choice(stamp(record, _EYES_ON_COMFY))
    if zimage is not None and zimage.model_name != ZIMAGE_COMFY_FP8_V2.model_name:
        return EngineChoice(webui, f"{label}, because this Z-Image file is not proven on ComfyUI.")
    if reference and zimage is None and klein_comfy_twin(model, reference) is None:
        return EngineChoice(webui, f"This model file runs only on {label}.")
    family = resolve_model_policy(model, family_lookup=RegistryFamilyLookup()).family
    if not family or family == FAMILY_UNKNOWN:
        return EngineChoice(webui, f"{label}, because the model type is not known.")
    missing = [
        _words(stage, feature)
        for stage, feature in features_used(record)
        if ProvenFeature(family, stage, feature) not in listed
    ]
    if missing:
        names = ", ".join(dict.fromkeys(missing))
        return EngineChoice(
            webui,
            f"{label}, because this is not proven on ComfyUI yet for this model type: {names}.",
        )
    if gone := _absent_loras(record):
        names = ", ".join(gone)
        return EngineChoice(webui, f"{label}, because ComfyUI needs every LoRA file: {names}.")
    comfy = EngineChoice(
        COMFY_IMAGE_BACKEND_ID, "ComfyUI, because everything this job uses is proven there."
    )
    refusal = _comfy_refusal(stamp(record, comfy))
    if refusal is not None:
        return EngineChoice(webui, f"{label}, because ComfyUI cannot take this job: {refusal}")
    return comfy


def _recorded_stages(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    history = payload.get("stage_history")
    entries = [*(history if isinstance(history, list) else []), payload.get("stage_manifest")]
    return [entry for entry in entries if isinstance(entry, Mapping)]


def _comfy_klein_problem(payload: Mapping[str, Any]) -> str | None:
    """Why ComfyUI's Klein entry would not take this picture's own settings, as the end of a sentence."""

    from src.image_backends.comfy_klein_graphs import require_klein_comfy_files
    from src.image_backends.comfy_klein_profile import (
        LATEST_KLEIN_COMFY_PROFILE as profile,
    )
    from src.image_backends.comfy_klein_profile import validate_klein_comfy_config

    stages = _recorded_stages(payload)
    made = [entry for entry in stages if entry.get("stage") in ("txt2img", "img2img")]
    if made and all(entry.get("stage") == "img2img" for entry in made):
        return "its Klein cannot edit a picture from these settings"
    config = made[-1].get("config") if made else None
    config = config if isinstance(config, Mapping) else {}
    prompts = [entry.get("final_prompt") for entry in stages]
    prompts += [config.get("prompt"), resolve_rework_baseline(dict(payload)).prompt]
    if not profile.max_loras and any("lora" in set(_text_features(text)) for text in prompts):
        return "its Klein takes no LoRA"
    keys = ("steps", "cfg_scale", "sampler_name", "scheduler", "width", "height", "negative_prompt")
    try:
        validate_klein_comfy_config(profile, {key: config[key] for key in keys if key in config})
        require_klein_comfy_files(profile)
    except (ValueError, TypeError, RuntimeError, LookupError, OSError) as exc:
        # the first sentence only: the whole note has to stay one sentence
        return str(exc).split(". ")[0].rstrip(".") or type(exc).__name__
    return None


def reuse_for_new_picture(model: str, payload: Mapping[str, Any]) -> tuple[str, str]:
    """The model for making a new picture from a picture's settings, and "" or why it could not be translated.

    Only with the picture engine fixed to ComfyUI is a Forge Klein name replaced, by the ComfyUI entry of the same files,
    and only when that entry takes the picture's own settings. Work on an existing picture keeps its name:
    ``followup_engine`` moves it to Forge, which ComfyUI's Klein entry could not do.
    """

    if "klein" not in model.lower() or is_klein_comfy_model_name(model):
        return model, ""
    if configured_image_backend_id() != COMFY_IMAGE_BACKEND_ID:
        return model, ""
    twin = klein_comfy_twin(model, klein_reference(model))
    if twin is None:
        problem = "StableNew has no ComfyUI version of this Klein model"
    else:
        found = _comfy_klein_problem(payload)
        if found is None:
            return twin.model_name, ""
        problem = found
    return model, (
        f"ComfyUI is the chosen picture engine and {problem}, so change that setting or set the picture engine to "
        "Forge or Automatic."
    )


def _is_forge_name_for_comfy(record: NormalizedJobRecord) -> bool:
    """A new picture headed for ComfyUI under a Klein or Z-Image Turbo name that is Forge's (recipe, pack or list).

    Work on an existing picture keeps its name: ``followup_engine`` moves it to Forge.
    """

    model = str(record.base_model or "")
    stages = [stage for stage in record.stages if stage.enabled]
    return (
        record.workload_kind is WorkloadKind.IMAGE
        and bool(stages)
        and stages[0].stage_type == "txt2img"
        and resolve_image_backend_id(thaw_json(record.workload.backend_options))
        == COMFY_IMAGE_BACKEND_ID
        and ("klein" in model.lower() or zimage_profile_for_model(model) is not None)
        and required_backend_for_model(model) is None
    )


def on_fixed_engine(
    record: NormalizedJobRecord,
    *,
    rename: Callable[[NormalizedJobRecord, str, Mapping[str, Any]], NormalizedJobRecord],
    stamp: Callable[[NormalizedJobRecord], NormalizedJobRecord],
) -> NormalizedJobRecord:
    """A job with no engine of its own, with ComfyUI fixed in Settings: Forge's model name is translated or refused.

    Every other record is returned unchanged. ``rename`` and ``stamp`` are the compiler core's own steps. The only
    mapping is ``comfy_twin_profile`` (Klein or Z-Image Turbo: the exact file name and its frozen Forge profile), so
    nothing is guessed.
    """

    if not _is_forge_name_for_comfy(record):
        return record
    from src.image_backends.exact_model_profile import comfy_twin_profile
    from src.pipeline.comfy_lora_negative import version_for_lora_and_negative
    from src.pipeline.image_admission import require_image_admission

    model = str(record.base_model)
    twin = comfy_twin_profile(model, thaw_json(record.workload.backend_options))
    if twin is None:
        kind = "Klein" if "klein" in model.lower() else "Z-Image"
        raise _model_refusal(model, f"StableNew has no ComfyUI version of this {kind} model")
    twin = version_for_lora_and_negative(twin, record)
    # A prompt tag would reach ComfyUI's Klein only to be refused at run time.
    if not twin.max_loras and ("txt2img", "lora") in features_used(record):
        raise _model_refusal(model, "its Klein takes no LoRA")
    mapped = rename(record, twin.model_name, twin.reference())
    try:  # the queue's own check: settings, size, stages and ComfyUI's model files
        require_image_admission(stamp(mapped))
    except (ValueError, RuntimeError, LookupError, OSError) as exc:
        # the first sentence only: the whole message stays short
        raise _model_refusal(model, str(exc).split(". ")[0] or type(exc).__name__) from exc
    metadata = thaw_json(mapped.provenance.metadata)
    metadata[ENGINE_CHOICE_KEY] = {
        "mode": "fixed",
        "engine": twin.backend_id,
        "reason": f"ComfyUI is the chosen picture engine; {model} runs there as {twin.model_name}.",
        "model": {"chosen": model, "runs": twin.model_name},
    }
    return replace(mapped, provenance=replace(mapped.provenance, metadata=metadata))


def _model_refusal(model: str, problem: str) -> OperationNotSupportedError:
    message = (
        f"ComfyUI is the chosen picture engine and {problem.rstrip('.')}. "
        "Change that setting or set the picture engine to Forge or Automatic"
    )
    return OperationNotSupportedError(
        OperationAssessment(model, False, (OperationProblem(STAGE_UNSUPPORTED, message),))
    )


def _missing_stages(engine: str, stages: Collection[str]) -> list[str]:
    """The stages ``engine`` cannot run; none for an engine StableNew does not know (its own runner judges it)."""

    try:
        supported = capabilities_for(engine).stage_types
    except KeyError:
        return []
    return [stage for stage in stages if stage not in supported]


def is_sdxl_comfy_pass(
    backend_options: Mapping[str, Any], model: str | None, stages: Collection[str]
) -> bool:
    """The face and hand pass alone, on an existing picture, with an SDXL checkpoint on ComfyUI."""

    return tuple(stages) == (ADETAILER,) and runs_sdxl_img2img(backend_options, model, stages)


def refused_recorded_pass(
    record: NormalizedJobRecord, stages: Collection[str]
) -> EngineChoice | None:
    """The WebUI engine for a pass that ``recorded`` kept on ComfyUI but its own check refuses; else ``None``."""

    if not is_sdxl_comfy_pass(record.workload.backend_options, record.base_model, stages):
        return None
    refusal = _comfy_refusal(record) or _detector_refusal(record)
    if refusal is None:
        return None
    home = configured_webui_image_backend_id()
    return EngineChoice(
        home,
        f"{_ENGINE_WORDS.get(home, home)}, because ComfyUI cannot take this pass: {refusal.rstrip('.')}.",
    )


def _detector_refusal(record: NormalizedJobRecord) -> str | None:
    from src.image_backends.comfy_face_pass import FacePassError, require_detector_files
    from src.image_backends.comfy_sdxl_img2img import stage_settings

    try:
        for stage in record.stages:
            if stage.enabled and stage.stage_type == ADETAILER:
                require_detector_files(stage_settings(stage.to_dict()))
    except FacePassError as exc:
        return str(exc)
    return None


def followup_engine(
    backend_options: Mapping[str, Any],
    model: str | None,
    stages: Collection[str],
    *,
    named: bool,
    recorded: bool = False,
) -> EngineChoice | None:
    """The engine for ``stages`` on an existing picture; ``None`` when the options' own engine can run them.

    ``named`` says the operator chose the engine for this new job: it is never replaced. ``recorded`` says the engine
    is the one the picture's own record names, not the one in Settings. Raises
    ``OperationNotSupportedError`` (nothing is queued) for that, and for a model that no engine can run the stage with.
    """

    from src.image_backends.exact_model_profile import resolve_model_profile

    engine = resolve_image_backend_id(backend_options)
    missing = _missing_stages(engine, stages)
    if not missing or runs_comfy_edit(backend_options, stages):
        return None
    if runs_zimage_comfy_rework(backend_options, stages):
        # The model is ComfyUI's own entry, which someone chose by hand, and its profile has these stages.
        return None
    if (named or recorded) and is_sdxl_comfy_pass(backend_options, model, stages):
        # ComfyUI was chosen for this job, or made the picture; the job's own admission checks its settings.
        return None
    words = {
        **_ENGINE_WORDS,
        COMFY_IMAGE_BACKEND_ID: "ComfyUI",
        DIFFUSERS_IMAGE_BACKEND_ID: "Diffusers",
    }
    label = words.get(engine, engine)
    work = ", ".join(_words(stage, BASE) for stage in missing)
    profile = resolve_model_profile(backend_options)
    home = required_backend_for_model(model or "") or (
        str(profile.backend_id) if profile is not None else configured_webui_image_backend_id()
    )
    if named:
        problem = (
            f"{label} was chosen for this job, and it cannot do this on an existing picture: {work}"
        )
    elif _missing_stages(home, stages):
        only = words.get(home, home)
        problem = f"it runs only on {only}, which cannot do this on an existing picture: {work}"
    else:
        return EngineChoice(
            home,
            f"{words.get(home, home)}, because {label} cannot do this on an existing picture: {work}.",
        )
    raise OperationNotSupportedError(
        OperationAssessment(
            str(getattr(profile, "display_name", "") or model or "This job"),
            profile is not None,
            (OperationProblem(STAGE_UNSUPPORTED, problem),),
        )
    )


def followup_engine_id(
    backend_options: Mapping[str, Any],
    model: str | None,
    stages: Collection[str],
    *,
    recorded: bool = False,
) -> str:
    """The engine id a follow-up with these options will be compiled for (for the checks made before compiling).

    Never raises for a stage no engine can run: it returns the options' engine, and the compile refuses.
    """

    return _picture_work(backend_options, model, stages, recorded=recorded).engine


class PictureWorkEngine(NamedTuple):
    """The engine for work on an existing picture, and why no engine can do it (``None`` when one can)."""

    engine: str
    refusal: OperationAssessment | None = None


def _picture_work(
    backend_options: Mapping[str, Any],
    model: str | None,
    stages: Collection[str],
    *,
    recorded: bool,
) -> PictureWorkEngine:
    engine = resolve_image_backend_id(backend_options)
    try:
        choice = followup_engine(backend_options, model, stages, named=False, recorded=recorded)
    except OperationNotSupportedError as exc:
        return PictureWorkEngine(engine, exc.assessment)
    return PictureWorkEngine(engine if choice is None else choice.engine)


def picture_work_engine(
    model: str | None,
    stages: Collection[str],
    backend_options: Mapping[str, Any] | None = None,
    *,
    configured: str | None = None,
    recorded: bool | None = None,
) -> PictureWorkEngine:
    """What the compile will do with ``stages`` on an existing picture of ``model``, asked before a job exists.

    The one question Review's readiness line, guided corrections, masked edits and the phone's Rework ask. The options
    (the picture's own, when it recorded any) are completed as the compile completes them, so a model that runs only on
    ComfyUI is judged there and not on the engine in Settings; then ``followup_engine`` decides. ``configured`` is that
    Settings engine when the caller has already read it. ``recorded`` says whether the picture's own record names an
    engine; a caller that already completed the options must pass it, else the options themselves tell.
    """

    if recorded is None:
        recorded = names_image_engine(backend_options)
    options = normalize_image_backend_options(
        backend_options,
        backend_id=(required_backend_for_model(model) or configured) if configured else None,
        model_name=model,
    )
    return _picture_work(options, model, stages, recorded=recorded)


__all__ = [
    "BASE",
    "ENGINE_CHOICE_KEY",
    "EngineChoice",
    "PROVEN_ON_COMFYUI",
    "PictureWorkEngine",
    "ProvenFeature",
    "choose_image_engine",
    "features_used",
    "eye_repair_engine",
    "followup_engine",
    "followup_engine_id",
    "image_engine_is_automatic",
    "is_sdxl_comfy_pass",
    "names_image_engine",
    "on_fixed_engine",
    "picture_work_engine",
    "recorded_engine_choice",
    "refused_recorded_pass",
    "reuse_for_new_picture",
]
