"""COMFY-ZIMAGE-LEG: the immutable Z-Image Turbo profiles on the managed ComfyUI; pure intent contracts.

The same files and locked recipe as the Forge profiles (``forge_zimage_profile``: Euler, Beta, 9 steps, CFG 1, shift 9, no
negative prompt), run through StableNew's managed ComfyUI. Automatic picks it for plain text to image; the rest is opt-in, through
its own model identity or by fixing the picture engine to ComfyUI. The identity is not a file; the loader reads the Forge
profile's real file from the Comfy model folders.

Version 1 is text to image with the two pinned LoRAs. Version 2 adds the face pass and image to image on one existing
picture; its text-to-image graph is version 1's. No masked edit, upscale or other LoRA. The prompt, LoRA and stage rules
are the Forge profile's own checks, so both engines take and refuse the same work.

Same meaning on both engines: noise is drawn on the CPU from the job's seed, the schedule is Beta (0.6, 0.6) over 1000
shifted timesteps, the text goes through the same chat template and text layer. Known differences: the sampler loops,
attention code and number formats are each engine's own, and ComfyUI applies a LoRA to the transformer only (the two
pinned files hold no text encoder layers). Pictures are therefore close, not equal to the bit.

This module does no I/O, GPU, model or runtime work; the frozen graph lives in ``comfy_zimage_graphs``.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Collection, Iterable, Mapping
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
from src.image_backends.forge_klein_lora import LoraTag
from src.image_backends.forge_klein_profile import _model_key
from src.image_backends.forge_zimage_lora import split_zimage_loras
from src.image_backends.forge_zimage_profile import (
    ZIMAGE_BF16_PROFILE_V6,
    ZIMAGE_PROFILE_V7,
    ZImageProfile,
    ZImageProfileError,
    ZImageSizeRange,
    validate_zimage_config,
    zimage_modes_admit_chain,
    zimage_needs_source_picture,
    zimage_profile_for_model,
    zimage_size_allowed,
)
from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID
from src.image_backends.seed_variation_settings import variation_problems

ZIMAGE_COMFY_FAMILY = "z_image_comfy"
QUALIFICATION_STATUS = "comfy_parity_not_yet_run"


class ZImageComfyProfileError(ZImageProfileError):
    """Z-Image Turbo on Comfy: the intent is outside the profile's envelope."""


def _asset(role: str, folder: str, source: Any) -> ComfyModelAsset:
    return ComfyModelAsset(role, folder, source.filename, source.size, source.sha256)


@dataclass(frozen=True, slots=True)
class ZImageComfyProfile:
    profile_id: str
    display_name: str
    #: The selectable identity (what the model list stores), never a file on disk.
    model_name: str
    #: The Forge version whose files, recipe, sizes, LoRA pins and prompt rules this profile takes over.
    forge: ZImageProfile
    diffusion_model: ComfyModelAsset
    text_encoder: ComfyModelAsset
    vae: ComfyModelAsset
    resources: QwenImageResources
    version: int = 1
    graph_id: str = "z_image_turbo_t2i"
    graph_version: str = "1.0.0"
    family: str = ZIMAGE_COMFY_FAMILY
    backend_id: str = COMFY_IMAGE_BACKEND_ID
    modes: tuple[str, ...] = ("txt2img",)
    max_images: int = 1
    qualification_status: str = QUALIFICATION_STATUS
    structural_transformer: bool = False

    @property
    def steps(self) -> int:
        return self.forge.steps

    @property
    def cfg_scale(self) -> float:
        return self.forge.cfg_scale

    @property
    def shift(self) -> float:
        return self.forge.distilled_cfg_scale

    @property
    def sampler(self) -> str:
        return self.forge.sampler.lower()

    @property
    def scheduler(self) -> str:
        return self.forge.scheduler.lower()

    @property
    def geometries(self) -> tuple[tuple[int, int], ...]:
        return self.forge.geometries

    @property
    def size_range(self) -> ZImageSizeRange | None:
        return self.forge.size_range

    @property
    def max_loras(self) -> int:
        return self.forge.max_loras

    @property
    def loras(self) -> tuple[Any, ...]:
        """The pinned LoRA files (name, size, SHA-256)."""

        return self.forge.loras

    @property
    def supports_negative_prompt(self) -> bool:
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


