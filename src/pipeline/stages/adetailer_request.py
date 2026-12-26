"""What an ADetailer pass asks for: its prompts, face and hand arguments, request payload and diagnostics."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from src.pipeline import adetailer_character_lora as face_lora
from src.pipeline import eye_repair
from src.refinement.prompt_patcher import apply_prompt_patch

if TYPE_CHECKING:
    from src.pipeline.executor import Pipeline

# The executor's logger name: log records and their filters stay as they were.
logger = logging.getLogger("src.pipeline.executor")


@dataclass(frozen=True)
class ModelChoice:
    """The checkpoint and VAE this pass runs on, and how they reach the backend."""

    requested_model: Any
    requested_vae: Any
    request_local_pinning: bool
    legacy_safe_payload: bool


@dataclass(frozen=True)
class InputImage:
    """The encoded input image and the size the request uses for it."""

    encoded: str
    width: int
    height: int


@dataclass(frozen=True)
class PassPrompts:
    """The final prompts, what they were made from, and the config after the prompt policy."""

    config: dict[str, Any]
    positive: str
    negative: str
    base_negative: str
    original_positive: str
    original_negative: str
    adaptive_refinement: dict[str, Any]
    optimizer_result: Any
    optimizer_config: Any
    optimizer_analysis: Any


@dataclass(frozen=True)
class PassArguments:
    """The extension's face and hand arguments; ``requested`` holds the passes that are switched on.

    ``eyes`` is the eye repair, which only ComfyUI runs (empty when it is off).
    """

    face: dict[str, Any]
    hands: dict[str, Any]
    requested: list[tuple[str, dict[str, Any]]]
    eyes: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PayloadIdentity:
    """The checkpoint and VAE fields as written on the payload, for the diagnostics lines."""

    sd_model: str
    sd_vae: str
    override_model: str
    override_vae: str


def coerce_dimension(value: Any, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def normalize_scheduler(raw_value: Any) -> str:
    value = str(raw_value or "").strip()
    if not value or value.lower() in {
        "inherit",
        "use same scheduler",
        "use sampler default",
    }:
        return "Use same scheduler"
    return value


def resolve_prompts(
    self: Pipeline, config: dict[str, Any], prompt: str, negative_prompt: str
) -> PassPrompts:
    """Choose the pass's prompts, then apply the face LoRA, prompt patch, optimizer and stage policy."""

    # Use adetailer-specific negative prompt if provided, otherwise use txt2img negative
    # NOTE: ADetailer has its own custom prompts and should NOT get global positive/negative applied
    base_ad_neg = config.get("adetailer_negative_prompt", "")
    adaptive_refinement = dict(config.get("adaptive_refinement") or {})
    explicit_profile = config.get("face_mode") in ("single", "multiple")
    if base_ad_neg or (explicit_profile and "adetailer_negative_prompt" in config):
        # Use the specific adetailer negative prompt as-is (no global merging)
        ad_neg_final = base_ad_neg
        logger.info("🎯 Using custom ADetailer negative prompt (no global terms applied)")
    else:
        # No specific adetailer negative, use txt2img negative (already has global + aesthetic + pack)
        ad_neg_final = negative_prompt
        logger.info(
            "🎯 Using txt2img negative prompt for ADetailer (inherited from previous stage)"
        )

    logger.debug(
        "ADETAILER CONFIG RECEIVED: model=%s, steps=%s, denoise=%s, cfg=%s, sampler=%s, confidence=%s",
        config.get("adetailer_model", "NOT_SET"),
        config.get("adetailer_steps", "NOT_SET"),
        config.get("adetailer_denoise", "NOT_SET"),
        config.get("adetailer_cfg", "NOT_SET"),
        config.get("adetailer_sampler", "NOT_SET"),
        config.get("adetailer_confidence", "NOT_SET"),
    )
    logger.debug(
        "ADETAILER PROMPTS RECEIVED: positive='%s', negative='%s'",
        (config.get("adetailer_prompt", "")[:60] + "...")
        if len(config.get("adetailer_prompt", "")) > 60
        else (config.get("adetailer_prompt", "") or "(empty)"),
        (base_ad_neg[:60] + "...") if len(base_ad_neg) > 60 else base_ad_neg,
    )

    # Use adetailer-specific prompt if provided, otherwise use txt2img prompt
    adetailer_prompt = config.get("adetailer_prompt", "")
    final_prompt = (
        adetailer_prompt
        if adetailer_prompt or (explicit_profile and "adetailer_prompt" in config)
        else prompt
    )
    config, final_prompt = face_lora.apply_to_face_pass(config, final_prompt, prompt)
    original_final_prompt = final_prompt
    original_final_negative = ad_neg_final
    patch_application = apply_prompt_patch(
        final_prompt,
        ad_neg_final,
        self._extract_prompt_patch_payload(adaptive_refinement),
    )
    if (
        not explicit_profile
        or patch_application.positive.applied_add
        or patch_application.positive.applied_remove
    ):
        final_prompt = patch_application.positive.patched
    if (
        not explicit_profile
        or patch_application.negative.applied_add
        or patch_application.negative.applied_remove
    ):
        ad_neg_final = patch_application.negative.patched
    prompt_optimizer_result, prompt_optimizer_config, prompt_optimizer_analysis = (
        self._run_prompt_optimizer(
            positive_prompt=final_prompt,
            negative_prompt=ad_neg_final,
            config=config,
            stage_name="adetailer",
        )
    )
    final_prompt = prompt_optimizer_result.positive.optimized_prompt
    ad_neg_final = prompt_optimizer_result.negative.optimized_prompt
    config, prompt_optimizer_analysis = self._apply_prompt_stage_policy(
        stage_name="adetailer",
        current_config=dict(config or {}),
        source_config=dict(config or {}),
        prompt_optimizer_analysis=prompt_optimizer_analysis,
    )
    logger.debug(
        "[adetailer/prompt] adetailer_prompt='%s' txt2img_prompt='%s' final_prompt='%s'",
        adetailer_prompt[:60] if adetailer_prompt else "(empty)",
        prompt[:60] if prompt else "(empty)",
        final_prompt[:60] if final_prompt else "(empty)",
    )
    return PassPrompts(
        config=config,
        positive=final_prompt,
        negative=ad_neg_final,
        base_negative=base_ad_neg,
        original_positive=original_final_prompt,
        original_negative=original_final_negative,
        adaptive_refinement=adaptive_refinement,
        optimizer_result=prompt_optimizer_result,
        optimizer_config=prompt_optimizer_config,
        optimizer_analysis=prompt_optimizer_analysis,
    )


