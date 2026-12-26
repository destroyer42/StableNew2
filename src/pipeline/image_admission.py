"""Deterministic image-plan checks shared by Queue admission and dispatch (N1, "warn, don't block").

These are real blocks (the chosen image backend cannot run a stage, or ADetailer cannot run with the selected
checkpoint), decided from the frozen NJR alone. Before N1 they ran only in ``PipelineRunner.run_njr``, so every
matching job in a batch failed one by one after the operator had walked away. ``AGENTS.md`` section 2 now reports a
block as early as it can be known: ``JobService.submit_njrs`` refuses such a job at Queue, and the runner keeps the same
check for work admitted before this rule existed.

No endpoint or GPU is touched, and the only files read are the selected Forge model's header and folder listing
(``forge_model_files``), and the names and sizes of Klein's files in ComfyUI's model folders. ``validate_njr_intent`` (which can need live backend evidence) stays at dispatch.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from functools import lru_cache
from typing import Any

from src.image_backends import (
    ImageBackendRegistry,
    build_default_image_backend_registry,
    model_policy,
    resolve_image_backend_id,
)
from src.image_backends.comfy_ideogram46_edit import (
    edit_source_from_njr,
    runs_comfy_edit,
    runs_ideogram46_edit,
    verify_edit_source,
)
from src.image_backends.comfy_klein_edit import runs_klein_edit
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_FACE_PASS_PROFILE,
    KLEIN_FACE_PASS_LABEL,
    runs_klein_face_pass,
)
from src.image_backends.comfy_qwen_edit import (
    QwenEditProfile,
    edit_setting_from_njr,
    require_qwen_edit_files,
    runs_qwen_edit,
    verify_edit_setting,
)
from src.image_backends.comfy_qwen_edit import edit_source_from_njr as qwen_source_from_njr
from src.image_backends.comfy_qwen_edit import verify_edit_source as verify_qwen_source
from src.image_backends.comfy_sdxl_img2img import (
    ADETAILER,
    IMG2IMG,
    inspect_input_picture,
    runs_sdxl_img2img,
    stage_settings,
)
from src.image_backends.comfy_zimage_profile import (
    ZImageComfyProfileError,
    frozen_zimage_comfy_profile,
    runs_zimage_comfy_rework,
    zimage_comfy_stage_words,
)
from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID
from src.image_backends.model_policy import FAMILY_FLUX2_KLEIN, resolve_model_policy
from src.image_backends.model_policy_types import FAMILY_SDXL, FAMILY_UNKNOWN
from src.pipeline.eye_repair import NOT_COMFY, NOT_SDXL, wants_eye_repair
from src.pipeline.njr_core_v26 import thaw_json

logger = logging.getLogger(__name__)

IMAGE_STAGE_NAMES = frozenset({"txt2img", "img2img", "adetailer", "upscale"})

StageModelSelector = Callable[..., "str | None"]


def eye_repair_refusal(record: Any) -> str:
    """EYE-REPAIR-PASS: why this job's eye repair cannot run with its model or engine ("" when it can, or is off).

    The model comes first: another engine would not help a picture of another family.
    """

    if not wants_eye_repair(record):
        return ""
    model = str(getattr(record, "base_model", "") or "")
    policy = resolve_model_policy(model, family_lookup=model_policy.RegistryFamilyLookup())
    if policy.family not in (
        FAMILY_SDXL,
        FAMILY_UNKNOWN,
    ):  # an unknown one: ComfyUI's own check says so
        return f"{NOT_SDXL}, and this picture's model is {policy.display_name}."
    engine = resolve_image_backend_id(thaw_json(getattr(record, "backend_options", None) or {}))
    return "" if engine == COMFY_IMAGE_BACKEND_ID else f"{NOT_COMFY}."


def require_image_plan(
    njr: Any,
    stage_names: Sequence[str],
    registry: ImageBackendRegistry,
    *,
    stage_config: Callable[[Any, str], Mapping[str, Any]],
    select_model: StageModelSelector,
) -> str:
    """Resolve the job's one image backend and refuse a stage chain or ADetailer use it cannot run.

    Returns the backend id ("" when the plan has no image stage).
    """

    image_stages = [stage_name for stage_name in stage_names if stage_name in IMAGE_STAGE_NAMES]
    if not image_stages:
        return ""
    options = thaw_json(getattr(njr, "backend_options", {}))
    backend_id = resolve_image_backend_id(options)
    if refusal := eye_repair_refusal(njr):
        raise ValueError(refusal)
    if not (
        runs_comfy_edit(options, image_stages)
        or runs_sdxl_img2img(options, getattr(njr, "base_model", None), image_stages)
        or runs_klein_face_pass(options, image_stages)
        or runs_zimage_comfy_rework(options, image_stages)
    ):
        zimage = frozen_zimage_comfy_profile(options)
        if zimage is not None and image_stages != ["txt2img"]:
            raise ZImageComfyProfileError(
                f"{zimage.display_name} {zimage_comfy_stage_words(zimage)}"
            )
        registry.validate_stage_chain(backend_id, image_stages)
    start_stage = getattr(njr, "start_stage", None)
    names = list(stage_names)
    dispatched = names[names.index(start_stage) :] if start_stage in names else names
    if "adetailer" in dispatched:
        model = select_model("adetailer", stage_config(njr, "adetailer"), njr=njr)
        # ComfyUI runs only a checkpoint the registry knows as SDXL; without a lookup every checkpoint is "unclassified".
        comfy = backend_id == COMFY_IMAGE_BACKEND_ID
        policy = resolve_model_policy(
            model, family_lookup=model_policy.RegistryFamilyLookup() if comfy else None
        )
        if runs_klein_face_pass(options, image_stages):
            if policy.policy_id != KLEIN_COMFY_FACE_PASS_PROFILE.profile_id:
                raise ValueError(
                    f"The face pass of a FLUX.2 Klein job redraws with Klein itself, not with {policy.display_name}. "
                    "Set the face pass to use the picture's own checkpoint."
                )
            policy = model_policy.policy_for_profile(KLEIN_COMFY_FACE_PASS_PROFILE)
        if "adetailer" not in policy.stages or backend_id not in policy.allowed_backends:
            raise ValueError(
                f"ADetailer cannot run with {policy.display_name} on {backend_id}. "
                + (
                    "FLUX.2 Klein has a face pass only on ComfyUI: choose the ComfyUI version of this model and switch "
                    f"on '{KLEIN_FACE_PASS_LABEL}', or switch the face pass off."
                    if policy.family == FAMILY_FLUX2_KLEIN
                    else "Create a fresh job with a supported checkpoint."
                )
            )
    return backend_id


@lru_cache(maxsize=1)
def _default_registry() -> ImageBackendRegistry:
    return build_default_image_backend_registry()


def require_image_admission(record: Any) -> None:
    """The Queue-time twin of the runner's image-plan check, for fresh image work."""

    if str(getattr(getattr(record, "workload_kind", None), "value", "")) != "image":
        return
    from src.pipeline.pipeline_runner import PipelineRunner
    from src.pipeline.run_plan import build_run_plan_from_njr

    plan = build_run_plan_from_njr(record)
    registry = _default_registry()
    backend_id = resolve_image_backend_id(thaw_json(getattr(record, "backend_options", {})))
    if backend_id not in registry.list_backend_ids():
        return  # an extension or test backend: the runner that registered it validates the plan at dispatch
    stage_names = [job.stage_name for job in plan.jobs]
    if not require_image_plan(
        record,
        stage_names,
        registry,
        stage_config=PipelineRunner._stage_config_for_njr,
        select_model=PipelineRunner._selected_stage_model,
    ):
        return
    _require_fixed_recipe(record, stage_names, PipelineRunner._stage_config_for_njr)
    _require_sdxl_img2img(record, stage_names, PipelineRunner._stage_config_for_njr)
    _require_klein_face_pass(record, stage_names, PipelineRunner._stage_config_for_njr)
    _require_zimage_comfy_rework(record, stage_names, PipelineRunner._stage_config_for_njr)
    _require_backend_intent(record, registry.get(backend_id), stage_names)


