"""PR-IMG-COMFY-100: the immutable Qwen-Image 2.1 (Comfy) profiles; pure intent contracts.

Two exact variants ship side by side so the owner can compare them (decision 1, 2026-11-19): the base int8 model with
the official 25-step template and the Turbo int8 model with the official 8-step template. Both share the same encoder
and VAE, run ``txt2img`` only, make one image per job and run on the ``comfyui`` image backend. Every value here comes
from public model facts and the official templates; none was measured. This module does no I/O, GPU, model or runtime
work. Not a qualification: no physical run of this product code has been made.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from src.image_backends.comfy_qwen_image_assets import (
    QWEN_IMAGE_FAMILY,
    ComfyModelAsset,
    QwenImageProfileError,
    QwenImageResources,
)
from src.image_backends.comfy_qwen_image_catalog import (
    LATEST_QWEN_IMAGE_20B_FP8_PROFILE,
    QWEN_IMAGE_20B_FP8_PROFILE_V1,
    QWEN_IMAGE_20B_FP8_PROFILE_V2,
    QWEN_IMAGE_20B_FP8_PROFILE_V3,
    QWEN_IMAGE_20B_FP8_PROFILE_V4,
    QWEN_IMAGE_20B_FP8_PROFILE_V5,
    QWEN_IMAGE_20B_FP8_PROFILE_V6,
    QWEN_IMAGE_20B_FP8_PROFILES,
    QWEN_IMAGE_21_PROFILE_V1,
    QWEN_IMAGE_21_PROFILE_V2,
    QWEN_IMAGE_21_PROFILE_V3,
    QWEN_IMAGE_21_TURBO_PROFILE_V1,
    QWEN_IMAGE_21_TURBO_PROFILE_V2,
    QWEN_IMAGE_21_TURBO_PROFILE_V3,
    QWEN_IMAGE_LIGHTNING_8_STEP,
    QWEN_IMAGE_PROFILES,
    QWEN_IMAGE_PUBLISHED,
    QWEN_IMAGE_SIZE_RANGE,
    QwenImageProfile,
)
from src.image_backends.forge_klein_profile import _model_key
from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID
from src.image_backends.size_range import size_allowed, size_refusal

_BY_ID: dict[str, tuple[QwenImageProfile, ...]] = {}
for _published in QWEN_IMAGE_PUBLISHED:
    _BY_ID[_published.profile_id] = (*_BY_ID.get(_published.profile_id, ()), _published)

_structural_lookup: Callable[[str], bool] | None = None


def install_qwen_structure_lookup(
    lookup: Callable[[str], bool] | None,
) -> Callable[[str], bool] | None:
    global _structural_lookup
    previous, _structural_lookup = _structural_lookup, lookup
    return previous


_MODEL_KEYS = ("model", "model_name", "base_model", "sd_model_checkpoint")
_FIXED_EMPTY = ("negative_prompt", "global_positive_prompt", "global_negative_prompt")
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
    "lora_strengths",
    "positive_embeddings",
    "negative_embeddings",
    "adaptive_refinement",
    "hypernetworks",
    "override_settings",
    "aesthetic_enabled",
    "apply_global_positive_txt2img",
    "apply_global_negative_txt2img",
)
_UNSUPPORTED_SECTIONS = (
    "prompt_optimizer",
    "hires_fix",
    "refiner",
    "adetailer",
    "upscale",
    "img2img",
    "aesthetic",
    "style_lora",
    "animatediff",
    "video_workflow",
)
_NO_VAE = {"", "none", "automatic", "no vae (model default)"}
#: Values whose txt2img-stage setting overrides a differing flat mirror when the profile is frozen.
_STAGE_AUTHORITATIVE = frozenset({"width", "height"})
_MAX_SEED = 2**32 - 1


def qwen_image_profile_for_model(
    name: str | None, *, structural: bool = True
) -> QwenImageProfile | None:
    """Resolve a pinned name first, then the installed application's structural evidence."""

    if not name:
        return None
    key = _model_key(str(name))
    exact = next((p for p in QWEN_IMAGE_PROFILES if _model_key(p.model_name) == key), None)
    if exact is not None:
        return exact
    if structural and _structural_lookup is not None and _structural_lookup(name):
        return LATEST_QWEN_IMAGE_20B_FP8_PROFILE
    return None


def qwen_transformer_loader_name(model_name: str) -> str:
    """Normalize a catalog selection while preserving its path relative to a loader root."""

    selection = model_name.rsplit(" [", 1)[0] if model_name.endswith("]") else model_name
    relative = PurePosixPath(selection.replace("\\", "/"))
    if not relative.name or relative.is_absolute() or ".." in relative.parts or ":" in selection:
        return ""
    return str(relative) if relative.suffix.lower() == ".safetensors" else f"{relative}.safetensors"