def _face_arguments(prompts: PassPrompts, width: int, height: int) -> dict[str, Any]:
    from src.utils.config_helpers import get_with_fallback_warning

    config = prompts.config
    # Build ADetailer payload using smart fallback tracking
    # Warns only when keys are actually missing (true fallback), not when user chose defaults
    return {
        "ad_model": get_with_fallback_warning(
            config, "adetailer_model", "face_yolov8n.pt", source="run_adetailer"
        ),
        "ad_tab_enable": bool(config.get("enable_face_pass", True)),
        "ad_confidence": get_with_fallback_warning(
            config, "adetailer_confidence", 0.35, source="run_adetailer"
        ),
        "ad_mask_filter_method": get_with_fallback_warning(
            config, "ad_mask_filter_method", "Area", source="run_adetailer", warn=False
        ),
        "ad_mask_k": get_with_fallback_warning(
            config, "ad_mask_k_largest", 3, source="run_adetailer", warn=False
        ),
        "ad_mask_min_ratio": get_with_fallback_warning(
            config, "ad_mask_min_ratio", 0.0, source="run_adetailer", warn=False
        ),
        "ad_mask_max_ratio": get_with_fallback_warning(
            config, "ad_mask_max_ratio", 1.0, source="run_adetailer", warn=False
        ),
        "ad_dilate_erode": get_with_fallback_warning(
            config, "ad_dilate_erode", 4, source="run_adetailer", warn=False
        ),
        "ad_mask_blur": get_with_fallback_warning(
            config, "ad_mask_blur", 6, source="run_adetailer", warn=False
        ),
        "ad_mask_merge_invert": get_with_fallback_warning(
            config, "ad_mask_merge_invert", "None", source="run_adetailer", warn=False
        ),
        "ad_inpaint_only_masked": bool(config.get("ad_inpaint_only_masked", True)),
        "ad_inpaint_only_masked_padding": get_with_fallback_warning(
            config, "adetailer_padding", 32, source="run_adetailer", warn=False
        ),
        "ad_use_inpaint_width_height": bool(config.get("ad_use_inpaint_width_height", False)),
        "ad_inpaint_width": coerce_dimension(config.get("ad_inpaint_width"), width),
        "ad_inpaint_height": coerce_dimension(config.get("ad_inpaint_height"), height),
        "ad_x_offset": 0,  # Disable x tiling
        "ad_y_offset": 0,  # Disable y tiling
        "ad_use_steps": True,
        "ad_steps": get_with_fallback_warning(
            config, "adetailer_steps", 14, source="run_adetailer"
        ),
        "ad_use_cfg_scale": True,
        "ad_cfg_scale": get_with_fallback_warning(
            config, "adetailer_cfg", 5.5, source="run_adetailer"
        ),
        "ad_denoising_strength": get_with_fallback_warning(
            config, "adetailer_denoise", 0.32, source="run_adetailer"
        ),
        "ad_use_sampler": True,
        "ad_sampler": get_with_fallback_warning(
            config, "adetailer_sampler", "DPM++ 2M Karras", source="run_adetailer"
        ),
        "ad_scheduler": normalize_scheduler(
            get_with_fallback_warning(
                config,
                "adetailer_scheduler",
                "inherit",
                source="run_adetailer",
                warn=False,
            )
        ),
        "ad_prompt": prompts.positive,
        "ad_negative_prompt": prompts.negative,
    }