def _require_fixed_recipe(
    record: Any, stage_names: Sequence[str], stage_config: Callable[[Any, str], Mapping[str, Any]]
) -> None:
    """Queue twin of the ComfyUI legs' request check: a fixed model's settings, size and image count.

    It reads what the runner puts in the request (the txt2img stage's own configuration and the record's size, seed and
    count), so a job that passes here is not refused for its settings at run time.
    """

    from src.image_backends.comfy_ideogram46_profile import (
        Ideogram46Profile,
        resolve_ideogram46_plan,
        validate_ideogram46_config,
    )
    from src.image_backends.comfy_klein_graphs import require_klein_comfy_files
    from src.image_backends.comfy_klein_profile import (
        KleinComfyProfile,
        resolve_klein_comfy_plan,
        validate_klein_comfy_config,
        validate_klein_comfy_njr,
    )
    from src.image_backends.comfy_zimage_graphs import require_zimage_comfy_files
    from src.image_backends.comfy_zimage_profile import (
        ZImageComfyProfile,
        ZImageComfyProfileError,
        resolve_zimage_comfy_plan,
        validate_zimage_comfy_config,
        validate_zimage_comfy_njr,
    )
    from src.image_backends.exact_model_profile import resolve_model_profile
    from src.image_backends.forge_zimage_profile import ZImageProfile
    from src.image_backends.image_backend_types import (
        COMFY_IMAGE_BACKEND_ID,
        resolve_image_backend_id,
    )

    if runs_klein_edit(thaw_json(getattr(record, "backend_options", None) or {}), stage_names):
        validate_klein_comfy_njr(record, list(stage_names))
        klein = resolve_model_profile(thaw_json(getattr(record, "backend_options", None) or {}))
        assert isinstance(klein, KleinComfyProfile)
        require_klein_comfy_files(klein)
        return
    options = thaw_json(getattr(record, "backend_options", None) or {})
    if runs_qwen_edit(options, stage_names):
        qwen_profile = resolve_model_profile(options)
        assert isinstance(qwen_profile, QwenEditProfile)
        verify_qwen_source(qwen_source_from_njr(qwen_profile, record))
        verify_edit_setting(edit_setting_from_njr(record))
        require_qwen_edit_files(qwen_profile)
        return
    if runs_ideogram46_edit(options, stage_names):
        # A picture that is gone or changed is refused here, not after a wait in the queue.
        edit_profile = resolve_model_profile(options)
        assert isinstance(edit_profile, Ideogram46Profile)
        verify_edit_source(edit_source_from_njr(edit_profile, record))
        return
    profile = resolve_model_profile(options)
    if (
        isinstance(profile, ZImageProfile)
        and resolve_image_backend_id(options) == COMFY_IMAGE_BACKEND_ID
    ):
        raise ZImageComfyProfileError(
            f"{profile.display_name} is Forge's entry. For ComfyUI choose the Z-Image-Turbo model marked (Comfy)"
        )
    if isinstance(profile, ZImageComfyProfile):  # also names a stage it cannot run
        validate_zimage_comfy_njr(record, list(stage_names))
    if "txt2img" not in stage_names:
        return
    if not isinstance(profile, (Ideogram46Profile, KleinComfyProfile, ZImageComfyProfile)):
        return
    config = stage_config(record, "txt2img")
    negative = str(getattr(record, "negative_prompt", "") or "")
    request: dict[str, Any] = {
        "width": getattr(record, "width", None) or None,
        "height": getattr(record, "height", None) or None,
        "seed": getattr(record, "seed", None),
        "images": max(1, int(getattr(record, "images_per_prompt", 1) or 1)),
    }
    if isinstance(profile, KleinComfyProfile):
        validate_klein_comfy_config(profile, config, negative=negative)
        resolve_klein_comfy_plan(profile, **request)
        require_klein_comfy_files(profile)
    elif isinstance(profile, ZImageComfyProfile):
        validate_zimage_comfy_config(profile, config, negative=negative, stages=stage_names)
        resolve_zimage_comfy_plan(profile, **request)
        require_zimage_comfy_files(profile)
    else:
        validate_ideogram46_config(profile, config, negative=negative)
        resolve_ideogram46_plan(profile, **request)


