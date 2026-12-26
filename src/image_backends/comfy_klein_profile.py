"""KLEIN-COMFY-1: the immutable FLUX.2 Klein 4B FP8 profile on the managed ComfyUI; pure intent contracts.

The same model, files and locked recipe as the Forge profile (``forge_klein_profile``: 4 steps, CFG 1, Euler, Beta, no
negative prompt), run through StableNew's managed ComfyUI (the ``comfyui`` image backend). Forge
stays the default and the fallback: Comfy is opt-in through its own model identity (``KLEIN_COMFY_MODEL_NAME``), which the
model list offers beside the Forge checkpoint when the Comfy files are in place. The identity is not a file: the loader
reads the Forge profile's real file (``diffusion_model.filename``) from the Comfy model folders.

No face pass before version 7; no LoRA before version 3 and no editing before version 4. This module does no I/O, GPU, model or runtime work; the frozen
graphs live in ``comfy_klein_graphs``.

Version 2 (KLEIN-COMFY-2) is version 1 plus a negative prompt through the core ``NAGuidance`` node. It has the same model
identity, and since KLEIN-NAG-DEFAULT a model selection freezes it. Without a negative text it runs version 1's graph. A
record or saved setting that names version 1 keeps it, and it still refuses a negative prompt. A new version 2 job gets the
global negative words while that switch is on (frozen in the job at compile); an empty negative field with the switch off
(or no words anywhere) sends no negative prompt.

Version 3 (COMFY-KLEIN-EDIT) is version 1 plus one LoRA made for Klein 4B (``comfy_klein_lora``), reached in the same way:
only by an explicit ``version: 3`` reference, until its pictures have been compared with Forge's.

Version 4 (COMFY-KLEIN-EDIT part 2) is version 3 plus the edit of one picture, with an optional second reference picture
(``comfy_klein_edit``). Again only by an explicit reference: an edit that does not ask for ComfyUI stays on Forge.

Versions 5 and 6 (KLEIN-COMFY-SIZES) are versions 2 and 4 with any size FLUX.2 takes (``KLEIN_SIZE_RANGE``, which cites the
maker) instead of only the two qualified ones. They send the same graphs, so they keep those graph versions. A model
selection froze version 5 until version 8, and an explicit edit freezes version 6; versions 1 to 4 keep their two sizes.

Version 7 (KLEIN-FACE-PASS) is version 5 plus the app's face and hand pass on ComfyUI (``comfy_klein_face_pass``) and one
LoRA, with or without a negative prompt. Only the pass's own switch reaches it (``klein_face_pass``), until its pictures have
been compared.

Version 8 (KLEIN-COMFY-NEG-LORA) is version 5 plus one LoRA, with or without a negative prompt, and no face pass. Each case
sends the graph an earlier version sends for it: 1.0.0 with neither, 1.1.0 with a negative, 1.2.0 with a LoRA and version
7's 1.4.0 with both. A model selection freezes it since KLEIN-V8-PROOF: 19 pictures on the GPU were the same as those
versions' pictures. A saved setting that names version 5 keeps it, unless its new job has both a LoRA and negative words
(``src.pipeline.comfy_lora_negative``).

Not a qualification: nothing here has run through product code on the GPU (see ``QUALIFICATION_STATUS``); the parity
harness in ``tools/qualification/klein_comfy`` is the check against Forge.
"""

from __future__ import annotations

import random
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from src.image_backends.comfy_qwen_image_assets import ComfyModelAsset, QwenImageResources
from src.image_backends.comfy_qwen_image_profile import (
    _FIXED_EMPTY,
    _MAX_SEED,
    _MODEL_KEYS,
    _NO_VAE,
    _UNSUPPORTED_FLAGS,
    _UNSUPPORTED_SECTIONS,
)
from src.image_backends.forge_klein_profile import (
    EDIT_STAGE_CHAIN,
    KLEIN_PROFILE_V1,
    KLEIN_PROFILE_V2,
    KLEIN_PROFILE_V3,
    KLEIN_SIZE_RANGE,
    MODE_SINGLE_REFERENCE_EDIT,
    KleinProfileError,
    _model_key,
    is_klein_transformer_name,
)
from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID
from src.image_backends.size_range import SizeRange, size_allowed, size_refusal