def _hand_arguments(config: dict[str, Any], width: int, height: int) -> dict[str, Any]:
    return {
        "ad_model": config.get("adetailer_hands_model", "hand_yolov8n.pt"),
        "ad_tab_enable": bool(
            config.get("enable_hands_pass", config.get("ad_hands_enabled", False))
        ),
        "ad_confidence": config.get("adetailer_hands_confidence", 0.30),
        "ad_mask_filter_method": config.get("ad_hands_mask_filter_method", "Area"),
        "ad_mask_k": config.get("ad_hands_mask_k", 6),
        "ad_mask_min_ratio": config.get("ad_hands_mask_min_ratio", 0.003),
        "ad_mask_max_ratio": config.get("ad_hands_mask_max_ratio", 1.0),
        "ad_dilate_erode": config.get("ad_hands_dilate_erode", 6),
        "ad_mask_blur": config.get("ad_hands_mask_blur", 4),
        "ad_mask_merge_invert": config.get("ad_hands_mask_merge_invert", "None"),
        "ad_inpaint_only_masked": bool(config.get("ad_hands_inpaint_only_masked", True)),
        "ad_inpaint_only_masked_padding": config.get("ad_hands_padding", 16),
        "ad_use_inpaint_width_height": bool(config.get("ad_hands_use_inpaint_width_height", False)),
        "ad_inpaint_width": coerce_dimension(config.get("ad_hands_inpaint_width"), width),
        "ad_inpaint_height": coerce_dimension(config.get("ad_hands_inpaint_height"), height),
        "ad_x_offset": 0,  # Disable x tiling
        "ad_y_offset": 0,  # Disable y tiling
        "ad_use_steps": True,
        "ad_steps": config.get("adetailer_hands_steps", 12),
        "ad_use_cfg_scale": True,
        "ad_cfg_scale": config.get("adetailer_hands_cfg", 5.0),
        "ad_denoising_strength": config.get("adetailer_hands_denoise", 0.25),
        "ad_use_sampler": True,
        "ad_sampler": config.get("adetailer_hands_sampler", "DPM++ 2M Karras"),
        "ad_scheduler": normalize_scheduler(config.get("adetailer_hands_scheduler", "inherit")),
        "ad_prompt": config.get(
            "adetailer_hands_prompt",
            "well-formed fingers, natural knuckles, correct hand anatomy, sharp details",
        ),
        "ad_negative_prompt": config.get(
            "adetailer_hands_negative_prompt",
            "extra fingers, fused fingers, broken fingers, deformed hands, missing fingers",
        ),
    }