def _require_sdxl_img2img(
    record: Any, stage_names: Sequence[str], stage_config: Callable[[Any, str], Mapping[str, Any]]
) -> None:
    """Queue twin of the ComfyUI SDXL img2img and face pass checks: settings, detector files, an existing input picture."""

    from src.image_backends.comfy_face_pass import require_detector_files
    from src.image_backends.comfy_sdxl_profile import validate_sdxl_comfy_njr

    options = thaw_json(getattr(record, "backend_options", None) or {})
    if not runs_sdxl_img2img(options, getattr(record, "base_model", None), stage_names):
        return
    validate_sdxl_comfy_njr(record, list(stage_names))
    if ADETAILER in stage_names:
        require_detector_files(stage_settings(stage_config(record, ADETAILER)))
    # The face pass works at the picture's own size, so only img2img asks for one.
    settings = stage_settings(stage_config(record, IMG2IMG)) if IMG2IMG in stage_names else None
    for path in getattr(record, "input_image_paths", None) or ():
        size = None
        if settings is not None:
            size = tuple(
                settings.get(key) or getattr(record, key, None) for key in ("width", "height")
            )
        inspect_input_picture(path, size)


def _require_klein_face_pass(
    record: Any, stage_names: Sequence[str], stage_config: Callable[[Any, str], Mapping[str, Any]]
) -> None:
    """Queue twin of the Klein face pass checks: settings, LoRA, detector and model files, an existing input picture."""

    from src.image_backends.comfy_face_pass import require_detector_files
    from src.image_backends.comfy_klein_face_pass import validate_klein_face_pass_njr
    from src.image_backends.comfy_klein_graphs import require_klein_comfy_files
    from src.image_backends.comfy_klein_profile import (
        frozen_klein_comfy_profile,
        validate_klein_comfy_njr,
    )

    options = thaw_json(getattr(record, "backend_options", None) or {})
    profile = frozen_klein_comfy_profile(options)
    if profile is None or not runs_klein_face_pass(options, stage_names):
        return
    validate_klein_comfy_njr(record, list(stage_names))
    validate_klein_face_pass_njr(profile, record)
    require_detector_files(stage_settings(stage_config(record, ADETAILER)))
    require_klein_comfy_files(profile)
    for path in getattr(record, "input_image_paths", None) or ():
        inspect_input_picture(path, None)