KLEIN_COMFY_FAMILY = "flux2_klein_comfy"
KLEIN_COMFY_PROFILE_ID = "flux2_klein_4b_fp8_comfy"
KLEIN_COMFY_DISPLAY_NAME = "FLUX.2 Klein 4B FP8 (Comfy)"
#: The selectable identity of this profile (what the model list stores). It is not a file on disk: Forge's
#: ``flux-2-klein-4b-fp8.safetensors`` keeps meaning Forge, so the two never collide.
KLEIN_COMFY_MODEL_NAME = "flux-2-klein-4b-fp8-comfy.safetensors"
QUALIFICATION_STATUS = "comfy_parity_not_yet_run"
#: Forge's recipe, with the Comfy spelling of the sampler and scheduler (Forge: ``Euler`` and ``Beta``).
KLEIN_COMFY_STEPS = KLEIN_PROFILE_V1.steps
KLEIN_COMFY_CFG = KLEIN_PROFILE_V1.cfg_scale
KLEIN_COMFY_SAMPLER = KLEIN_PROFILE_V1.sampler.lower()
KLEIN_COMFY_SCHEDULER = KLEIN_PROFILE_V1.scheduler.lower()


class KleinComfyProfileError(KleinProfileError):
    """FLUX.2 Klein on Comfy: the intent is outside the profile's envelope."""


@dataclass(frozen=True, slots=True)
class NagSettings:
    """The ``NAGuidance`` inputs, at the node's own defaults in ComfyUI 0.48.2."""

    scale: float = 5.0
    alpha: float = 0.5
    tau: float = 1.5

    def to_dict(self) -> dict[str, float]:
        return {"nag_scale": self.scale, "nag_alpha": self.alpha, "nag_tau": self.tau}


#: ComfyUI pads both texts to 512 tokens and runs them as one batch, which is where NAG compares them. A longer text gives
#: two shapes, two separate runs and a NAG that silently does nothing. English runs at about 4 characters a token.
NAG_MAX_TEXT_CHARS = 1800


def _asset(role: str, folder: str, source: Any) -> ComfyModelAsset:
    return ComfyModelAsset(role, folder, source.filename, source.size, source.sha256)


# The same three files as Forge (never copied or downloaded): the Comfy model folders reach them through the
# ComfyRuntime ``extra_model_paths.yaml`` (Stable-diffusion, text_encoder and VAE of the Forge model home).
_DIFFUSION = _asset("diffusion_model", "diffusion_models", KLEIN_PROFILE_V1.transformer)
_TEXT_ENCODER = _asset("text_encoder", "text_encoders", KLEIN_PROFILE_V1.text_encoder)
_VAE = _asset("vae", "vae", KLEIN_PROFILE_V1.vae)
_GEOMETRIES: tuple[tuple[int, int], ...] = KLEIN_PROFILE_V1.geometries