def build_pass_arguments(
    prompts: PassPrompts, choice: ModelChoice, width: int, height: int
) -> PassArguments:
    """Build both passes' extension arguments from the config the prompt policy left."""

    face_args = _face_arguments(prompts, width, height)
    hand_args = _hand_arguments(prompts.config, width, height)
    if choice.legacy_safe_payload:
        logger.info("[adetailer/experiment] applying legacy-safe payload sanitization")
        for pass_args in (face_args, hand_args):
            pass_args["ad_inpaint_only_masked"] = True
            pass_args["ad_use_inpaint_width_height"] = False
            pass_args["ad_inpaint_width"] = width
            pass_args["ad_inpaint_height"] = height
            pass_args["ad_scheduler"] = "Use same scheduler"

    requested_passes = [
        (label, pass_args)
        for label, pass_args in (("face", face_args), ("hands", hand_args))
        if pass_args.get("ad_tab_enable")
    ]
    eyes: dict[str, Any] = {}
    if eye_repair.eye_repair_on(prompts.config):
        eyes = eye_repair.eye_arguments(prompts.config)
        requested_passes.append((eye_repair.LABEL, eyes))
    return PassArguments(face=face_args, hands=hand_args, requested=requested_passes, eyes=eyes)


def build_payload(
    prompts: PassPrompts, passes: PassArguments, choice: ModelChoice, image: InputImage
) -> dict[str, Any]:
    """Build the whole-image request; a localized run takes its generation fields from it."""

    config = prompts.config
    payload: dict[str, Any] = {
        "init_images": [image.encoded],
        "prompt": prompts.positive,
        "negative_prompt": prompts.negative,
        "sampler_name": config.get("adetailer_sampler", "DPM++ 2M Karras"),
        "steps": config.get("adetailer_steps", 28),
        "cfg_scale": config.get("adetailer_cfg", 7.0),
        "denoising_strength": config.get("adetailer_denoise", 0.4),
        "width": image.width,
        "height": image.height,
        "seed": config.get("seed", -1),
        "alwayson_scripts": {
            "ADetailer": {
                "args": [
                    True,
                    False,
                    passes.face,
                    passes.hands,
                ]
            }
        },
    }
    # A locked family's shift (Z-Image Turbo: 9.0) is frozen in the stage at compile; without it on the request the
    # masked inpaints run at Forge's default (3.5), not the shift the picture was made at.
    if config.get("distilled_cfg_scale") is not None:
        payload["distilled_cfg_scale"] = float(config["distilled_cfg_scale"])
    override_settings: dict[str, Any] = {}
    if choice.request_local_pinning:
        if choice.requested_model:
            payload["sd_model"] = choice.requested_model
            override_settings["sd_model_checkpoint"] = choice.requested_model
        if choice.requested_vae:
            payload["sd_vae"] = choice.requested_vae
            override_settings["sd_vae"] = choice.requested_vae
        if override_settings:
            payload["override_settings"] = override_settings
    # Add scheduler if present in config
    payload_scheduler = str(config.get("scheduler") or "").strip()
    if payload_scheduler:
        normalized_payload_scheduler = normalize_scheduler(payload_scheduler)
        if normalized_payload_scheduler != "Use same scheduler":
            payload["scheduler"] = normalized_payload_scheduler
    return payload