def _profile(
    forge: ZImageProfile, profile_id: str, name: str, *, vram_gib: int
) -> ZImageComfyProfile:
    stem, dot, extension = forge.transformer.filename.rpartition(".")
    return ZImageComfyProfile(
        profile_id=profile_id,
        display_name=name,
        model_name=f"{stem}-comfy{dot}{extension}",
        forge=forge,
        diffusion_model=_asset("diffusion_model", "diffusion_models", forge.transformer),
        text_encoder=_asset("text_encoder", "text_encoders", forge.text_encoder),
        vae=_asset("vae", "vae", forge.vae),
        # Warnings only (see ``evaluate_floors``), from the file sizes; not measured yet.
        resources=QwenImageResources(
            min_free_vram_bytes=vram_gib * 1024**3,
            min_free_ram_bytes=16 * 1024**3,
            history_timeout_seconds=600.0,
        ),
    )


ZIMAGE_COMFY_FP8_V1 = _profile(
    ZIMAGE_PROFILE_V7, "z_image_turbo_fp8_comfy", "Z-Image-Turbo FP8 (Comfy)", vram_gib=9
)
ZIMAGE_COMFY_BF16_V1 = _profile(
    ZIMAGE_BF16_PROFILE_V6,
    "z_image_turbo_bf16_comfy",
    "Z-Image-Turbo full precision (Comfy)",
    vram_gib=14,
)
_REWORK_MODES = ("txt2img", "adetailer", "img2img")
ZIMAGE_COMFY_FP8_V2 = replace(ZIMAGE_COMFY_FP8_V1, version=2, modes=_REWORK_MODES)
ZIMAGE_COMFY_BF16_V2 = replace(ZIMAGE_COMFY_BF16_V1, version=2, modes=_REWORK_MODES)
#: Every published version. The last one listed for a model identity is what fresh work freezes.
ZIMAGE_COMFY_PROFILES: tuple[ZImageComfyProfile, ...] = (
    ZIMAGE_COMFY_FP8_V1,
    ZIMAGE_COMFY_BF16_V1,
    ZIMAGE_COMFY_FP8_V2,
    ZIMAGE_COMFY_BF16_V2,
)
ZIMAGE_COMFY_PROFILE_IDS = frozenset(p.profile_id for p in ZIMAGE_COMFY_PROFILES)


def zimage_comfy_profile_for_model(name: str | None) -> ZImageComfyProfile | None:
    """Exact identity match (never a substring): the Forge file names are *not* these profiles."""

    if not name:
        return None
    key = _model_key(str(name))
    return next(
        (p for p in reversed(ZIMAGE_COMFY_PROFILES) if _model_key(p.model_name) == key), None
    )


def zimage_comfy_twin(model_name: str | None, reference: Any) -> ZImageComfyProfile | None:
    """The Comfy profile that runs the same files as this Forge Z-Image selection, or ``None``: the one mapping.

    Both the exact Forge file name and a frozen Forge profile of that file are needed. A picture engine fixed to
    ComfyUI uses it, and "Automatic" for what is proven there.
    """

    forge = zimage_profile_for_model(model_name)
    if (
        forge is None
        or not isinstance(reference, Mapping)
        or reference.get("id") != forge.profile_id
    ):
        return None
    return next(
        (p for p in reversed(ZIMAGE_COMFY_PROFILES) if p.forge.profile_id == forge.profile_id), None
    )


