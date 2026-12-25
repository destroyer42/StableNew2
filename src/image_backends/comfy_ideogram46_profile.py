"""IMG-IDEOGRAM46: the immutable Ideogram 4.6 dev (int8) profile on the managed ComfyUI; pure intent contracts.

Ideogram 4.6 dev runs text-to-image through StableNew's managed ComfyUI (the ``comfyui`` image backend), beside the
Ideogram 4.0 profile on Diffusers (``diffusers_ideogram4_profile``), which stays selectable and unchanged. Values come
from the model repository's own ComfyUI files and a GPU trial on 2026-12-20 (sizes, 12 steps, 11.5 GiB VRAM peak).
This module does no I/O, GPU, model or runtime work. The frozen graphs live in ``comfy_ideogram46_graphs``.

Not a qualification: nothing here has run through product code on the GPU yet (see ``QUALIFICATION_STATUS``).
Version 4 (KLEIN-COMFY-SIZES) is version 2 with any size the model takes (``IDEOGRAM46_SIZE_RANGE``) and the same graph.
Version 3 (IMG-IDEOGRAM46-EDIT) only edits one existing picture (``comfy_ideogram46_edit``) and is reached only by its
frozen reference: a selected model name gets version 4, so text-to-image work does not change.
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
    _UNSUPPORTED_FLAGS,
    _UNSUPPORTED_SECTIONS,
)
from src.image_backends.forge_klein_profile import (
    EDIT_STAGE_CHAIN,
    MODE_SINGLE_REFERENCE_EDIT,
    KleinProfileError,
    _model_key,
)
from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID
from src.image_backends.size_range import (
    SizeRange,
    other_sizes_text,
    size_allowed,
    size_refusal,
)

IDEOGRAM46_FAMILY = "ideogram4_comfy"
IDEOGRAM46_REPO_ID = "ideogram-ai/Ideogram-4.6-dev-Comfy"
IDEOGRAM46_REVISION = "d93b2476272e07ca999f8931ed950b7d8691c2ac"
#: Shown where the Ideogram 4.0 licence note is shown.
IDEOGRAM46_LICENCE = (
    "Ideogram 4.6 dev licence (non-commercial, or commercial while yearly revenue is under US$1M; "
    "no paid service or API)"
)
QUALIFICATION_STATUS = "comfy_trial_20261220_not_product_run"
#: ``steps``, the scheduler constants and the sampler are the trial's working values, fixed per graph version.
IDEOGRAM46_STEPS = 12
IDEOGRAM46_SAMPLER = "euler"
IDEOGRAM46_SCHEDULER = "Ideogram4Scheduler (mu 1.25, std 2.25, alpha 0.25)"
IDEOGRAM46_MODEL_FILE = "ideogram_4.6_int8_convrot.safetensors"


class Ideogram46ProfileError(KleinProfileError):
    """Ideogram 4.6 intent is outside its v1 envelope."""


_DIFFUSION = ComfyModelAsset(
    "diffusion_model",
    "diffusion_models",
    IDEOGRAM46_MODEL_FILE,
    9_588_217_306,
    "065b12b2ccd96cf7a79a89d8bb8bd932e7fd756b24ed249c980d1a712042d5af",
)
_TEXT_ENCODER = ComfyModelAsset(
    "text_encoder",
    "text_encoders",
    "qwen3vl_8b_int8_convrot.safetensors",
    9_350_798_360,
    "8bfd0f6e12abf2d2d697ecc888e5e90b0d6741d6708f05799f53afa560452e8f",
)
_VAE = ComfyModelAsset(
    "vae",
    "vae",
    "flux2-vae.safetensors",
    336_211_292,
    "868fe7b343cc8f3a19dbcfcafbc3d5f888802be3f89bd81b65b3621a066ce8f3",
)
#: The prompt writer's LoRA on the text encoder (a separate ComfyUI request before the picture).
_MAGIC_LORA = ComfyModelAsset(
    "magic_prompt_lora",
    "loras",
    "qwen3vl_8b_ideogram_4.6_magic_prompt_lora_bf16.safetensors",
    840_052_936,
    "6619532aa6cd3ee869a5efeb7f808b35fbdf48c0e96e52bcba24fdcedf2670c0",
)
#: The four sizes the trial ran (40 of 40 runs ok); the first is the default.
_GEOMETRIES: tuple[tuple[int, int], ...] = ((1024, 1024), (896, 1152), (1152, 896), (1536, 1536))


@dataclass(frozen=True, slots=True)
class Ideogram46Profile:
    profile_id: str
    display_name: str
    diffusion_model: ComfyModelAsset
    graph_id: str
    graph_version: str
    steps: int
    sampler: str
    scheduler: str
    version: int = 1
    family: str = IDEOGRAM46_FAMILY
    backend_id: str = COMFY_IMAGE_BACKEND_ID
    repo_id: str = IDEOGRAM46_REPO_ID
    revision: str = IDEOGRAM46_REVISION
    licence: str = IDEOGRAM46_LICENCE
    text_encoder: ComfyModelAsset = _TEXT_ENCODER
    vae: ComfyModelAsset = _VAE
    magic_lora: ComfyModelAsset = _MAGIC_LORA
    geometries: tuple[tuple[int, int], ...] = _GEOMETRIES
    max_images: int = 1
    modes: tuple[str, ...] = ("txt2img",)
    max_loras: int = 0
    cfg_scale: float = 1.0
    qualification_status: str = QUALIFICATION_STATUS
    resources: QwenImageResources = QwenImageResources(
        min_free_vram_bytes=12 * 1024**3,
        min_free_ram_bytes=16 * 1024**3,
        history_timeout_seconds=900.0,
    )
    structural_transformer: bool = False
    #: Sizes beyond ``geometries`` (the ones that were run); ``None`` admits only those.
    size_range: SizeRange | None = None

    @property
    def model_name(self) -> str:
        return self.diffusion_model.filename

    @property
    def edits(self) -> bool:
        """Whether this version edits one existing picture (and does nothing else)."""
        return self.modes == (MODE_SINGLE_REFERENCE_EDIT,)

    @property
    def supports_negative_prompt(self) -> bool:
        """None: the 4.6 graph has no negative branch and no CFG."""
        return False

    @property
    def selectable_steps(self) -> bool:
        return False

    def steps_allowed(self, steps: Any) -> bool:
        return type(steps) is int and steps == self.steps

    @property
    def assets(self) -> tuple[ComfyModelAsset, ...]:
        return (self.diffusion_model, self.text_encoder, self.vae)

    @property
    def caption_assets(self) -> tuple[ComfyModelAsset, ...]:
        """Needed only when the prompt writer runs (a plain-text prompt); an authored JSON caption skips it."""
        return (self.magic_lora,)

    def reference(self) -> dict[str, Any]:
        return {"id": self.profile_id, "version": self.version}


IDEOGRAM46_PROFILE_V1 = Ideogram46Profile(
    profile_id="ideogram_46_dev_int8_comfy",
    display_name="Ideogram 4.6 dev int8 (Comfy)",
    diffusion_model=_DIFFUSION,
    graph_id="ideogram_46_t2i",
    graph_version="1.0.0",
    steps=IDEOGRAM46_STEPS,
    sampler=IDEOGRAM46_SAMPLER,
    scheduler=IDEOGRAM46_SCHEDULER,
)
#: IDEOGRAM46-LORA-SLOT: v2 adds LoRAs (``comfy_ideogram46_lora``); everything else is v1. ComfyUI chains any number; three
#: is StableNew's bound, as for Qwen-Image. v1 keeps refusing them.
IDEOGRAM46_MAX_LORAS = 3
IDEOGRAM46_PROFILE_V2 = replace(
    IDEOGRAM46_PROFILE_V1, version=2, graph_version="1.1.0", max_loras=IDEOGRAM46_MAX_LORAS
)
#: IMG-IDEOGRAM46-EDIT: the same files and sampling, its own graph, one source picture and no LoRA.
IDEOGRAM46_PROFILE_V3 = replace(
    IDEOGRAM46_PROFILE_V1,
    version=3,
    graph_id="ideogram_46_edit",
    graph_version="1.0.0",
    modes=(MODE_SINGLE_REFERENCE_EDIT,),
)
#: What the maker says Ideogram 4.6 takes (read 2026-12-24): both sides a multiple of 16 and at least 256, at most
#: 4096x4096 pixels in all (https://huggingface.co/ideogram-ai/Ideogram-4.6-dev), and sides up to 8192 at no more than 6:1
#: (docs/inference.md of https://github.com/ideogram-oss/ideogram4.6). ComfyUI's Ideogram4Scheduler has the same side limits.
IDEOGRAM46_SIZE_RANGE = SizeRange(
    stride=16, min_side=256, max_side=8192, max_aspect=6.0, max_pixels=4096 * 4096
)
IDEOGRAM46_PROFILE_V4 = replace(IDEOGRAM46_PROFILE_V2, version=4, size_range=IDEOGRAM46_SIZE_RANGE)
IDEOGRAM46_EDIT_PROFILE = IDEOGRAM46_PROFILE_V3
IDEOGRAM46_EDIT_STAGES: tuple[str, ...] = tuple(EDIT_STAGE_CHAIN)
IDEOGRAM46_PROFILES: tuple[Ideogram46Profile, ...] = (
    IDEOGRAM46_PROFILE_V1,
    IDEOGRAM46_PROFILE_V2,
    IDEOGRAM46_PROFILE_V3,
    IDEOGRAM46_PROFILE_V4,
)
#: What a selected model name gets: the newest text-to-image version, never the edit.
LATEST_IDEOGRAM46_PROFILE = IDEOGRAM46_PROFILE_V4
_BY_ID: dict[str, tuple[Ideogram46Profile, ...]] = {
    LATEST_IDEOGRAM46_PROFILE.profile_id: IDEOGRAM46_PROFILES
}


def is_ideogram46_model_name(name: str | None) -> bool:
    return bool(name) and _model_key(str(name)) == _model_key(IDEOGRAM46_MODEL_FILE)


def ideogram46_profile_for_model(name: str | None) -> Ideogram46Profile | None:
    return LATEST_IDEOGRAM46_PROFILE if is_ideogram46_model_name(name) else None


def ideogram46_profile_for_reference(reference: Any) -> Ideogram46Profile | None:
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
    raise Ideogram46ProfileError(
        f"Unsupported {published[-1].display_name} profile reference; only immutable "
        + ", ".join(f"v{p.version}" for p in published)
        + " supported"
    )


def frozen_ideogram46_profile(backend_options: Any) -> Ideogram46Profile | None:
    image = backend_options.get("image") if isinstance(backend_options, Mapping) else None
    reference = image.get("model_profile") if isinstance(image, Mapping) else None
    return ideogram46_profile_for_reference(reference)


def ideogram46_selected(config: Mapping[str, Any]) -> Ideogram46Profile | None:
    stage = config.get("txt2img")
    for section in (config, stage) if isinstance(stage, Mapping) else (config,):
        for key in _MODEL_KEYS:
            profile = ideogram46_profile_for_model(str(section.get(key) or ""))
            if profile is not None:
                return profile
    return None


def is_ideogram46_selection(backend_options: Any, model_name: Any) -> bool:
    """Whether work runs the 4.6 leg of the Comfy image backend (its frozen profile, or its exact model name)."""

    return (
        frozen_ideogram46_profile(backend_options) is not None
        or ideogram46_profile_for_model(str(model_name or "")) is not None
    )


def validate_ideogram46_config(
    profile: Ideogram46Profile,
    config: Mapping[str, Any],
    *,
    negative: str = "",
    model_name: Any = None,
) -> None:
    """Refuse settings outside the profile's envelope (text-to-image, its sizes, no negative prompt, no CFG)."""

    if model_name is not None and _model_key(str(model_name)) != _model_key(profile.model_name):
        raise Ideogram46ProfileError(f"{profile.display_name} requires its exact model selection")
    if str(negative or "").strip():
        raise Ideogram46ProfileError(f"{profile.display_name} takes no negative prompt")
    stage = config.get("txt2img")
    sections = (config, stage) if isinstance(stage, Mapping) else (config,)
    for section in sections:
        for key in _FIXED_EMPTY:
            if str(section.get(key) or "").strip():
                raise Ideogram46ProfileError(
                    f"{profile.display_name} takes no {key.replace('_', ' ')}"
                )
        for key in _UNSUPPORTED_FLAGS:
            if section.get(key) not in (None, False, "", 0, [], {}):
                raise Ideogram46ProfileError(f"{profile.display_name} does not support '{key}'")
        for key in _UNSUPPORTED_SECTIONS:
            if section.get(key) not in (None, False, "", {}):
                raise Ideogram46ProfileError(f"{profile.display_name} does not support '{key}'")
        steps = section.get("steps")
        if steps not in (None, 0) and not profile.steps_allowed(steps):
            raise Ideogram46ProfileError(
                f"{profile.display_name} runs exactly {profile.steps} steps"
            )
        cfg = section.get("cfg_scale")
        if cfg not in (None, 0) and float(cfg) != profile.cfg_scale:
            raise Ideogram46ProfileError(f"{profile.display_name} takes no CFG scale")
    width, height = config.get("width"), config.get("height")
    if width is not None and height is not None:
        _check_size(profile, width, height)