def log_request(
    self: Pipeline,
    payload: dict[str, Any],
    passes: PassArguments,
    choice: ModelChoice,
    image: InputImage,
) -> PayloadIdentity:
    """Log what is about to be sent, and return the payload's model fields for a failure line."""

    payload_override_settings = payload.get("override_settings")
    if not isinstance(payload_override_settings, dict):
        payload_override_settings = {}
    adetailer_args_payload = self._clean_metadata_payload(
        payload.get("alwayson_scripts", {}).get("ADetailer", {}).get("args", [])
    )

    # Request-local sd_vae/sd_model overrides are the authoritative signal for
    # the ADetailer pass. WebUI's ambient /options state may still report the
    # base VAE/model because ADetailer applies request-scoped overrides.
    sd_model = str(payload.get("sd_model") or "")
    sd_vae = str(payload.get("sd_vae") or "")
    override_model = str(payload_override_settings.get("sd_model_checkpoint") or "")
    override_vae = str(payload_override_settings.get("sd_vae") or "")

    logger.info(
        "[adetailer/diagnostics] requested_model=%s requested_vae=%s normalized_vae=%s request_local_pinning=%s experiment_legacy_safe_payload=%s payload_sd_model=%s payload_sd_vae=%s payload_override_model=%s payload_override_vae=%s width=%s height=%s face_enabled=%s face_use_inpaint_wh=%s face_inpaint=%sx%s hands_enabled=%s hands_use_inpaint_wh=%s hands_inpaint=%sx%s",
        choice.requested_model or "",
        choice.requested_vae or "",
        self._normalize_vae_name(choice.requested_vae),
        choice.request_local_pinning,
        choice.legacy_safe_payload,
        sd_model,
        sd_vae,
        override_model,
        override_vae,
        image.width,
        image.height,
        passes.face.get("ad_tab_enable"),
        passes.face.get("ad_use_inpaint_width_height"),
        passes.face.get("ad_inpaint_width"),
        passes.face.get("ad_inpaint_height"),
        passes.hands.get("ad_tab_enable"),
        passes.hands.get("ad_use_inpaint_width_height"),
        passes.hands.get("ad_inpaint_width"),
        passes.hands.get("ad_inpaint_height"),
    )
    logger.info(
        "[adetailer/args] %s",
        json.dumps(adetailer_args_payload, ensure_ascii=False, sort_keys=True),
    )
    for pass_label, pass_args in (("face", passes.face), ("hands", passes.hands)):
        if bool(pass_args.get("ad_use_inpaint_width_height")) and (
            int(pass_args.get("ad_inpaint_width") or image.width) != image.width
            or int(pass_args.get("ad_inpaint_height") or image.height) != image.height
        ):
            logger.warning(
                "[adetailer/inpaint-resolution] %s pass uses explicit inpaint size %sx%s against source %sx%s",
                pass_label,
                pass_args.get("ad_inpaint_width"),
                pass_args.get("ad_inpaint_height"),
                image.width,
                image.height,
            )
    return PayloadIdentity(
        sd_model=sd_model, sd_vae=sd_vae, override_model=override_model, override_vae=override_vae
    )


def log_request_failure(
    self: Pipeline,
    identity: PayloadIdentity,
    passes: PassArguments,
    choice: ModelChoice,
    image: InputImage,
) -> None:
    """Log the failed request; call it from the ``except`` block, whose traceback it records."""

    logger.error(
        "[adetailer/diagnostics] request failed | requested_model=%s requested_vae=%s normalized_vae=%s request_local_pinning=%s experiment_legacy_safe_payload=%s payload_sd_model=%s payload_sd_vae=%s payload_override_model=%s payload_override_vae=%s width=%s height=%s face_use_inpaint_wh=%s face_inpaint=%sx%s hands_use_inpaint_wh=%s hands_inpaint=%sx%s",
        choice.requested_model or "",
        choice.requested_vae or "",
        self._normalize_vae_name(choice.requested_vae),
        choice.request_local_pinning,
        choice.legacy_safe_payload,
        identity.sd_model,
        identity.sd_vae,
        identity.override_model,
        identity.override_vae,
        image.width,
        image.height,
        passes.face.get("ad_use_inpaint_width_height"),
        passes.face.get("ad_inpaint_width"),
        passes.face.get("ad_inpaint_height"),
        passes.hands.get("ad_use_inpaint_width_height"),
        passes.hands.get("ad_inpaint_width"),
        passes.hands.get("ad_inpaint_height"),
        exc_info=True,
    )