def zimage_comfy_profile_for_reference(reference: Any) -> ZImageComfyProfile | None:
    """Resolve a persisted ``{"id", "version"}``; ``None`` if it is not one of these ids. An unknown version raises."""

    if not isinstance(reference, Mapping) or reference.get("id") not in ZIMAGE_COMFY_PROFILE_IDS:
        return None
    if type(reference.get("version")) is int:
        for profile in ZIMAGE_COMFY_PROFILES:
            if dict(reference) == profile.reference():
                return profile
    raise ZImageComfyProfileError(
        "Unsupported Z-Image (Comfy) profile reference; only published immutable versions are supported"
    )


def frozen_zimage_comfy_profile(backend_options: Any) -> ZImageComfyProfile | None:
    image = backend_options.get("image") if isinstance(backend_options, Mapping) else None
    return zimage_comfy_profile_for_reference(
        image.get("model_profile") if isinstance(image, Mapping) else None
    )


def is_zimage_comfy_selection(backend_options: Any, model_name: Any) -> bool:
    """Whether work runs the Z-Image leg of the Comfy image backend (its frozen profile, or its model identity)."""

    return (
        frozen_zimage_comfy_profile(backend_options) is not None
        or zimage_comfy_profile_for_model(str(model_name or "")) is not None
    )


def runs_zimage_comfy_rework(backend_options: Any, stages: Iterable[str]) -> bool:
    """A chain with the face pass or image to image that the job's frozen profile runs on ComfyUI."""

    chain = tuple(stages)
    profile = frozen_zimage_comfy_profile(backend_options)
    return (
        profile is not None
        and chain != ("txt2img",)
        and zimage_modes_admit_chain(profile.modes, chain)
    )


def zimage_comfy_selected(config: Mapping[str, Any]) -> bool:
    """Whether a configuration names one of these model identities."""

    stage = config.get("txt2img")
    return any(
        zimage_comfy_profile_for_model(str(section.get(key) or "")) is not None
        for section in ((config, stage) if isinstance(stage, Mapping) else (config,))
        for key in _MODEL_KEYS
    )


def zimage_comfy_global_positive(
    config: Mapping[str, Any], read: Callable[[Any], tuple[str, bool]]
) -> tuple[str, bool]:
    """The global positive words of a PromptPack job on this model, composed at compile as for Z-Image on Forge."""

    return read(config) if zimage_comfy_selected(config) else ("", False)


def zimage_comfy_prompt_problem(profile: ZImageComfyProfile, prompt: str) -> str | None:
    """Why this prompt or its LoRA tags cannot run: the Forge profile's own rule, under this profile's name."""

    if not prompt.strip():
        return f"{profile.display_name} needs a prompt"
    try:
        validate_zimage_config({}, prompt=prompt, profile=profile.forge)
    except ZImageProfileError as exc:
        return str(exc).replace(profile.forge.display_name, profile.display_name, 1)
    return None


def zimage_comfy_loras(profile: ZImageComfyProfile, prompt: str) -> tuple[LoraTag, ...]:
    """The LoRA tags of a prompt, in order; refuses what the profile does not take."""

    problem = zimage_comfy_prompt_problem(profile, prompt)
    if problem is not None:
        raise ZImageComfyProfileError(problem)
    return split_zimage_loras(prompt)[0]


def _same(value: Any, expected: str) -> bool:
    return str(value).strip().lower() == expected.lower()


def _check_size(profile: ZImageComfyProfile, width: Any, height: Any) -> None:
    if not zimage_size_allowed(profile.forge, width, height):
        rule = profile.size_range
        assert rule is not None  # both published profiles have a range
        raise ZImageComfyProfileError(
            f"{profile.display_name} cannot make {width}x{height}; it takes {rule.describe()}"
        )