def qwen_model_matches(profile: QwenImageProfile, name: Any) -> bool:
    """Persisted structural work is checked against the actual loader file at dispatch."""

    if profile.structural_transformer:
        return bool(qwen_transformer_loader_name(str(name or "").strip()))
    return bool(name and _model_key(str(name)) == _model_key(profile.model_name))


def is_qwen_image_model_name(name: str | None) -> bool:
    return qwen_image_profile_for_model(name) is not None


def qwen_image_profile_for_reference(reference: Any) -> QwenImageProfile | None:
    """Resolve a persisted ``{"id", "version"}``; ``None`` if it is not a Qwen-Image id. An unknown version raises."""

    if not isinstance(reference, Mapping):
        return None
    published = _BY_ID.get(str(reference.get("id") or ""))
    if published is None:
        return None
    if type(reference.get("version")) is int:
        for profile in published:
            if dict(reference) == profile.reference():
                return profile
    versions = ", ".join(f"v{p.version}" for p in published)
    raise QwenImageProfileError(
        f"Unsupported {published[-1].display_name} profile reference; only immutable "
        + (f"{versions} are" if len(published) > 1 else f"{versions} is")
        + " supported"
    )


def frozen_qwen_image_profile(backend_options: Any) -> QwenImageProfile | None:
    image = backend_options.get("image") if isinstance(backend_options, Mapping) else None
    reference = image.get("model_profile") if isinstance(image, Mapping) else None
    return qwen_image_profile_for_reference(reference)