@dataclass(frozen=True, slots=True)
class KleinComfyProfile:
    profile_id: str
    display_name: str
    graph_id: str
    graph_version: str
    steps: int
    cfg_scale: float
    sampler: str
    scheduler: str
    version: int = 1
    family: str = KLEIN_COMFY_FAMILY
    backend_id: str = COMFY_IMAGE_BACKEND_ID
    model_name: str = KLEIN_COMFY_MODEL_NAME
    diffusion_model: ComfyModelAsset = _DIFFUSION
    text_encoder: ComfyModelAsset = _TEXT_ENCODER
    vae: ComfyModelAsset = _VAE
    geometries: tuple[tuple[int, int], ...] = _GEOMETRIES
    max_images: int = 1
    modes: tuple[str, ...] = ("txt2img",)
    max_loras: int = 0
    #: Reference pictures of an edit, the edited picture included; 0 is a version without editing.
    max_references: int = 0
    qualification_status: str = QUALIFICATION_STATUS
    #: Warnings only (see ``evaluate_floors``): the 2026-12-20 trial peaked at 11.6 GB of the whole GPU for the 4B.
    resources: QwenImageResources = QwenImageResources(
        min_free_vram_bytes=10 * 1024**3,
        min_free_ram_bytes=12 * 1024**3,
        history_timeout_seconds=600.0,
    )
    structural_transformer: bool = False
    #: Sizes beyond ``geometries``; ``None`` admits only those.
    size_range: SizeRange | None = None
    #: How a negative prompt is applied; ``None`` refuses one (CFG 1 alone has no negative branch).
    nag: NagSettings | None = None

    @property
    def supports_negative_prompt(self) -> bool:
        return self.nag is not None

    @property
    def supports_face_pass(self) -> bool:
        return "adetailer" in self.modes

    @property
    def selectable_steps(self) -> bool:
        return False

    def steps_allowed(self, steps: Any) -> bool:
        return type(steps) is int and steps == self.steps

    @property
    def assets(self) -> tuple[ComfyModelAsset, ...]:
        return (self.diffusion_model, self.text_encoder, self.vae)

    def reference(self) -> dict[str, Any]:
        return {"id": self.profile_id, "version": self.version}


#: KLEIN-NAG-DEFAULT: said where a negative prompt is typed for FLUX.2 Klein on ComfyUI (measured: 1.2 s a picture).
KLEIN_NEGATIVE_COST_NOTE = (
    "A negative prompt adds about a second a picture, and the global negative words count as one. For none, leave "
    "the negative empty and switch the global negative off."
)
KLEIN_COMFY_PROFILE_V1 = KleinComfyProfile(
    profile_id=KLEIN_COMFY_PROFILE_ID,
    display_name=KLEIN_COMFY_DISPLAY_NAME,
    graph_id="flux2_klein_4b_t2i",
    graph_version="1.0.0",
    steps=KLEIN_COMFY_STEPS,
    cfg_scale=KLEIN_COMFY_CFG,
    sampler=KLEIN_COMFY_SAMPLER,
    scheduler=KLEIN_COMFY_SCHEDULER,
)
#: KLEIN-COMFY-2: V1 plus a negative prompt through NAG. Without a negative text it runs exactly V1's graph.
KLEIN_COMFY_PROFILE_V2 = replace(
    KLEIN_COMFY_PROFILE_V1,
    version=2,
    graph_version="1.1.0",
    qualification_status="nag_sitting_passed",
    nag=NagSettings(),
)
#: COMFY-KLEIN-EDIT: V1 plus one LoRA, the Forge profile's own limit. Without a LoRA it runs exactly V1's graph.
KLEIN_COMFY_PROFILE_V3 = replace(
    KLEIN_COMFY_PROFILE_V1,
    version=3,
    graph_version="1.2.0",
    qualification_status="lora_comparison_not_yet_run",
    max_loras=KLEIN_PROFILE_V2.max_loras,
)
#: COMFY-KLEIN-EDIT part 2: V3 plus the edit of one picture with one or two references. An edit takes no LoRA.
KLEIN_COMFY_PROFILE_V4 = replace(
    KLEIN_COMFY_PROFILE_V3,
    version=4,
    graph_version="1.3.0",
    qualification_status="edit_comparison_not_yet_run",
    modes=("txt2img", MODE_SINGLE_REFERENCE_EDIT, "two_reference_edit"),
    max_references=2,
)
#: KLEIN-COMFY-SIZES: V2 and V4 with the sizes FLUX.2 takes. The graphs are the same (the size is one of their values).
KLEIN_COMFY_PROFILE_V5 = replace(KLEIN_COMFY_PROFILE_V2, version=5, size_range=KLEIN_SIZE_RANGE)
KLEIN_COMFY_PROFILE_V6 = replace(KLEIN_COMFY_PROFILE_V4, version=6, size_range=KLEIN_SIZE_RANGE)
#: KLEIN-FACE-PASS: V5 plus the face pass and one LoRA. A picture without either sends V5's graph.
KLEIN_COMFY_PROFILE_V7 = replace(
    KLEIN_COMFY_PROFILE_V5,
    version=7,
    graph_version="1.4.0",
    qualification_status="face_pass_comparison_not_yet_run",
    modes=("txt2img", "adetailer"),
    max_loras=KLEIN_PROFILE_V2.max_loras,
)
#: KLEIN-COMFY-NEG-LORA: V5 plus one LoRA. V7 without its face pass, so it has V7's graphs and graph version.
KLEIN_COMFY_PROFILE_V8 = replace(
    KLEIN_COMFY_PROFILE_V5,
    version=8,
    graph_version=KLEIN_COMFY_PROFILE_V7.graph_version,
    qualification_status="same_picture_comparison_passed",
    max_loras=KLEIN_PROFILE_V2.max_loras,
)
KLEIN_COMFY_LORA_NEGATIVE_PROFILE = KLEIN_COMFY_PROFILE_V8
#: The name of the switch that freezes it (``src.pipeline.klein_face_pass``), as the PC and the phone show it.
KLEIN_FACE_PASS_LABEL = "Face pass on FLUX.2 Klein (not yet proven)"
KLEIN_COMFY_FACE_PASS_PROFILE = KLEIN_COMFY_PROFILE_V7
KLEIN_COMFY_EDIT_PROFILE = KLEIN_COMFY_PROFILE_V6
KLEIN_EDIT_STAGES: tuple[str, ...] = tuple(EDIT_STAGE_CHAIN)
KLEIN_COMFY_PROFILES: tuple[KleinComfyProfile, ...] = (
    KLEIN_COMFY_PROFILE_V1,
    KLEIN_COMFY_PROFILE_V2,
    KLEIN_COMFY_PROFILE_V3,
    KLEIN_COMFY_PROFILE_V4,
    KLEIN_COMFY_PROFILE_V5,
    KLEIN_COMFY_PROFILE_V6,
    KLEIN_COMFY_PROFILE_V7,
    KLEIN_COMFY_PROFILE_V8,
)
#: What selecting the model freezes: V8, whose pictures equal V5's without a LoRA and V3's with one (19 pictures, 26
#: December 2026). V3, V4, V6 and V7 still need their own reference.
LATEST_KLEIN_COMFY_PROFILE = KLEIN_COMFY_PROFILE_V8
_BY_ID: dict[str, tuple[KleinComfyProfile, ...]] = {
    LATEST_KLEIN_COMFY_PROFILE.profile_id: KLEIN_COMFY_PROFILES
}