def validate_zimage_comfy_config(
    profile: ZImageComfyProfile,
    config: Mapping[str, Any],
    *,
    negative: Any = "",
    model_name: Any = None,
    stages: Collection[str] = (),
) -> None:
    """Reject every represented conflict; missing or zero sampling values get the profile's own.

    ``stages`` is the job's chain: the switch of a stage that is in it is no conflict (the stage has its own check).
    """

    name = profile.display_name
    own = {stage for stage in stages if stage in profile.modes}
    stated = {*own, *(f"{stage}_enabled" for stage in own)}
    if str(negative or "").strip():
        raise ZImageComfyProfileError(f"{name} takes no negative prompt")
    for value in (model_name, *(config.get(key) for key in _MODEL_KEYS)):
        if str(value or "").strip() and _model_key(str(value)) != _model_key(profile.model_name):
            raise ZImageComfyProfileError(f"{name} cannot run the checkpoint {value}")
    stage = config.get("txt2img")
    for section in (config, stage) if isinstance(stage, Mapping) else (config,):
        for key in _FIXED_EMPTY:
            if str(section.get(key) or "").strip():
                raise ZImageComfyProfileError(f"{name} takes no {key.replace('_', ' ')}")
        for key in _UNSUPPORTED_FLAGS:
            if key not in stated and section.get(key) not in (None, False, "", 0, [], {}):
                raise ZImageComfyProfileError(f"{name} does not support '{key}'")
        for key in _UNSUPPORTED_SECTIONS:
            value = section.get(key)
            if key in stated or (isinstance(value, Mapping) and value.get("enabled") is False):
                continue
            if value not in (None, False, "", {}):
                raise ZImageComfyProfileError(f"{name} does not support '{key}'")
        if section.get("steps") not in (None, 0) and not profile.steps_allowed(section["steps"]):
            raise ZImageComfyProfileError(f"{name} runs exactly {profile.steps} steps")
        for key, expected, words in (
            ("cfg_scale", profile.cfg_scale, "CFG"),
            ("shift", profile.shift, "shift"),
            ("distilled_cfg_scale", profile.shift, "shift"),
        ):
            if section.get(key) not in (None, 0) and float(section[key]) != expected:
                raise ZImageComfyProfileError(f"{name} runs exactly {words} {expected:g}")
        for key, expected_name in (
            ("sampler_name", profile.sampler),
            ("sampler", profile.sampler),
            ("scheduler", profile.scheduler),
        ):
            if section.get(key) not in (None, "") and not _same(section[key], expected_name):
                raise ZImageComfyProfileError(
                    f"{name} runs exactly the {expected_name} {key.removesuffix('_name')}"
                )
        if variation := variation_problems(section):
            raise ZImageComfyProfileError(f"{name}: {'; '.join(variation)}")
        if str(section.get("vae") or "").strip().lower() not in _NO_VAE:
            raise ZImageComfyProfileError(f"{name} takes no VAE choice (it loads its own)")
    width, height = config.get("width"), config.get("height")
    if width is not None and height is not None:
        _check_size(profile, width, height)


def zimage_comfy_stage_words(profile: ZImageComfyProfile) -> str:
    """What this version runs on ComfyUI, for a refusal."""

    if profile.modes == ("txt2img",):
        return "supports only txt2img"
    return (
        "supports only txt2img, img2img on one existing picture, and the face pass, on ComfyUI; "
        "an upscale or any other stage needs Forge"
    )