def _require_zimage_comfy_rework(
    record: Any, stage_names: Sequence[str], stage_config: Callable[[Any, str], Mapping[str, Any]]
) -> None:
    """Queue twin of the Z-Image face pass and image-to-image checks on ComfyUI (its record check has already run)."""

    from src.image_backends.comfy_face_pass import require_detector_files
    from src.image_backends.comfy_zimage_face_pass import validate_zimage_face_pass_njr
    from src.image_backends.comfy_zimage_graphs import require_zimage_comfy_files
    from src.image_backends.comfy_zimage_leg import zimage_comfy_picture, zimage_comfy_strength
    from src.image_backends.comfy_zimage_profile import (
        validate_zimage_comfy_config,
    )

    options = thaw_json(getattr(record, "backend_options", None) or {})
    profile = frozen_zimage_comfy_profile(options)
    if profile is None or not runs_zimage_comfy_rework(options, stage_names):
        return
    pictures = list(getattr(record, "input_image_paths", None) or ())
    if IMG2IMG in stage_names:
        settings = stage_settings(stage_config(record, IMG2IMG))
        validate_zimage_comfy_config(profile, settings, stages=stage_names)
        zimage_comfy_strength(profile, settings)
        size = (getattr(record, "width", None), getattr(record, "height", None))
        for path in pictures:
            zimage_comfy_picture(profile, path, settings, *size)
    else:
        for path in pictures:
            inspect_input_picture(path, None)
    if ADETAILER in stage_names:
        validate_zimage_face_pass_njr(profile, record)
        require_detector_files(stage_settings(stage_config(record, ADETAILER)))
    require_zimage_comfy_files(profile)