def is_klein_comfy_model_name(name: str | None) -> bool:
    """Exact identity match (never a substring): the Forge file name is *not* this profile."""

    return bool(name) and _model_key(str(name)) == _model_key(KLEIN_COMFY_MODEL_NAME)


def klein_comfy_profile_for_model(name: str | None) -> KleinComfyProfile | None:
    return LATEST_KLEIN_COMFY_PROFILE if is_klein_comfy_model_name(name) else None


def klein_comfy_twin(model_name: str | None, reference: Any) -> KleinComfyProfile | None:
    """The Comfy profile that runs the same files as this Forge Klein 4B selection, or ``None``: the one mapping.

    Both the exact Forge file name and its frozen Forge profile are needed, so Klein 9B, any other FLUX file and a job
    without its profile never map. Only the "Automatic" engine choice uses it; it never applies to a hand-picked engine.
    """

    if not is_klein_transformer_name(model_name) or not isinstance(reference, Mapping):
        return None
    forge = tuple(p.reference() for p in (KLEIN_PROFILE_V1, KLEIN_PROFILE_V2, KLEIN_PROFILE_V3))
    return LATEST_KLEIN_COMFY_PROFILE if dict(reference) in forge else None


def klein_comfy_profile_for_reference(reference: Any) -> KleinComfyProfile | None:
    """Resolve a persisted ``{"id", "version"}``; ``None`` if it is not this id. An unknown version raises."""

    if not isinstance(reference, Mapping):
        return None
    published = _BY_ID.get(str(reference.get("id") or ""))
    if published is None:
        return None
    if type(reference.get("version")) is int:
        for profile in published:
            if dict(reference) == profile.reference():
                return profile
    raise KleinComfyProfileError(
        f"Unsupported {published[-1].display_name} profile reference; only immutable "
        + ", ".join(f"v{p.version}" for p in published)
        + " supported"
    )