def validate_zimage_comfy_njr(njr: Any, stage_names: list[str] | None = None) -> None:
    """Pure admission check of a persisted or replayed NJR (a no-op for every other model)."""

    from src.image_backends.image_backend_types import resolve_image_backend_id

    options = getattr(njr, "backend_options", None) or {}
    frozen = frozen_zimage_comfy_profile(options)
    selected = zimage_comfy_profile_for_model(getattr(njr, "base_model", None))
    profile = frozen or selected
    if profile is None:
        return
    name = profile.display_name
    if (
        selected is None
        or frozen is None
        or selected.profile_id != frozen.profile_id
        or resolve_image_backend_id(options) != profile.backend_id
    ):
        raise ZImageComfyProfileError(
            f"{name} requires its frozen profile on the '{profile.backend_id}' backend"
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
    if not zimage_modes_admit_chain(profile.modes, stages):
        raise ZImageComfyProfileError(f"{name} {zimage_comfy_stage_words(profile)}")
    pictures = len(getattr(njr, "input_image_paths", None) or ())
    if zimage_needs_source_picture(stages):
        if pictures != 1:
            raise ZImageComfyProfileError(f"{name} works on exactly one existing picture per job")
    elif pictures:
        raise ZImageComfyProfileError(f"{name} takes no input images for text to image")
    if getattr(njr, "positive_embeddings", None) or getattr(njr, "negative_embeddings", None):
        raise ZImageComfyProfileError(f"{name} takes no embeddings")
    if str(getattr(njr, "negative_prompt", "") or "").strip():
        raise ZImageComfyProfileError(f"{name} takes no negative prompt")
    from src.image_backends.comfy_zimage_pose import frozen_pose_unit  # imports this module

    if frozen_pose_unit(getattr(njr, "config", None)) is not None and "txt2img" not in stages:
        raise ZImageComfyProfileError(f"{name} uses a pose guide only when it makes a new picture")
    tags = zimage_comfy_loras(profile, str(getattr(njr, "positive_prompt", "") or ""))
    written = {(tag.name, tag.weight) for tag in tags}
    for tag in getattr(njr, "lora_tags", None) or ():
        if (str(tag.name), float(tag.weight)) not in written:
            raise ZImageComfyProfileError(
                f"{name}: the job lists the LoRA '{tag.name}', but its prompt does not load it"
            )


@dataclass(frozen=True, slots=True)
class ZImageComfyPlan:
    width: int
    height: int
    seed: int
    requested_seed: int | None


def resolve_zimage_comfy_plan(
    profile: ZImageComfyProfile,
    *,
    width: Any,
    height: Any,
    seed: Any,
    images: Any = 1,
    rng: random.Random | None = None,
) -> ZImageComfyPlan:
    if images not in (None, 1):
        raise ZImageComfyProfileError(f"{profile.display_name} makes one image per job")
    default_width, default_height = profile.geometries[0]
    width = default_width if width is None else width
    height = default_height if height is None else height
    _check_size(profile, width, height)
    requested = seed if type(seed) is int else None
    if requested is not None and not 0 <= requested <= _MAX_SEED:
        if requested != -1:
            raise ZImageComfyProfileError(f"{profile.display_name} seeds run from 0 to {_MAX_SEED}")
        requested = None
    actual = (
        requested if requested is not None else (rng or random.SystemRandom()).randint(0, _MAX_SEED)
    )
    return ZImageComfyPlan(int(width), int(height), actual, requested)


__all__ = [
    "ZIMAGE_COMFY_BF16_V1",
    "ZIMAGE_COMFY_BF16_V2",
    "ZIMAGE_COMFY_FAMILY",
    "ZIMAGE_COMFY_FP8_V1",
    "ZIMAGE_COMFY_FP8_V2",
    "ZIMAGE_COMFY_PROFILES",
    "ZIMAGE_COMFY_PROFILE_IDS",
    "ZImageComfyPlan",
    "ZImageComfyProfile",
    "ZImageComfyProfileError",
    "frozen_zimage_comfy_profile",
    "is_zimage_comfy_selection",
    "resolve_zimage_comfy_plan",
    "runs_zimage_comfy_rework",
    "validate_zimage_comfy_config",
    "validate_zimage_comfy_njr",
    "zimage_comfy_global_positive",
    "zimage_comfy_loras",
    "zimage_comfy_profile_for_model",
    "zimage_comfy_profile_for_reference",
    "zimage_comfy_prompt_problem",
    "zimage_comfy_selected",
    "zimage_comfy_stage_words",
    "zimage_comfy_twin",
]