def _sections(config: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
    stage = config.get("txt2img")
    return (config, stage) if isinstance(stage, Mapping) else (config,)


def qwen_image_selected(config: Mapping[str, Any]) -> QwenImageProfile | None:
    for section in _sections(config):
        for key in _MODEL_KEYS:
            profile = qwen_image_profile_for_model(str(section.get(key) or ""))
            if profile is not None:
                return profile
    return None


def validate_qwen_image_config(
    profile: QwenImageProfile,
    config: Mapping[str, Any],
    *,
    negative: str = "",
    model_name: str | None = None,
) -> None:
    """Reject every represented conflict with the profile's v1 envelope; missing values take v1 defaults."""

    p = profile
    problems: list[str] = []
    pipeline = config.get("pipeline")
    sizes = {side for geometry in p.geometries for side in geometry}
    selection_key = qwen_transformer_loader_name if p.structural_transformer else _model_key
    selected_key = selection_key(model_name) if model_name else None
    run_steps = p.resolved_steps(config)
    cfg = p.cfg_for(run_steps)
    for section in (*_sections(config), pipeline if isinstance(pipeline, Mapping) else {}):
        for key in _MODEL_KEYS:
            requested = section.get(key)
            if requested and (
                not qwen_model_matches(p, requested)
                or (
                    selected_key is not None
                    and selection_key(str(requested)).casefold() != selected_key.casefold()
                )
            ):
                problems.append(f"conflicting model {requested}")
        for key in ("sampler", "sampler_name"):
            if section.get(key) not in (None, "", p.sampler):
                problems.append(f"{key} {section[key]!r} conflicts with the fixed {p.sampler!r}")
        if section.get("scheduler") not in (None, "", p.scheduler):
            problems.append(
                f"scheduler {section['scheduler']!r} conflicts with the fixed {p.scheduler!r}"
            )
        if section.get("cfg_scale") is not None and section["cfg_scale"] != cfg:
            problems.append(
                f"cfg_scale {section['cfg_scale']!r} conflicts with the fixed {cfg:g}"
                + (f" at {run_steps} steps" if p.fast else "")
            )
        steps = section.get("steps")
        if steps is not None and not p.steps_allowed(steps):
            if p.steps_range is None:
                problems.append(f"steps {steps!r} conflicts with the fixed {p.steps}")
            else:
                problems.append(
                    f"steps {steps!r} is not an integer from {p.steps_range[0]} through {p.steps_range[1]}"
                    + (f" (or {p.fast.steps})" if p.fast else "")
                )
        width, height = section.get("width"), section.get("height")
        if (
            width is not None
            and height is not None
            and not size_allowed(p.geometries, p.size_range, width, height)
        ):
            problems.append(
                f"size {width}x{height} is not one of the supported sizes"
                if p.size_range is None
                else size_refusal(p.geometries, p.size_range, width, height)
            )
        for key in ("width", "height"):
            value = section.get(key)
            if value is not None and not (
                type(value) is int
                and (value in sizes or (p.size_range and p.size_range.allows(value, value)))
            ):
                problems.append(f"{key} {value!r} is not one of the supported sizes")
        for key in ("images_per_prompt", "batch_size", "n_iter"):
            value = section.get(key)
            if value is not None and value != 1:
                problems.append(f"{key} must be 1 (one image per job)")
        if section.get("subseed_strength") not in (None, 0, 0.0):
            problems.append("variation seeds are unsupported")
        seed = section.get("seed")
        if seed is not None and (type(seed) is not int or not -1 <= seed <= _MAX_SEED):
            problems.append(f"seed must be an integer from -1 through {_MAX_SEED}")
        for key in ("vae", "sd_vae", "vae_name"):
            if str(section.get(key) or "").strip().lower() not in _NO_VAE:
                problems.append(f"{key} is unsupported (the profile pins its own VAE)")
        for key in _fixed_empty(p, run_steps):
            if str(section.get(key) or "").strip():
                problems.append(f"{key} is unsupported")
        for key in _UNSUPPORTED_FLAGS:
            if section.get(key):
                problems.append(f"{key} is unsupported")
        for key in _UNSUPPORTED_SECTIONS:
            value = section.get(key)
            if isinstance(value, Mapping) and value.get("enabled"):
                problems.append(f"{key} is unsupported")
        for key, value in section.items():
            if "controlnet" in str(key).lower() and value:
                problems.append("ControlNet is unsupported")
        if str(section.get("hypernetwork") or "none").strip().lower() not in {"", "none"}:
            problems.append("hypernetwork is unsupported")
        stages = section.get("stages")
        if stages and tuple(stages) != ("txt2img",):
            problems.append("only the txt2img stage is supported")
    if str(negative or "").strip() and not p.takes_negative(run_steps):
        problems.append(
            "a negative prompt is unsupported (at cfg 1 the negative branch is not sampled)"
            + (
                f"; {p.fast.steps} steps run at cfg 1, choose {p.fast.steps_without} steps to use it"
                if p.fast
                else ""
            )
        )
    if problems:
        raise QwenImageProfileError(
            f"{p.display_name} cannot run this work: " + "; ".join(dict.fromkeys(problems))
        )


def _fixed_empty(profile: QwenImageProfile, steps: int) -> tuple[str, ...]:
    """The prompt channels this profile cannot take at ``steps``; its own negative prompt is one only at cfg 1."""

    return tuple(
        k for k in _FIXED_EMPTY if k != "negative_prompt" or not profile.takes_negative(steps)
    )


def _clear_unsupported(profile: QwenImageProfile, config: dict[str, Any]) -> None:
    """Clear values a generic/PromptPack baseline merely carries for another model (the Ideogram 4 precedent).

    Negative text, global prompt terms, the prompt optimizer, sampling labels, steps and VAE are owned by the profile.
    Geometry, counts, seeds, stages and optional features are never touched, so ``validate_qwen_image_config`` still
    refuses a genuine conflict.
    """

    sections = [config, *(s for s in (config.get("txt2img"),) if isinstance(s, dict))]
    steps = profile.resolved_steps(config)
    for section in sections:
        for key in (*_fixed_empty(profile, steps), "vae", "sd_vae", "vae_name"):
            if key in section:
                section[key] = ""
        for key, value in (
            ("sampler", profile.sampler),
            ("sampler_name", profile.sampler),
            ("scheduler", profile.scheduler),
            ("cfg_scale", profile.cfg_for(steps)),
            ("steps", profile.steps),
        ):
            # A version with selectable steps keeps a step count it admits; any other value is the default.
            if key in section and not (key == "steps" and profile.steps_allowed(section[key])):
                section[key] = value
        for key in ("apply_global_positive_txt2img", "apply_global_negative_txt2img"):
            if key in section:
                section[key] = False
        optimizer = section.get("prompt_optimizer")
        if isinstance(optimizer, dict):
            section["prompt_optimizer"] = {**optimizer, "enabled": False}
    pipeline = config.get("pipeline")
    if isinstance(pipeline, dict):
        for key in list(pipeline):
            if key.startswith(("apply_global_positive_", "apply_global_negative_")):
                pipeline[key] = False


def unused_negative_note(config: Mapping[str, Any]) -> str:
    """Why this configuration's step count leaves negative words out, or ``""`` (an unknown reference makes no claim)."""

    try:
        profile = frozen_qwen_image_profile(config.get("backend_options"))
    except QwenImageProfileError:
        return ""
    profile = profile or qwen_image_selected(config)
    fast = None if profile is None else profile.fast_for(profile.resolved_steps(config))
    return "" if fast is None else fast.negative_note


def apply_qwen_image_compile_policy(config: dict[str, Any]) -> dict[str, Any]:
    """Freeze the selected profile into a merged run configuration (in place); a no-op for every other model."""

    from src.image_backends.forge_flux1_profile import selected_model_name

    model_name = selected_model_name(config)
    frozen = frozen_qwen_image_profile(config.get("backend_options"))
    profile = qwen_image_selected(config)
    if profile is None and frozen is not None and frozen.structural_transformer and model_name:
        profile = frozen
    if profile is not None and frozen is not None and frozen is not profile:
        # A configuration that already names a published version of this profile is judged by that version.
        if frozen.profile_id == profile.profile_id:
            profile = frozen
    if profile is None:
        if frozen is not None:
            raise QwenImageProfileError(
                f"The frozen {frozen.display_name} profile requires its exact model selection"
            )
        return config
    if frozen is not None and frozen is not profile:
        raise QwenImageProfileError(
            f"{profile.display_name} conflicts with the frozen {frozen.display_name} profile of this work"
        )
    _clear_unsupported(profile, config)
    model_name = model_name if profile.structural_transformer else profile.model_name
    validate_qwen_image_config(profile, config, model_name=model_name)
    from src.image_backends.exact_model_profile import resolve_model_profile
    from src.image_backends.image_backend_types import (
        normalize_image_backend_options,
        resolve_image_backend_id,
    )

    options = normalize_image_backend_options(config.get("backend_options"), model_name=model_name)
    if (
        resolve_image_backend_id(options) != profile.backend_id
        or resolve_model_profile(options) is not profile
    ):
        raise QwenImageProfileError(
            f"{profile.display_name} runs only on the '{profile.backend_id}' image backend with its exact "
            "profile; StableNew never switches or falls back between backends"
        )
    if profile.structural_transformer:
        from src.image_backends.comfy_image_readiness import check_installation

        readiness = check_installation(
            profile, model_name=model_name, steps=profile.resolved_steps(config)
        )
        if not readiness.ready:
            raise QwenImageProfileError(readiness.summary)
    config["backend_options"] = options
    stage = config.setdefault("txt2img", {})
    width, height = profile.geometries[0]
    steps = profile.resolved_steps(config)
    defaults: dict[str, Any] = {
        "model": model_name,
        "sampler_name": profile.sampler,
        "scheduler": profile.scheduler,
        "steps": steps,
        "cfg_scale": profile.cfg_for(steps),
        "width": width,
        "height": height,
        "negative_prompt": "",
        "vae": "",
        "prompt_optimizer": {"enabled": False},
    }
    authoritative = _STAGE_AUTHORITATIVE | ({"steps"} if profile.selectable_steps else set())
    for key, default in defaults.items():
        # The txt2img stage value is the one the runner dispatches; the flat mirror follows it.
        value = next((t[key] for t in (stage, config) if t.get(key) is not None), default)
        for target in (stage, config):
            if target.get(key) is None or (target is config and key in authoritative):
                target[key] = dict(value) if isinstance(value, dict) else value
    config["global_prompt_policy_source"] = "frozen_njr"
    config["global_positive_prompt"] = ""
    config["global_negative_prompt"] = ""
    pipeline = dict(config.get("pipeline") or {})
    pipeline.update(apply_global_positive_txt2img=False, apply_global_negative_txt2img=False)
    config["pipeline"] = pipeline
    return config


def validate_qwen_image_njr(njr: Any, stage_names: list[str] | None = None) -> None:
    """Pure admission check of a persisted/replayed NJR (a no-op for every other model)."""

    from src.image_backends.image_backend_types import resolve_image_backend_id

    options = getattr(njr, "backend_options", None) or {}
    model_name = getattr(njr, "base_model", None)
    frozen = frozen_qwen_image_profile(options)
    selected = qwen_image_profile_for_model(model_name, structural=False)
    # A stored job is judged by the published version it froze, not by the latest one of that profile.
    if (
        frozen is not None
        and qwen_model_matches(frozen, model_name)
        and (
            frozen.structural_transformer
            or (selected is not None and selected.profile_id == frozen.profile_id)
        )
    ):
        selected = frozen
    profile = selected or frozen
    if profile is None:
        return
    if (
        selected is None
        or frozen is not selected
        or resolve_image_backend_id(options) != profile.backend_id
    ):
        raise QwenImageProfileError(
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
        raise QwenImageProfileError(f"{profile.display_name} supports only txt2img")
    if (
        getattr(njr, "input_image_paths", None)
        or (getattr(njr, "lora_tags", None) and not profile.max_loras)
        or getattr(njr, "positive_embeddings", None)
        or getattr(njr, "negative_embeddings", None)
    ):
        raise QwenImageProfileError(
            f"{profile.display_name} takes no input images, "
            + ("or embeddings" if profile.max_loras else "LoRAs or embeddings")
        )
    validate_qwen_image_config(
        profile,
        getattr(njr, "config", None) or {},
        negative=str(getattr(njr, "negative_prompt", "") or ""),
        model_name=model_name,
    )
    steps = getattr(njr, "steps", None)
    validate_qwen_image_config(
        profile,
        {
            "steps": steps,
            "width": getattr(njr, "width", None),
            "height": getattr(njr, "height", None),
            "seed": getattr(njr, "seed", None),
            "images_per_prompt": getattr(njr, "images_per_prompt", None),
        },
        negative=str(getattr(njr, "negative_prompt", "") or "") if steps else "",
    )


@dataclass(frozen=True, slots=True)
class QwenImagePlan:
    """The resolved, executable values of one job (what the frozen graph receives)."""

    width: int
    height: int
    seed: int
    requested_seed: int | None
    steps: int = 0


def resolve_qwen_image_plan(
    profile: QwenImageProfile,
    *,
    width: Any,
    height: Any,
    seed: Any,
    images: Any = 1,
    rng: random.Random | None = None,
    steps: Any = None,
) -> QwenImagePlan:
    """Resolve geometry, steps and the seed; a missing/-1 seed is drawn once by StableNew and recorded."""

    default_w, default_h = profile.geometries[0]
    size = (width or default_w, height or default_h)
    if not size_allowed(profile.geometries, profile.size_range, size[0], size[1]):
        raise QwenImageProfileError(
            f"{profile.display_name} size {size[0]}x{size[1]} is not one of the supported sizes"
        )
    if images not in (None, 0, 1):
        raise QwenImageProfileError(f"{profile.display_name} generates one image per job")
    resolved_steps = profile.steps if steps is None else steps
    if not profile.steps_allowed(resolved_steps):
        raise QwenImageProfileError(
            f"{profile.display_name} steps {resolved_steps!r} are not a step count this version runs"
        )
    requested = seed if type(seed) is int else None
    if requested is not None and not -1 <= requested <= _MAX_SEED:
        raise QwenImageProfileError(f"seed must be an integer from -1 through {_MAX_SEED}")
    resolved = (
        requested
        if requested is not None and requested >= 0
        else (rng or random.SystemRandom()).randrange(2**32)
    )
    return QwenImagePlan(int(size[0]), int(size[1]), resolved, requested, int(resolved_steps))


__all__ = [
    "COMFY_IMAGE_BACKEND_ID",
    "LATEST_QWEN_IMAGE_20B_FP8_PROFILE",
    "QWEN_IMAGE_20B_FP8_PROFILES",
    "QWEN_IMAGE_20B_FP8_PROFILE_V1",
    "QWEN_IMAGE_20B_FP8_PROFILE_V2",
    "QWEN_IMAGE_20B_FP8_PROFILE_V3",
    "QWEN_IMAGE_20B_FP8_PROFILE_V4",
    "QWEN_IMAGE_20B_FP8_PROFILE_V5",
    "QWEN_IMAGE_20B_FP8_PROFILE_V6",
    "QWEN_IMAGE_21_PROFILE_V1",
    "QWEN_IMAGE_21_PROFILE_V2",
    "QWEN_IMAGE_21_PROFILE_V3",
    "QWEN_IMAGE_21_TURBO_PROFILE_V1",
    "QWEN_IMAGE_21_TURBO_PROFILE_V2",
    "QWEN_IMAGE_21_TURBO_PROFILE_V3",
    "QWEN_IMAGE_FAMILY",
    "QWEN_IMAGE_LIGHTNING_8_STEP",
    "QWEN_IMAGE_PROFILES",
    "QWEN_IMAGE_SIZE_RANGE",
    "ComfyModelAsset",
    "QwenImagePlan",
    "QwenImageProfile",
    "QwenImageProfileError",
    "QwenImageResources",
    "apply_qwen_image_compile_policy",
    "frozen_qwen_image_profile",
    "is_qwen_image_model_name",
    "qwen_image_profile_for_model",
    "qwen_image_profile_for_reference",
    "qwen_image_selected",
    "resolve_qwen_image_plan",
    "unused_negative_note",
    "validate_qwen_image_config",
    "validate_qwen_image_njr",
]