def frozen_klein_comfy_profile(backend_options: Any) -> KleinComfyProfile | None:
    image = backend_options.get("image") if isinstance(backend_options, Mapping) else None
    reference = image.get("model_profile") if isinstance(image, Mapping) else None
    return klein_comfy_profile_for_reference(reference)


def klein_comfy_selected(config: Mapping[str, Any]) -> KleinComfyProfile | None:
    stage = config.get("txt2img")
    for section in (config, stage) if isinstance(stage, Mapping) else (config,):
        for key in _MODEL_KEYS:
            profile = klein_comfy_profile_for_model(str(section.get(key) or ""))
            if profile is not None:
                return profile
    return None


def runs_klein_face_pass(backend_options: Any, stages: Any) -> bool:
    """A job whose frozen Klein profile has the face pass, and which asks for it."""

    profile = frozen_klein_comfy_profile(backend_options)
    return profile is not None and profile.supports_face_pass and "adetailer" in stages


def is_klein_comfy_selection(backend_options: Any, model_name: Any) -> bool:
    """Whether work runs the Klein leg of the Comfy image backend (its frozen profile, or its exact model identity)."""

    return (
        frozen_klein_comfy_profile(backend_options) is not None
        or klein_comfy_profile_for_model(str(model_name or "")) is not None
    )


def _same_name(value: Any, expected: str) -> bool:
    return str(value).strip().lower() == expected.lower()


def check_klein_comfy_negative(profile: KleinComfyProfile, negative: Any, prompt: Any = "") -> None:
    """Refuse a negative prompt this profile version cannot apply; an empty one always passes."""

    text = str(negative or "").strip()
    if not text:
        return
    if not profile.supports_negative_prompt:
        raise KleinComfyProfileError(
            f"{profile.display_name} v{profile.version} takes no negative prompt: it runs at CFG "
            f"{profile.cfg_scale:g}, where a negative text has no effect without NAG (version 2)"
        )
    if "<lora:" in text.lower():
        raise KleinComfyProfileError(
            f"{profile.display_name} takes no LoRA tags in its negative prompt"
        )
    if max(len(text), len(str(prompt or "").strip())) > NAG_MAX_TEXT_CHARS:
        raise KleinComfyProfileError(
            f"{profile.display_name} uses a negative prompt only when the prompt and the negative prompt are each at "
            f"most {NAG_MAX_TEXT_CHARS} characters"
        )