def _check_size(profile: Ideogram46Profile, width: Any, height: Any) -> None:
    if not size_allowed(profile.geometries, profile.size_range, width, height):
        reason = size_refusal(profile.geometries, profile.size_range, width, height)
        raise Ideogram46ProfileError(f"{profile.display_name}: {reason}")


def validate_ideogram46_njr(njr: Any, stage_names: list[str] | None = None) -> None:
    """Pure admission check of a persisted/replayed NJR (a no-op for every other model)."""

    from src.image_backends.image_backend_types import resolve_image_backend_id

    options = getattr(njr, "backend_options", None) or {}
    model_name = getattr(njr, "base_model", None)
    frozen = frozen_ideogram46_profile(options)
    selected = ideogram46_profile_for_model(model_name)
    profile = frozen or selected  # the frozen version decides, not the newest
    if profile is None:
        return
    if (
        selected is None
        or frozen is None
        or resolve_image_backend_id(options) != profile.backend_id
    ):
        raise Ideogram46ProfileError(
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
    if profile.edits:
        if tuple(stages) != IDEOGRAM46_EDIT_STAGES:
            raise Ideogram46ProfileError(
                f"{profile.display_name} v{profile.version} only edits one existing picture"
            )
        from src.image_backends.comfy_ideogram46_edit import edit_source_from_njr

        edit_source_from_njr(profile, njr)
        return
    if stages != ["txt2img"]:
        raise Ideogram46ProfileError(f"{profile.display_name} supports only txt2img")
    if (
        getattr(njr, "input_image_paths", None)
        or (getattr(njr, "lora_tags", None) and not profile.max_loras)
        or getattr(njr, "positive_embeddings", None)
        or getattr(njr, "negative_embeddings", None)
    ):
        raise Ideogram46ProfileError(
            f"{profile.display_name} takes no input images"
            + (" or embeddings" if profile.max_loras else ", LoRAs or embeddings")
        )
    if str(getattr(njr, "negative_prompt", "") or "").strip():
        raise Ideogram46ProfileError(f"{profile.display_name} takes no negative prompt")


@dataclass(frozen=True, slots=True)
class Ideogram46Plan:
    width: int
    height: int
    seed: int
    requested_seed: int | None


def resolve_ideogram46_plan(
    profile: Ideogram46Profile,
    *,
    width: Any,
    height: Any,
    seed: Any,
    images: Any = 1,
    rng: random.Random | None = None,
) -> Ideogram46Plan:
    if images not in (None, 1):
        raise Ideogram46ProfileError(f"{profile.display_name} makes one image per job")
    if width is None and height is None:
        width, height = profile.geometries[0]
    _check_size(profile, width, height)
    requested = seed if type(seed) is int and not isinstance(seed, bool) else None
    if requested is not None and not 0 <= requested <= _MAX_SEED:
        if requested != -1:
            raise Ideogram46ProfileError(f"{profile.display_name} seeds run from 0 to {_MAX_SEED}")
        requested = None
    actual = (
        requested if requested is not None else (rng or random.SystemRandom()).randint(0, _MAX_SEED)
    )
    return Ideogram46Plan(int(width), int(height), actual, requested)


__all__ = [
    "IDEOGRAM46_EDIT_PROFILE",
    "IDEOGRAM46_EDIT_STAGES",
    "IDEOGRAM46_LICENCE",
    "IDEOGRAM46_MAX_LORAS",
    "IDEOGRAM46_MODEL_FILE",
    "IDEOGRAM46_PROFILES",
    "IDEOGRAM46_PROFILE_V1",
    "IDEOGRAM46_PROFILE_V2",
    "IDEOGRAM46_PROFILE_V3",
    "IDEOGRAM46_PROFILE_V4",
    "LATEST_IDEOGRAM46_PROFILE",
    "QUALIFICATION_STATUS",
    "Ideogram46Plan",
    "Ideogram46Profile",
    "Ideogram46ProfileError",
    "frozen_ideogram46_profile",
    "ideogram46_policy_note",
    "ideogram46_profile_for_model",
    "ideogram46_profile_for_reference",
    "ideogram46_selected",
    "is_ideogram46_model_name",
    "is_ideogram46_selection",
    "resolve_ideogram46_plan",
    "validate_ideogram46_config",
    "validate_ideogram46_njr",
]


def ideogram46_policy_note(profile: Ideogram46Profile, sizes: str) -> str:
    """The words the model policy shows for this profile."""
    if profile.edits:
        from src.image_backends.comfy_ideogram46_edit import EDIT_LIMITS_TEXT

        return (
            "Ideogram 4.6 dev int8 edits one existing picture on StableNew's managed ComfyUI from an instruction in "
            f"plain words ({profile.steps} steps); the picture has {EDIT_LIMITS_TEXT}. No LoRA, negative prompt, mask "
            f"or second picture. {profile.licence}. Not yet qualified through StableNew on the GPU."
        )
    loras = (
        f"Up to {profile.max_loras} LoRAs made for Ideogram 4 or 4.6. No negative prompt, embeddings or "
        if profile.max_loras
        else "No negative prompt, LoRA, embeddings or "
    )
    return (
        "Ideogram 4.6 dev int8 runs on StableNew's managed ComfyUI: about 7-20 s a picture once loaded, "
        f"{profile.steps} steps, tested sizes {sizes}{other_sizes_text(profile.size_range)}, one image per job. "
        "Plain text is first rewritten into an Ideogram caption by the model's own prompt writer (a separate "
        "ComfyUI request); a JSON caption you write yourself skips it. "
        f"{loras}extra stages. {profile.licence}. Not yet qualified through StableNew on the GPU."
    )
