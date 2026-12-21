"""KLEIN-COMFY-1: the immutable FLUX.2 Klein 4B FP8 profile on the managed ComfyUI; pure intent contracts.

The same model, files and locked recipe as the Forge profile (``forge_klein_profile``: 4 steps, CFG 1, Euler, Beta, no
negative prompt, the two qualified sizes), run through StableNew's managed ComfyUI (the ``comfyui`` image backend). Forge
stays the default and the fallback: Comfy is opt-in through its own model identity (``KLEIN_COMFY_MODEL_NAME``), which the
model list offers beside the Forge checkpoint when the Comfy files are in place. The identity is not a file: the loader
reads the Forge profile's real file (``diffusion_model.filename``) from the Comfy model folders.

Text-to-image only. No negative prompt (NAG is the next package), no face pass, no LoRA, no editing. This module does no
I/O, GPU, model or runtime work; the frozen graph lives in ``comfy_klein_graphs``.

Not a qualification: nothing here has run through product code on the GPU (see ``QUALIFICATION_STATUS``); the parity
harness in ``tools/qualification/klein_comfy`` is the check against Forge.
"""

from __future__ import annotations

import random
from collections.abc import Mapping
from dataclasses import dataclass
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
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V1, KleinProfileError, _model_key
from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID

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
    #: Editing (the Forge profile's single-reference edit) is not on Comfy yet.
    modes: tuple[str, ...] = ("txt2img",)
    max_loras: int = 0
    qualification_status: str = QUALIFICATION_STATUS
    #: Warnings only (see ``evaluate_floors``): the 2026-12-20 trial peaked at 11.6 GB of the whole GPU for the 4B.
    resources: QwenImageResources = QwenImageResources(
        min_free_vram_bytes=10 * 1024**3,
        min_free_ram_bytes=12 * 1024**3,
        history_timeout_seconds=600.0,
    )
    structural_transformer: bool = False
    #: Only the two qualified sizes are admitted.
    size_range: None = None

    @property
    def supports_negative_prompt(self) -> bool:
        """None: refused as on Forge (CFG 1 has no negative branch; NAG is a later package)."""
        return False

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
KLEIN_COMFY_PROFILES: tuple[KleinComfyProfile, ...] = (KLEIN_COMFY_PROFILE_V1,)
LATEST_KLEIN_COMFY_PROFILE = KLEIN_COMFY_PROFILES[-1]
_BY_ID: dict[str, tuple[KleinComfyProfile, ...]] = {
    LATEST_KLEIN_COMFY_PROFILE.profile_id: KLEIN_COMFY_PROFILES
}


def is_klein_comfy_model_name(name: str | None) -> bool:
    """Exact identity match (never a substring): the Forge file name is *not* this profile."""

    return bool(name) and _model_key(str(name)) == _model_key(KLEIN_COMFY_MODEL_NAME)


def klein_comfy_profile_for_model(name: str | None) -> KleinComfyProfile | None:
    return LATEST_KLEIN_COMFY_PROFILE if is_klein_comfy_model_name(name) else None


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


def is_klein_comfy_selection(backend_options: Any, model_name: Any) -> bool:
    """Whether work runs the Klein leg of the Comfy image backend (its frozen profile, or its exact model identity)."""

    return (
        frozen_klein_comfy_profile(backend_options) is not None
        or klein_comfy_profile_for_model(str(model_name or "")) is not None
    )


def _same_name(value: Any, expected: str) -> bool:
    return str(value).strip().lower() == expected.lower()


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
    if str(negative or "").strip():
        raise KleinComfyProfileError(f"{name} takes no negative prompt")
    stage = config.get("txt2img")
    sections = (config, stage) if isinstance(stage, Mapping) else (config,)
    for section in sections:
        for key in _FIXED_EMPTY:
            if str(section.get(key) or "").strip():
                raise KleinComfyProfileError(f"{name} takes no {key.replace('_', ' ')}")
        for key in _UNSUPPORTED_FLAGS:
            if section.get(key) not in (None, False, "", 0, [], {}):
                raise KleinComfyProfileError(f"{name} does not support '{key}'")
        for key in _UNSUPPORTED_SECTIONS:
            if section.get(key) not in (None, False, "", {}):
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
    if width is not None and height is not None and (width, height) not in profile.geometries:
        sizes = ", ".join(f"{w}x{h}" for w, h in profile.geometries)
        raise KleinComfyProfileError(f"{name} runs only these sizes: {sizes}")


def validate_klein_comfy_njr(njr: Any, stage_names: list[str] | None = None) -> None:
    """Pure admission check of a persisted/replayed NJR (a no-op for every other model)."""

    from src.image_backends.image_backend_types import resolve_image_backend_id

    options = getattr(njr, "backend_options", None) or {}
    model_name = getattr(njr, "base_model", None)
    frozen = frozen_klein_comfy_profile(options)
    selected = klein_comfy_profile_for_model(model_name)
    profile = selected or frozen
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
    if stages != ["txt2img"]:
        raise KleinComfyProfileError(f"{profile.display_name} supports only txt2img")
    if (
        getattr(njr, "input_image_paths", None)
        or getattr(njr, "lora_tags", None)
        or getattr(njr, "positive_embeddings", None)
        or getattr(njr, "negative_embeddings", None)
    ):
        raise KleinComfyProfileError(
            f"{profile.display_name} takes no input images, LoRAs or embeddings"
        )
    if str(getattr(njr, "negative_prompt", "") or "").strip():
        raise KleinComfyProfileError(f"{profile.display_name} takes no negative prompt")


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
    if (width, height) not in profile.geometries:
        sizes = ", ".join(f"{w}x{h}" for w, h in profile.geometries)
        raise KleinComfyProfileError(f"{profile.display_name} runs only these sizes: {sizes}")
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
    "KLEIN_COMFY_DISPLAY_NAME",
    "KLEIN_COMFY_MODEL_NAME",
    "KLEIN_COMFY_PROFILES",
    "KLEIN_COMFY_PROFILE_ID",
    "KLEIN_COMFY_PROFILE_V1",
    "LATEST_KLEIN_COMFY_PROFILE",
    "QUALIFICATION_STATUS",
    "KleinComfyPlan",
    "KleinComfyProfile",
    "KleinComfyProfileError",
    "frozen_klein_comfy_profile",
    "is_klein_comfy_model_name",
    "is_klein_comfy_selection",
    "klein_comfy_profile_for_model",
    "klein_comfy_profile_for_reference",
    "klein_comfy_selected",
    "resolve_klein_comfy_plan",
    "validate_klein_comfy_config",
    "validate_klein_comfy_njr",
]