def validate_klein_comfy_config(
    profile: KleinComfyProfile,
    config: Mapping[str, Any],
    *,
    negative: str = "",
    model_name: Any = None,
) -> None:
    """Refuse settings outside the profile's envelope (text-to-image, its sizes and its locked recipe)."""

    name = profile.display_name
    if model_name is not None and _model_key(str(model_name)) != _model_key(profile.model_name):
        raise KleinComfyProfileError(f"{name} requires its exact model selection")
    check_klein_comfy_negative(profile, negative)
    stage = config.get("txt2img")
    sections = (config, stage) if isinstance(stage, Mapping) else (config,)
    for section in sections:
        check_klein_comfy_negative(profile, section.get("negative_prompt"))
        for key in _FIXED_EMPTY:
            if key != "negative_prompt" and str(section.get(key) or "").strip():
                raise KleinComfyProfileError(f"{name} takes no {key.replace('_', ' ')}")
        for key in _UNSUPPORTED_FLAGS:
            if key == "adetailer_enabled" and profile.supports_face_pass:
                continue  # its settings have their own check (``comfy_klein_face_pass``)
            if section.get(key) not in (None, False, "", 0, [], {}):
                raise KleinComfyProfileError(f"{name} does not support '{key}'")
        for key in _UNSUPPORTED_SECTIONS:
            if key == "adetailer" and profile.supports_face_pass:
                continue
            value = section.get(key)
            if isinstance(value, Mapping) and value.get("enabled") is False:
                continue  # switched off (a Forge Klein job always states its prompt optimizer as off)
            if value not in (None, False, "", {}):
                raise KleinComfyProfileError(f"{name} does not support '{key}'")
        steps = section.get("steps")
        if steps not in (None, 0) and not profile.steps_allowed(steps):
            raise KleinComfyProfileError(f"{name} runs exactly {profile.steps} steps")
        cfg = section.get("cfg_scale")
        if cfg not in (None, 0) and float(cfg) != profile.cfg_scale:
            raise KleinComfyProfileError(f"{name} runs exactly CFG {profile.cfg_scale:g}")
        for key in ("sampler_name", "sampler"):
            if section.get(key) not in (None, "") and not _same_name(section[key], profile.sampler):
                raise KleinComfyProfileError(f"{name} runs exactly the {profile.sampler} sampler")
        if section.get("scheduler") not in (None, "") and not _same_name(
            section["scheduler"], profile.scheduler
        ):
            raise KleinComfyProfileError(f"{name} runs exactly the {profile.scheduler} scheduler")
        vae = section.get("vae")
        if vae is not None and str(vae).strip().lower() not in _NO_VAE:
            raise KleinComfyProfileError(f"{name} takes no VAE choice (it loads its own)")
    width, height = config.get("width"), config.get("height")
    if width is not None and height is not None:
        _check_size(profile, width, height)


def _check_size(profile: KleinComfyProfile, width: Any, height: Any) -> None:
    if not size_allowed(profile.geometries, profile.size_range, width, height):
        reason = size_refusal(profile.geometries, profile.size_range, width, height)
        raise KleinComfyProfileError(f"{profile.display_name}: {reason}")


def validate_klein_comfy_njr(njr: Any, stage_names: list[str] | None = None) -> None:
    """Pure admission check of a persisted/replayed NJR (a no-op for every other model)."""

    from src.image_backends.image_backend_types import resolve_image_backend_id

    options = getattr(njr, "backend_options", None) or {}
    model_name = getattr(njr, "base_model", None)
    frozen = frozen_klein_comfy_profile(options)
    selected = klein_comfy_profile_for_model(model_name)
    profile = frozen or selected
    if profile is None:
        return
    if (
        selected is None
        or frozen is None
        or resolve_image_backend_id(options) != profile.backend_id
    ):
        raise KleinComfyProfileError(
            f"{profile.display_name} requires its frozen profile on the '{profile.backend_id}' backend"
        )
    stages = (
        list(stage_names)
        if stage_names is not None
        else [
            s.stage_type
            for s in getattr(njr, "stage_chain", None) or ()
            if getattr(s, "enabled", False)
        ]
    )
    if profile.max_references and tuple(stages) == KLEIN_EDIT_STAGES:
        _validate_klein_comfy_edit_njr(profile, njr)
        return
    pictures = len(getattr(njr, "input_image_paths", None) or ())
    if profile.supports_face_pass and stages == ["adetailer"]:
        if pictures != 1:
            raise KleinComfyProfileError(
                f"{profile.display_name} needs exactly one picture for a face pass on its own"
            )
        pictures = 0
    elif "adetailer" in stages and not profile.supports_face_pass:
        raise KleinComfyProfileError(
            f"{profile.display_name} supports only txt2img: this job asks for the face pass, which is off for this "
            f"model. Switch on '{KLEIN_FACE_PASS_LABEL}', or switch the face pass off"
        )
    elif stages != ["txt2img"] and not (
        profile.supports_face_pass and stages == ["txt2img", "adetailer"]
    ):
        raise KleinComfyProfileError(
            f"{profile.display_name} supports only txt2img"
            + (" and the face pass after it" if profile.supports_face_pass else "")
        )
    if (
        pictures
        or (getattr(njr, "lora_tags", None) and not profile.max_loras)
        or getattr(njr, "positive_embeddings", None)
        or getattr(njr, "negative_embeddings", None)
    ):
        raise KleinComfyProfileError(
            f"{profile.display_name} takes no input images"
            + (" or embeddings" if profile.max_loras else ", LoRAs or embeddings")
        )
    check_klein_comfy_negative(
        profile, getattr(njr, "negative_prompt", ""), getattr(njr, "positive_prompt", "")
    )


