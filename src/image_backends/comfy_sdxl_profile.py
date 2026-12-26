"""PR-IMG-COMFY-381: admission and planning for SDXL on the ComfyUI still-image backend (pure; no I/O).

It makes new pictures (txt2img), pictures from a picture (img2img) and the face and hand pass (``comfy_face_pass``).

Qwen-Image runs under an immutable frozen profile. SDXL does not: it is an ordinary, operator-chosen checkpoint, so this
module is the SDXL counterpart of ``comfy_qwen_image_profile`` with a different contract:

* **admission**: the checkpoint must be a registry-classified SDXL checkpoint (``AssetRegistry`` family evidence, the
  single local family authority), the stage chain is one of ``SDXL_COMFY_CHAINS`` (txt2img, img2img or both, each with
  or without the face and hand pass, or that pass alone), and every feature the Comfy leg cannot run (hires fix,
  refiner, upscale, ControlNet, batches) is refused with guidance to switch the Image backend to Forge. Nothing falls
  back to Forge silently;
* **variation seeds** run for txt2img and img2img; the face and hand pass refuses one, because the variation node
  ignores the mask;
* **plan**: the typed values the frozen SDXL graphs receive, after the Forge->Comfy vocabulary maps in
  ``comfy_sdxl_mapping`` (sampler, scheduler, ``<lora:>`` tags, embeddings).

Nothing here resolves files or touches a runtime: ``comfy_sdxl_assets`` resolves the checkpoint, LoRA and VAE files.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from src.image_backends.comfy_qwen_image_profile import QwenImageResources
from src.image_backends.comfy_sdxl_img2img import (
    ADETAILER,
    IMG2IMG,
    SDXL_COMFY_CHAINS,
    img2img_negative,
    img2img_problems,
    img2img_start_step,
    stage_settings,
)
from src.image_backends.comfy_sdxl_mapping import (
    ComfySdxlMappingError,
    LoraRequest,
    SamplingMap,
    map_sampling,
    translate_prompt,
)
from src.image_backends.comfy_sdxl_prompts import SdxlPrompts, resolve_sdxl_prompts
from src.image_backends.forge_klein_profile import KleinProfileError
from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID
from src.pipeline.config_contract_v26 import extract_adaptive_refinement_intent
from src.utils import shared_ranges as ranges

SDXL_COMFY_GRAPH_ID = "sdxl_t2i"
SDXL_COMFY_GRAPH_VERSION = "1.0.0"
SWITCH_HINT = "switch the Image backend to Forge in Settings"
MAX_SEED = 2**32 - 1
MIN_SIDE, MAX_SIDE, SIDE_STEP = 64, 4096, 8
MAX_STEPS = ranges.MAX_STEPS
MAX_CLIP_SKIP = 12
MAX_LORAS = 8

#: Typed ``FamilyLookup`` (model name -> registry compatibility or ``None``); cheap and non-scanning.
FamilyLookup = Callable[[str], Any]


class SdxlComfyError(KleinProfileError):
    """SDXL work that the ComfyUI backend cannot run (the message says why and what to do)."""


@dataclass(frozen=True, slots=True)
class SdxlRunProfile:
    """The duck-typed ``profile`` the shared Comfy plumbing (floors, history wait, liveness) reads."""

    display_name: str = "SDXL (ComfyUI)"
    backend_id: str = COMFY_IMAGE_BACKEND_ID
    #: Proposals from public facts (an SDXL fp16 checkpoint is about 6.5 GB); physical qualification must confirm them.
    resources: QwenImageResources = QwenImageResources(
        min_free_vram_bytes=6 * 1024**3,
        min_free_ram_bytes=8 * 1024**3,
        history_timeout_seconds=900.0,
    )

    def reference(self) -> dict[str, str]:
        return {
            "id": "sdxl_comfy_txt2img",
            "graph": f"{SDXL_COMFY_GRAPH_ID}@{SDXL_COMFY_GRAPH_VERSION}",
        }


SDXL_RUN_PROFILE = SdxlRunProfile()

_MODEL_KEYS = ("model", "model_name", "base_model", "sd_model_checkpoint")
_UNSUPPORTED_FLAGS = (
    "enable_hr",
    "use_refiner",
    "refiner_enabled",
    "adetailer_enabled",
    "upscale_enabled",
    "img2img_enabled",
    "restore_faces",
    "tiling",
    "styles",
    "alwayson_scripts",
    "hypernetworks",
    "override_settings",
    "controlnet_units",
)
_UNSUPPORTED_SECTIONS = (
    "hires_fix",
    "refiner",
    "adetailer",
    "upscale",
    "img2img",
    "animatediff",
    "video_workflow",
)
_NO_VAE = {"", "none", "automatic", "no vae (model default)"}


def _sections(config: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
    stage = config.get("txt2img")
    return (config, stage) if isinstance(stage, Mapping) else (config,)


def _variation_problems(section: Mapping[str, Any]) -> list[str]:
    """Variation values outside what the variation node takes (unset and "off" values pass)."""

    problems = []
    strength = section.get("subseed_strength")
    if strength is not None and (
        isinstance(strength, bool)
        or not isinstance(strength, int | float)
        or not 0 <= strength <= 1
    ):
        problems.append(f"subseed_strength {strength!r} is outside 0..1")
    for key, high in (
        ("subseed", MAX_SEED),
        ("seed_resize_from_h", MAX_SIDE),
        ("seed_resize_from_w", MAX_SIDE),
    ):
        value = section.get(key)
        if value is not None and (type(value) is not int or not -1 <= value <= high):
            problems.append(f"{key} {value!r} is outside -1..{high}")
        elif key != "subseed" and value is not None and 0 < value < SIDE_STEP:
            problems.append(f"{key} {value} is under {SIDE_STEP} pixels")
    return problems


def unsupported_features(
    config: Mapping[str, Any], *, img2img: bool = False, adetailer: bool = False
) -> list[str]:
    """Every represented feature the ComfyUI SDXL leg cannot run (empty when it can run the work).

    ``img2img`` says the job has an img2img stage; that stage's own settings are then checked too.
    ``adetailer`` says it has a face and hand pass, whose settings ``validate_face_pass`` checks.
    """

    problems: list[str] = []
    allowed = {"img2img_enabled", IMG2IMG} if img2img else set()
    if adetailer:
        allowed |= {"adetailer_enabled", ADETAILER}
    chains = [
        chain
        for chain in SDXL_COMFY_CHAINS
        if (img2img or IMG2IMG not in chain) and (adetailer or ADETAILER not in chain)
    ]
    own = config.get(IMG2IMG)
    extra = (stage_settings(own),) if img2img and isinstance(own, Mapping) else ()
    pipeline = config.get("pipeline")
    for section in (*_sections(config), *extra, pipeline if isinstance(pipeline, Mapping) else {}):
        for key in _UNSUPPORTED_FLAGS:
            if section.get(key) and key not in allowed:
                problems.append(f"{key} is unsupported")
        for key in _UNSUPPORTED_SECTIONS:
            value = section.get(key)
            if isinstance(value, Mapping) and value.get("enabled") and key not in allowed:
                problems.append(f"{key} is unsupported")
        for key, value in section.items():
            if "controlnet" in str(key).lower() and value:
                problems.append("ControlNet is unsupported")
        if str(section.get("hypernetwork") or "none").strip().lower() not in {"", "none"}:
            problems.append("hypernetwork is unsupported")
        for key in ("images_per_prompt", "batch_size", "n_iter"):
            value = section.get(key)
            if value is not None and value != 1:
                problems.append(f"{key} must be 1 (one image per job)")
        problems.extend(_variation_problems(section))
        stages = section.get("stages")
        if stages and tuple(stages) not in chains:
            problems.append("only the txt2img, img2img and adetailer stages are supported")
    return list(dict.fromkeys(problems))


def validate_sdxl_comfy_config(
    config: Mapping[str, Any], *, img2img: bool = False, adetailer: bool = False
) -> None:
    problems = unsupported_features(config, img2img=img2img, adetailer=adetailer)
    if problems:
        raise SdxlComfyError(
            "SDXL on the ComfyUI image backend cannot run this work: "
            + "; ".join(problems)
            + f". Hires fix, refiner, upscale and ControlNet need Forge: {SWITCH_HINT}."
        )


def unapplied_settings(njr: Any) -> list[str]:
    """Switched-on settings that would change the prompt but that this leg does not apply, named for the operator.

    Only a new job is checked (not the plan of a queued one). Aesthetic settings count when enabled; adaptive refinement
    counts in ``full`` mode, the one mode whose policy writes a prompt patch.
    """

    config = getattr(njr, "config", None) or {}
    found: list[str] = []
    for section in _sections(config):
        aesthetic = section.get("aesthetic")
        if (isinstance(aesthetic, Mapping) and aesthetic.get("enabled")) or section.get(
            "aesthetic_enabled"
        ):
            found.append("aesthetic settings")
    for source in (getattr(njr, "intent_config", None), config):
        intent = extract_adaptive_refinement_intent(source or {})
        if intent.get("enabled") and intent.get("mode") == "full":
            found.append("adaptive refinement in full mode (its prompt patch)")
    return list(dict.fromkeys(found))


def require_sdxl_checkpoint(model_name: Any, family_lookup: FamilyLookup | None = None) -> None:
    """Admit only a registry-classified SDXL checkpoint; refuse every other model with a precise reason."""

    from src.image_backends.model_policy import (
        EVIDENCE_REGISTRY,
        FAMILY_QWEN_IMAGE,
        FAMILY_SDXL,
        RegistryFamilyLookup,
        resolve_model_policy,
    )

    name = str(model_name or "").strip()
    if not name:
        raise SdxlComfyError("The ComfyUI image backend needs a selected SDXL checkpoint")
    policy = resolve_model_policy(name, family_lookup=family_lookup or RegistryFamilyLookup())
    if policy.family == FAMILY_SDXL and policy.evidence == EVIDENCE_REGISTRY:
        return
    if policy.family == FAMILY_QWEN_IMAGE:
        # A renamed Qwen-Image 20B file is routed by the structure lookup that application startup installs.
        # Work prepared without it lands here, although the file itself is classified.
        raise SdxlComfyError(
            f"'{name}' is a Qwen-Image model ({policy.display_name}), not an SDXL checkpoint, but this work was not "
            "set up to run it as Qwen-Image. Queue it again from the app. A tool outside the app has to run "
            "the app's startup model lookup first."
        )
    if policy.family in ("unknown", "") or policy.evidence != EVIDENCE_REGISTRY:
        raise SdxlComfyError(
            f"'{name}' is not a registry-classified SDXL checkpoint, so the ComfyUI image backend will not run it "
            f"({policy.display_name}). Scan the model folders so StableNew can classify it, or {SWITCH_HINT}."
        )
    raise SdxlComfyError(
        f"'{name}' is a {policy.display_name} model. The ComfyUI image backend runs SDXL checkpoints and Qwen-Image; "
        f"{SWITCH_HINT}."
    )


def is_sdxl_comfy_selection(backend_options: Any, model_name: Any) -> bool:
    """True when this comfyui-backend work is an ordinary checkpoint (not a frozen Qwen-Image profile)."""

    from src.image_backends.comfy_qwen_image_profile import qwen_image_profile_for_model
    from src.image_backends.exact_model_profile import resolve_model_profile

    return (
        resolve_model_profile(backend_options) is None
        and qwen_image_profile_for_model(model_name) is None
    )


def _enforce_fit(prompt: Any, resolver: Any, model: Any) -> None:
    """MFP-A: the shared SDXL LoRA rule (same messages as the Forge path); a refusal is an ``SdxlComfyError``."""

    from src.image_backends.sdxl_lora_fit import SdxlLoraError, default_resolver, enforce_sdxl_loras

    try:
        enforce_sdxl_loras(
            str(prompt or ""),
            resolver=resolver or default_resolver(),
            model_name=str(model or ""),
            where="SDXL",
        )
    except SdxlLoraError as exc:
        raise SdxlComfyError(str(exc)) from exc


def validate_sdxl_comfy_njr(
    njr: Any,
    stage_names: list[str] | None = None,
    *,
    family_lookup: FamilyLookup | None = None,
    lora_resolver: Any = None,
) -> None:
    """Pure admission of an NJR bound for the ComfyUI backend with an ordinary checkpoint (a no-op for every other NJR)."""

    from src.image_backends.image_backend_types import resolve_image_backend_id

    options = getattr(njr, "backend_options", None) or {}
    if resolve_image_backend_id(options) != COMFY_IMAGE_BACKEND_ID:
        return
    model = getattr(njr, "base_model", None)
    if not is_sdxl_comfy_selection(options, model):
        return  # a frozen Qwen-Image profile: its own validator owns the work
    require_sdxl_checkpoint(model, family_lookup)
    stages = (
        list(stage_names)
        if stage_names is not None
        else [
            s.stage_type
            for s in getattr(njr, "stage_chain", None) or ()
            if getattr(s, "enabled", False)
        ]
    )
    if tuple(stages) not in SDXL_COMFY_CHAINS:
        raise SdxlComfyError(
            "SDXL on the ComfyUI image backend supports only txt2img, img2img and adetailer "
            f"(this work has: {', '.join(stages) or 'no stages'}); {SWITCH_HINT} for other stages."
        )
    img2img, adetailer = IMG2IMG in stages, ADETAILER in stages
    if getattr(njr, "input_image_paths", None) and "txt2img" in stages:
        raise SdxlComfyError(
            f"SDXL on the ComfyUI image backend takes no input images; {SWITCH_HINT}."
        )
    config = getattr(njr, "config", None) or {}
    validate_sdxl_comfy_config(config, img2img=img2img, adetailer=adetailer)
    own: dict[str, Any] = {}
    if img2img:
        record = next((s for s in njr.stage_chain if s.stage_type == IMG2IMG), None)
        own = stage_settings(record.to_dict() if record is not None else {})
        # The stage record is what runs, so its settings are checked as well as the configuration's.
        validate_sdxl_comfy_config({IMG2IMG: own}, img2img=True, adetailer=adetailer)
        problems = img2img_problems(own)
        if problems:
            raise SdxlComfyError(
                "SDXL img2img on the ComfyUI image backend cannot run this work: "
                + "; ".join(problems)
            )
    ignored = unapplied_settings(njr)
    if ignored:
        raise SdxlComfyError(
            "SDXL on the ComfyUI image backend does not apply: "
            + "; ".join(ignored)
            + ". Switch it off to run this work on ComfyUI."
        )
    if getattr(njr, "images_per_prompt", None) not in (None, 0, 1):
        raise SdxlComfyError("SDXL on the ComfyUI image backend generates one image per job")
    try:
        job_negative = str(getattr(njr, "negative_prompt", "") or "")
        metadata = getattr(njr, "extra_metadata", None) or {}
        # Each stage's own text is checked, since the stages do not add the same words.
        texts = {
            name: resolve_sdxl_prompts(
                str(getattr(njr, "positive_prompt", "") or ""),
                img2img_negative(own, job_negative, metadata) if name == IMG2IMG else job_negative,
                config=config,
                metadata=metadata,
                stage=name,
            )
            for name in [name for name in stages if name != ADETAILER] or stages
        }
        prompts = [translate_prompt(text.positive) for text in texts.values()]
        for name, text in texts.items():
            what = "img2img negative prompt" if name == IMG2IMG else "negative prompt"
            if translate_prompt(text.negative, what=what).loras and name == IMG2IMG:
                raise ComfySdxlMappingError("the img2img negative prompt carries a LoRA tag")
        for name, stage in (("txt2img", config.get("txt2img")), (IMG2IMG, own)):
            if name in stages:
                stage = stage if isinstance(stage, Mapping) else {}
                map_sampling(
                    stage.get("sampler_name") or getattr(njr, "sampler_name", None),
                    stage.get("scheduler") or getattr(njr, "scheduler", None),
                )
    except ComfySdxlMappingError as exc:
        raise SdxlComfyError(
            f"SDXL on the ComfyUI image backend cannot run this work: {exc}"
        ) from exc
    if any(len(prompt.loras) > MAX_LORAS for prompt in prompts):
        raise SdxlComfyError(
            f"at most {MAX_LORAS} LoRAs are supported on the ComfyUI image backend"
        )
    for positive in dict.fromkeys(text.positive for text in texts.values()):
        _enforce_fit(positive, lora_resolver, model)
    if adetailer:
        from src.image_backends.comfy_face_pass import validate_face_pass

        stage = next((s for s in njr.stage_chain if s.stage_type == ADETAILER), None)
        settings = stage_settings(stage.to_dict() if stage is not None else {})
        settings["scheduler"] = settings.get("scheduler") or getattr(njr, "scheduler", None)
        validate_face_pass(
            settings,
            prompt=str(getattr(njr, "positive_prompt", "") or ""),
            negative_prompt=str(getattr(njr, "negative_prompt", "") or ""),
            model=model,
            lora_resolver=lora_resolver,
        )


@dataclass(frozen=True, slots=True)
class SdxlComfyPlan:
    """The resolved, executable values of one job (what the frozen SDXL graphs receive)."""

    checkpoint: str
    width: int
    height: int
    seed: int
    requested_seed: int | None
    steps: int
    cfg_scale: float
    clip_skip: int
    sampling: SamplingMap
    sampler_label: str
    scheduler_label: str
    positive: str
    negative: str
    loras: tuple[LoraRequest, ...]
    embeddings: tuple[str, ...]
    vae: str
    #: Resolved as Forge resolves it: an unset or ``-1`` subseed is drawn, and recorded even at strength 0.
    subseed: int = 0
    requested_subseed: int = -1
    subseed_strength: float = 0.0
    seed_resize_from_h: int = -1
    seed_resize_from_w: int = -1
    #: The prompt steps' result, for the saved records; ``positive`` and ``negative`` above are its ComfyUI spelling.
    prompts: SdxlPrompts | None = None
    #: img2img only: the denoise strength, and the first step of the schedule that runs (Forge's formula).
    denoise: float | None = None
    start_step: int = 0

    @property
    def steps_run(self) -> int:
        return self.steps - self.start_step

    @property
    def variation(self) -> tuple[int, float, int, int] | None:
        """The variation node's values, or ``None`` when the noise is the seed's own (the plain graph)."""

        resized = self.seed_resize_from_h > 0 and self.seed_resize_from_w > 0
        if not self.subseed_strength and not resized:
            return None
        return (
            self.subseed,
            self.subseed_strength,
            self.seed_resize_from_h if resized else 0,
            self.seed_resize_from_w if resized else 0,
        )


def _first(*values: Any) -> Any:
    return next((value for value in values if value is not None and value != ""), None)


def resolve_sdxl_comfy_plan(
    *,
    model_name: Any,
    stage_config: Mapping[str, Any],
    execution_config: Mapping[str, Any],
    prompt: str,
    negative_prompt: str,
    sampler: Any,
    scheduler: Any,
    steps: Any,
    cfg_scale: Any,
    width: Any,
    height: Any,
    seed: Any,
    images: Any = 1,
    vae: Any = None,
    embedding_names: Iterable[str] = (),
    negative_embedding_names: Iterable[str] = (),
    family_lookup: FamilyLookup | None = None,
    rng: random.Random | None = None,
    lora_resolver: Any = None,
    stage: str = "txt2img",
    stage_chain: Iterable[str] = (),
) -> SdxlComfyPlan:
    """Validate one stage request and resolve every value the graph needs; refuses rather than approximates.

    An img2img stage reads its variation and clip skip from its own settings only: the job's top-level values are the
    txt2img stage's.
    """

    require_sdxl_checkpoint(model_name, family_lookup)
    is_img2img = stage == IMG2IMG
    if is_img2img:
        stage_config = stage_settings(stage_config)
    validate_sdxl_comfy_config(
        {**dict(execution_config), stage: dict(stage_config)},
        img2img=is_img2img or IMG2IMG in tuple(stage_chain),
        adetailer=ADETAILER in tuple(stage_chain),
    )
    if images not in (None, 0, 1):
        raise SdxlComfyError("SDXL on the ComfyUI image backend generates one image per job")
    if not str(prompt or "").strip():
        raise SdxlComfyError("SDXL on the ComfyUI image backend needs a prompt")
    problems: list[str] = img2img_problems(stage_config) if is_img2img else []

    def number(label: str, value: Any, kind: type, low: float, high: float) -> Any:
        if value is None or isinstance(value, bool) or not isinstance(value, int | float):
            problems.append(f"{label} is required")
            return kind(low)
        if (kind is int and not float(value).is_integer()) or not low <= value <= high:
            problems.append(f"{label} {value!r} is outside {low:g}..{high:g}")
        return kind(value)

    step_value = number("steps", _first(steps, stage_config.get("steps")), int, 1, MAX_STEPS)
    cfg_value = number(
        "cfg_scale", _first(cfg_scale, stage_config.get("cfg_scale")), float, 0.0, 100.0
    )
    skip_value = number(
        "clip_skip",
        # 2 is what StableNew's Forge img2img request sends when the stage names none.
        _first(stage_config.get("clip_skip"), 2)
        if is_img2img
        else _first(stage_config.get("clip_skip"), execution_config.get("clip_skip"), 1),
        int,
        1,
        MAX_CLIP_SKIP,
    )
    w = number("width", width, int, MIN_SIDE, MAX_SIDE)
    h = number("height", height, int, MIN_SIDE, MAX_SIDE)
    if w % SIDE_STEP or h % SIDE_STEP:
        problems.append(f"size {w}x{h} must be a multiple of {SIDE_STEP}")
    requested = seed if type(seed) is int else None
    if requested is not None and not -1 <= requested <= MAX_SEED:
        problems.append(f"seed must be an integer from -1 through {MAX_SEED}")
    if problems:
        raise SdxlComfyError(
            "SDXL on the ComfyUI image backend cannot run this work: " + "; ".join(problems)
        )
    try:
        sampling = map_sampling(
            _first(sampler, stage_config.get("sampler_name")),
            _first(scheduler, stage_config.get("scheduler")),
        )
        positive = translate_prompt(prompt, embedding_names=embedding_names)
        negative = translate_prompt(
            negative_prompt, embedding_names=negative_embedding_names, what="negative prompt"
        )
    except ComfySdxlMappingError as exc:
        raise SdxlComfyError(
            f"SDXL on the ComfyUI image backend cannot run this work: {exc}"
        ) from exc
    if negative.loras:
        raise SdxlComfyError(
            "LoRA tags belong in the positive prompt; the negative prompt carries one"
        )
    if len(positive.loras) > MAX_LORAS:
        raise SdxlComfyError(
            f"at most {MAX_LORAS} LoRAs are supported on the ComfyUI image backend"
        )
    _enforce_fit(prompt, lora_resolver, model_name)
    vae_text = str(_first(vae, stage_config.get("vae"), execution_config.get("vae")) or "").strip()
    resolved_seed = (
        requested
        if requested is not None and requested >= 0
        else (rng or random.SystemRandom()).randrange(2**32)
    )
    extra = stage_config.get("extra")
    nested = execution_config.get("txt2img")
    sources = [
        part
        for part in (
            (stage_config,) if is_img2img else (stage_config, extra, nested, execution_config)
        )
        if isinstance(part, Mapping)
    ]

    def setting(key: str, off: Any) -> Any:
        return next((part[key] for part in sources if part.get(key) is not None), off)

    # Each source is checked: the value used may come from one the refusals above did not read.
    variation_problems = [p for part in sources for p in _variation_problems(part)]
    if variation_problems:
        raise SdxlComfyError(
            "SDXL on the ComfyUI image backend cannot run this work: "
            + "; ".join(dict.fromkeys(variation_problems))
        )
    requested_subseed = setting("subseed", -1)
    denoise = float(stage_config["denoising_strength"]) if is_img2img else None
    return SdxlComfyPlan(
        subseed=(
            requested_subseed
            if requested_subseed >= 0
            else (rng or random.SystemRandom()).randrange(2**32)
        ),
        requested_subseed=requested_subseed,
        subseed_strength=float(setting("subseed_strength", 0.0)),
        seed_resize_from_h=setting("seed_resize_from_h", -1),
        seed_resize_from_w=setting("seed_resize_from_w", -1),
        checkpoint=str(model_name).strip(),
        width=w,
        height=h,
        seed=resolved_seed,
        requested_seed=requested,
        steps=step_value,
        cfg_scale=cfg_value,
        clip_skip=skip_value,
        sampling=sampling,
        sampler_label=str(_first(sampler, stage_config.get("sampler_name")) or ""),
        scheduler_label=str(_first(scheduler, stage_config.get("scheduler")) or ""),
        positive=positive.text,
        negative=negative.text,
        loras=positive.loras,
        embeddings=tuple(dict.fromkeys((*positive.embeddings, *negative.embeddings))),
        vae="" if vae_text.lower() in _NO_VAE else vae_text,
        denoise=denoise,
        start_step=0 if denoise is None else img2img_start_step(step_value, denoise),
    )


__all__ = [
    "MAX_LORAS",
    "SDXL_COMFY_GRAPH_ID",
    "SDXL_COMFY_GRAPH_VERSION",
    "SDXL_RUN_PROFILE",
    "SWITCH_HINT",
    "FamilyLookup",
    "SdxlComfyError",
    "SdxlComfyPlan",
    "SdxlRunProfile",
    "is_sdxl_comfy_selection",
    "require_sdxl_checkpoint",
    "resolve_sdxl_comfy_plan",
    "unapplied_settings",
    "unsupported_features",
    "validate_sdxl_comfy_config",
    "validate_sdxl_comfy_njr",
]