def _require_backend_intent(record: Any, backend: Any, stage_names: Sequence[str]) -> None:
    """Queue twins of the backend's static dispatch refusals (N1 follow-up; the backends keep theirs at dispatch).

    Each is decided from the frozen NJR, so no job that cannot run waits in the queue for them. Total host RAM below a
    profile's qualified class is only a warning here (owner decision 2026-11-28).
    """

    from src.image_backends import forge_webui_backend as forge
    from src.image_backends.exact_model_profile import resolve_model_profile
    from src.image_backends.forge_flux1_profile import Flux1Profile
    from src.image_backends.forge_klein_profile import KleinProfile
    from src.image_backends.forge_klein_readiness import check_klein_host_memory
    from src.image_backends.forge_model_files import require_forge_model_files
    from src.image_backends.forge_zimage_profile import ZImageProfile
    from src.image_backends.image_backend_types import FORGE_IMAGE_BACKEND_ID
    from src.image_backends.webui_family_backend import WebUIFamilyImageBackend

    backend_id = str(backend.backend_id)
    if not isinstance(backend, WebUIFamilyImageBackend):
        return
    if "adetailer" in stage_names and not backend.capabilities.supports_localized_adetailer:
        _require_no_localized_adetailer(record, backend_id)
    if backend_id != FORGE_IMAGE_BACKEND_ID:
        return
    hypernetworks = forge.requested_hypernetworks_for_njr(record)
    if hypernetworks and not backend.capabilities.supports_hypernetworks:
        raise ValueError(
            "Hypernetworks are not supported by the Forge runtime (the pinned Forge Neo removed them), but this job "
            f"requests: {', '.join(hypernetworks)}. Nothing was queued. Remove the hypernetwork, or select the A1111 "
            "compatibility runtime (webui_runtime_identity = a1111_webui) to use it."
        )
    profile = resolve_model_profile(getattr(record, "backend_options", None) or {})
    require_forge_model_files(getattr(record, "base_model", None), profile)
    if isinstance(profile, (KleinProfile, ZImageProfile, Flux1Profile)):
        # Total physical RAM below the qualified host class is a warning, then the job is queued (owner decision
        # 2026-11-28, superseding Q3's block). It is read through the backend's own seam, looked up at call time, so
        # the probe the dispatch check uses is the one Queue uses.
        probe = getattr(forge, "read_host_memory")  # noqa: B009 - a module seam, not an exported name
        for warning in check_klein_host_memory(profile, probe=probe).warnings:
            logger.warning("Queued anyway: %s", warning)


def _require_no_localized_adetailer(record: Any, backend_id: str) -> None:
    from src.pipeline.adetailer_localized import (
        LOCALIZED_ONLY,
        LocalizedRefinementError,
        execution_mode,
    )

    for stage in getattr(record, "stage_chain", None) or ():
        if getattr(stage, "stage_type", None) != "adetailer" or not getattr(
            stage, "enabled", False
        ):
            continue
        config = dict(getattr(stage, "extra", None) or {})
        if isinstance(config.get("extra"), Mapping):
            config.update(config["extra"])
        try:
            mode = execution_mode(config)
        except LocalizedRefinementError as exc:
            raise ValueError(f"ADetailer stage refused: {exc}. Nothing was queued.") from exc
        if mode == LOCALIZED_ONLY:
            raise ValueError(
                f"The '{backend_id}' image backend cannot run StableNew's localized-only ADetailer refinement (it "
                "needs the companion extension of the managed Forge runtime). Nothing was queued. Switch the image "
                "runtime to Forge (forge_webui), or turn off the ADetailer stage for this job."
            )


__all__ = ["IMAGE_STAGE_NAMES", "require_image_admission", "require_image_plan"]