def _validate_klein_comfy_edit_njr(profile: KleinComfyProfile, njr: Any) -> None:
    from src.image_backends.comfy_klein_edit import klein_edit_references

    if getattr(njr, "positive_embeddings", None) or getattr(njr, "negative_embeddings", None):
        raise KleinComfyProfileError(f"{profile.display_name} takes no embeddings")
    stage = next(
        s
        for s in getattr(njr, "stage_chain", None) or ()
        if s.stage_type in KLEIN_EDIT_STAGES and getattr(s, "enabled", False)
    )
    klein_edit_references(
        profile,
        stage.to_dict(),
        input_paths=list(getattr(njr, "input_image_paths", None) or ()),
        prompt=str(getattr(njr, "positive_prompt", "") or ""),
        negative=str(getattr(njr, "negative_prompt", "") or ""),
        declared_loras=getattr(njr, "lora_tags", None),
    )


@dataclass(frozen=True, slots=True)
class KleinComfyPlan:
    width: int
    height: int
    seed: int
    requested_seed: int | None


def resolve_klein_comfy_plan(
    profile: KleinComfyProfile,
    *,
    width: Any,
    height: Any,
    seed: Any,
    images: Any = 1,
    rng: random.Random | None = None,
) -> KleinComfyPlan:
    if images not in (None, 1):
        raise KleinComfyProfileError(f"{profile.display_name} makes one image per job")
    if width is None and height is None:
        width, height = profile.geometries[0]
    _check_size(profile, width, height)
    requested = seed if type(seed) is int and not isinstance(seed, bool) else None
    if requested is not None and not 0 <= requested <= _MAX_SEED:
        if requested != -1:
            raise KleinComfyProfileError(f"{profile.display_name} seeds run from 0 to {_MAX_SEED}")
        requested = None
    actual = (
        requested if requested is not None else (rng or random.SystemRandom()).randint(0, _MAX_SEED)
    )
    return KleinComfyPlan(int(width), int(height), actual, requested)


__all__ = [
    "KLEIN_COMFY_EDIT_PROFILE",
    "KLEIN_COMFY_DISPLAY_NAME",
    "KLEIN_COMFY_FACE_PASS_PROFILE",
    "KLEIN_COMFY_LORA_NEGATIVE_PROFILE",
    "KLEIN_FACE_PASS_LABEL",
    "KLEIN_COMFY_MODEL_NAME",
    "KLEIN_COMFY_PROFILES",
    "KLEIN_COMFY_PROFILE_ID",
    "KLEIN_COMFY_PROFILE_V1",
    "KLEIN_COMFY_PROFILE_V2",
    "KLEIN_COMFY_PROFILE_V3",
    "KLEIN_COMFY_PROFILE_V4",
    "KLEIN_COMFY_PROFILE_V5",
    "KLEIN_COMFY_PROFILE_V6",
    "KLEIN_COMFY_PROFILE_V7",
    "KLEIN_COMFY_PROFILE_V8",
    "KLEIN_EDIT_STAGES",
    "LATEST_KLEIN_COMFY_PROFILE",
    "NAG_MAX_TEXT_CHARS",
    "QUALIFICATION_STATUS",
    "KleinComfyPlan",
    "KleinComfyProfile",
    "KleinComfyProfileError",
    "NagSettings",
    "check_klein_comfy_negative",
    "frozen_klein_comfy_profile",
    "is_klein_comfy_model_name",
    "is_klein_comfy_selection",
    "klein_comfy_profile_for_model",
    "klein_comfy_profile_for_reference",
    "klein_comfy_selected",
    "runs_klein_face_pass",
    "klein_comfy_twin",
    "resolve_klein_comfy_plan",
    "validate_klein_comfy_config",
    "validate_klein_comfy_njr",
]
