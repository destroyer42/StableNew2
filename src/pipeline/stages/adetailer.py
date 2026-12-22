"""The ADetailer pass of ``Pipeline`` and its stage wrapper."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image

from src.api.types import GenerateError, GenerateErrorCode
from src.api.webui_runtime_identity import WebUIRuntimeIdentityMismatch
from src.config import app_config
from src.controller.runtime_state import CancellationError
from src.pipeline import adetailer_character_lora as face_lora
from src.pipeline.adetailer_checkpoint import ADetailerCheckpointSelection
from src.pipeline.adetailer_contract import schema_issues
from src.pipeline.adetailer_effectiveness import build_effectiveness, response_infotexts
from src.pipeline.adetailer_localized import (
    EXECUTION_MODE_KEY,
    LEGACY_WHOLE_IMAGE,
    LOCALIZED_ONLY,
    LocalizedOutcome,
    LocalizedRefinementError,
    build_request,
    encode_png,
    execution_mode,
    localized_refusals,
    verify_and_composite,
    verify_published,
)
from src.pipeline.image_performance import adetailer_passes
from src.pipeline.model_synchronizer import operator_model_title
from src.pipeline.no_output_reason import empty_response_reason, exception_reason
from src.pipeline.runtime_admission import PipelineStageError, attach_runtime_warning
from src.pipeline.stage_artifact_writer import extract_stage_history, unique_image_path
from src.prompting.prompt_optimizer_registry import (
    build_prompt_optimization_record,
    build_prompt_optimizer_analysis_record,
    build_prompt_optimizer_v3_record,
)
from src.refinement.prompt_patcher import apply_prompt_patch
from src.utils.webui_resource_names import normalize_vae_config_value

if TYPE_CHECKING:
    from src.pipeline.executor import Pipeline

# The executor's logger name: log records and their filters stay as they were.
logger = logging.getLogger("src.pipeline.executor")


def _adetailer_refusal(message: str) -> PipelineStageError:
    """A visible, fail-closed ADetailer stage failure (never a silent fallback to whole-image processing)."""

    logger.error("[adetailer/localized] %s", message)
    return PipelineStageError(
        GenerateError(code=GenerateErrorCode.ADETAILER_CONFIG, message=message, stage="adetailer")
    )


def run_adetailer(
    self: Pipeline,
    input_image_path: Path,
    prompt: str,
    negative_prompt: str,
    config: dict[str, Any],
    run_dir: Path,
    image_name: str | None = None,
    cancel_token: Any = None,
) -> dict[str, Any] | None:
    """
    Run ADetailer for automatic face/detail enhancement.

    Args:
        input_image_path: Path to input image
        prompt: Text prompt
        negative_prompt: Negative prompt (fallback if no adetailer_negative_prompt)
        config: Configuration for ADetailer
        run_dir: Run directory
        cancel_token: Optional cancellation token

    Returns:
        Enhanced image metadata or None if cancelled/failed
    """
    # Check for cancellation before starting
    self._ensure_not_cancelled(cancel_token, "adetailer start")

    # Check if ADetailer is enabled
    if not config.get("adetailer_enabled", False):
        logger.info("ADetailer is disabled, skipping")
        return None

    # Emit status update for stage start
    total_steps = config.get("steps", 20)
    self._emit_stage_start("adetailer", total_steps=total_steps)

    # The image backend has already projected the runner's frozen checkpoint decision.
    requested_model = config.get("model") or config.get("sd_model_checkpoint")
    # Handle VAE: get from config but don't default to fallback if empty
    requested_vae = normalize_vae_config_value(
        config.get("vae")
        if "vae" in config
        else (config.get("sd_vae") if "sd_vae" in config else config.get("vae_name"))
    )
    use_request_local_pinning = app_config.adetailer_request_local_pinning_enabled()
    legacy_safe_payload = app_config.adetailer_experiment_legacy_safe_payload_enabled()
    performance = self._image_performance.active
    if performance is not None:
        selection = ADetailerCheckpointSelection.from_config(config)
        performance.checkpoint = {
            "selection": selection.mode if selection else "legacy",
            "effective": operator_model_title(requested_model) if requested_model else None,
            "observed": None,
            "switch_requested": False,
            "switch_verified": False,
            "request_local_pinning": use_request_local_pinning,
        }
        raw_mode = config.get(EXECUTION_MODE_KEY)
        if raw_mode in (None, LOCALIZED_ONLY, LEGACY_WHOLE_IMAGE):
            performance.mode = execution_mode(config)

    # Filter out ADetailer model names (they end with .pt and start with face_/hand_/person_/mediapipe)
    if requested_model:
        model_lower = requested_model.lower()
        is_adetailer_model = model_lower.endswith(".pt") and any(
            model_lower.startswith(prefix) for prefix in ["face_", "hand_", "person_", "mediapipe"]
        )
        if is_adetailer_model:
            logger.warning(
                "ADetailer detected adetailer model name '%s' in model field; ignoring SD model switch",
                requested_model,
            )
            requested_model = None  # Don't try to set this as SD model

    logger.info(f"Starting ADetailer for: {input_image_path.name}")

    # Load input image
    init_image = self._load_image_base64(input_image_path)
    if not init_image:
        logger.error("Failed to load input image")
        self._note_no_output("adetailer", "the input image could not be loaded")
        return None

    # Determine the working resolution for this image
    actual_width: int | None = None
    actual_height: int | None = None
    try:
        with Image.open(input_image_path) as image:
            actual_width, actual_height = image.size
    except Exception:
        actual_width = None
        actual_height = None

    def _coerce_dimension(value: Any, fallback: int) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return fallback

    def _normalize_adetailer_scheduler(raw_value: Any) -> str:
        value = str(raw_value or "").strip()
        if not value or value.lower() in {
            "inherit",
            "use same scheduler",
            "use sampler default",
        }:
            return "Use same scheduler"
        return value

    payload_width = actual_width or _coerce_dimension(config.get("width"), 512)
    payload_height = actual_height or _coerce_dimension(config.get("height"), 512)
    enabled_passes = int(bool(config.get("enable_face_pass", True))) + int(
        bool(config.get("enable_hands_pass", config.get("ad_hands_enabled", False)))
    )
    pressure_assessment, runtime_admission = self._admit_stage(
        "adetailer",
        width=payload_width,
        height=payload_height,
        batch_size=1,
        steps=int(config.get("adetailer_steps", config.get("steps", 14)) or 14),
        requested_model=requested_model,
        enabled_passes=max(enabled_passes, 1),
    )

    if use_request_local_pinning:
        logger.info("[adetailer/model-context] using request-local model/VAE pinning path")
    else:
        logger.info("[adetailer/model-context] using global model/VAE switch path")
        self._ensure_model_and_vae(requested_model, requested_vae)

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

    # ADetailer uses custom prompts - never apply global negative merging
    apply_global = False

    # Import fallback tracking helper
    from src.utils.config_helpers import get_with_fallback_warning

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

    # Build ADetailer payload using smart fallback tracking
    # Warns only when keys are actually missing (true fallback), not when user chose defaults
    face_args = {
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
        "ad_inpaint_width": _coerce_dimension(config.get("ad_inpaint_width"), payload_width),
        "ad_inpaint_height": _coerce_dimension(config.get("ad_inpaint_height"), payload_height),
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
        "ad_scheduler": _normalize_adetailer_scheduler(
            get_with_fallback_warning(
                config,
                "adetailer_scheduler",
                "inherit",
                source="run_adetailer",
                warn=False,
            )
        ),
        "ad_prompt": final_prompt,
        "ad_negative_prompt": ad_neg_final,
    }

    hand_args = {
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
        "ad_inpaint_width": _coerce_dimension(config.get("ad_hands_inpaint_width"), payload_width),
        "ad_inpaint_height": _coerce_dimension(
            config.get("ad_hands_inpaint_height"), payload_height
        ),
        "ad_x_offset": 0,  # Disable x tiling
        "ad_y_offset": 0,  # Disable y tiling
        "ad_use_steps": True,
        "ad_steps": config.get("adetailer_hands_steps", 12),
        "ad_use_cfg_scale": True,
        "ad_cfg_scale": config.get("adetailer_hands_cfg", 5.0),
        "ad_denoising_strength": config.get("adetailer_hands_denoise", 0.25),
        "ad_use_sampler": True,
        "ad_sampler": config.get("adetailer_hands_sampler", "DPM++ 2M Karras"),
        "ad_scheduler": _normalize_adetailer_scheduler(
            config.get("adetailer_hands_scheduler", "inherit")
        ),
        "ad_prompt": config.get(
            "adetailer_hands_prompt",
            "well-formed fingers, natural knuckles, correct hand anatomy, sharp details",
        ),
        "ad_negative_prompt": config.get(
            "adetailer_hands_negative_prompt",
            "extra fingers, fused fingers, broken fingers, deformed hands, missing fingers",
        ),
    }

    if legacy_safe_payload:
        logger.info("[adetailer/experiment] applying legacy-safe payload sanitization")
        for pass_args in (face_args, hand_args):
            pass_args["ad_inpaint_only_masked"] = True
            pass_args["ad_use_inpaint_width_height"] = False
            pass_args["ad_inpaint_width"] = payload_width
            pass_args["ad_inpaint_height"] = payload_height
            pass_args["ad_scheduler"] = "Use same scheduler"

    requested_passes = [
        (label, pass_args)
        for label, pass_args in (("face", face_args), ("hands", hand_args))
        if pass_args.get("ad_tab_enable")
    ]
    if performance is not None:
        performance.passes = adetailer_passes(face=face_args, hands=hand_args, verified=None)
    rejected = {
        label: schema_issues(pass_args)
        for label, pass_args in requested_passes
        if schema_issues(pass_args)
    }
    if rejected:
        # The extension drops a pass whose arguments fail its schema without any error, so a requested pass would
        # silently not run (and a lone pass would leave a plain img2img). Fail closed instead of dispatching.
        logger.error(
            "[adetailer/contract] refusing to dispatch: requested pass argument(s) rejected by the pinned ADetailer-Neo schema: %s",
            json.dumps(rejected, sort_keys=True),
        )
        return None
    if not requested_passes:
        # With no pass requested the extension is a no-op, but WebUI would still run the stage's img2img over the
        # whole image. Send nothing and pass the input through unchanged.
        reason = "face and hand passes are both off"
        if performance is not None:
            performance.passthrough = True
        logger.info(
            "[adetailer/no-pass] %s; no request sent, input passes through unchanged", reason
        )
        return {
            "name": Path(input_image_path).stem,
            "stage": "adetailer",
            "skipped": True,
            "skip_reason": reason,
            "input_image": str(input_image_path),
            "path": str(input_image_path),
            "adetailer_effectiveness": build_effectiveness(
                face_args=face_args,
                hand_args=hand_args,
                request_completed=False,
                input_image=input_image_path,
                output_image=None,
                dispatched=False,
                skipped_reason=reason,
            ),
        }

    # An absent mode is a job compiled before localized-only existed: it keeps the whole-image request below.
    try:
        adetailer_mode = execution_mode(config)
    except LocalizedRefinementError as exc:
        raise _adetailer_refusal(str(exc)) from exc
    if performance is not None:
        performance.mode = adetailer_mode
    if adetailer_mode == LOCALIZED_ONLY:
        refusals = localized_refusals(requested_passes)
        if refusals:
            raise _adetailer_refusal("; ".join(refusals))

    payload = {
        "init_images": [init_image],
        "prompt": final_prompt,
        "negative_prompt": ad_neg_final,
        "sampler_name": config.get("adetailer_sampler", "DPM++ 2M Karras"),
        "steps": config.get("adetailer_steps", 28),
        "cfg_scale": config.get("adetailer_cfg", 7.0),
        "denoising_strength": config.get("adetailer_denoise", 0.4),
        "width": payload_width,
        "height": payload_height,
        "seed": config.get("seed", -1),
        "alwayson_scripts": {
            "ADetailer": {
                "args": [
                    True,
                    False,
                    face_args,
                    hand_args,
                ]
            }
        },
    }
    # A locked family's shift (Z-Image Turbo: 9.0) is frozen in the stage at compile; without it on the request the
    # masked inpaints run at Forge's default (3.5), not the shift the picture was made at.
    if config.get("distilled_cfg_scale") is not None:
        payload["distilled_cfg_scale"] = float(config["distilled_cfg_scale"])
    override_settings: dict[str, Any] = {}
    if use_request_local_pinning:
        if requested_model:
            payload["sd_model"] = requested_model
            override_settings["sd_model_checkpoint"] = requested_model
        if requested_vae:
            payload["sd_vae"] = requested_vae
            override_settings["sd_vae"] = requested_vae
        if override_settings:
            payload["override_settings"] = override_settings
    entry_drift_warning = self._check_model_drift(
        stage_name="adetailer",
        requested_model=requested_model,
        when="entry",
    )
    # Add scheduler if present in config
    payload_scheduler = str(config.get("scheduler") or "").strip()
    if payload_scheduler:
        normalized_payload_scheduler = _normalize_adetailer_scheduler(payload_scheduler)
        if normalized_payload_scheduler != "Use same scheduler":
            payload["scheduler"] = normalized_payload_scheduler

    payload_override_settings = payload.get("override_settings")
    if not isinstance(payload_override_settings, dict):
        payload_override_settings = {}
    adetailer_args_payload = self._clean_metadata_payload(
        payload.get("alwayson_scripts", {}).get("ADetailer", {}).get("args", [])
    )

    # Request-local sd_vae/sd_model overrides are the authoritative signal for
    # the ADetailer pass. WebUI's ambient /options state may still report the
    # base VAE/model because ADetailer applies request-scoped overrides.
    payload_sd_model = str(payload.get("sd_model") or "")
    payload_sd_vae = str(payload.get("sd_vae") or "")
    payload_override_model = str(payload_override_settings.get("sd_model_checkpoint") or "")
    payload_override_vae = str(payload_override_settings.get("sd_vae") or "")

    logger.info(
        "[adetailer/diagnostics] requested_model=%s requested_vae=%s normalized_vae=%s request_local_pinning=%s experiment_legacy_safe_payload=%s payload_sd_model=%s payload_sd_vae=%s payload_override_model=%s payload_override_vae=%s width=%s height=%s face_enabled=%s face_use_inpaint_wh=%s face_inpaint=%sx%s hands_enabled=%s hands_use_inpaint_wh=%s hands_inpaint=%sx%s",
        requested_model or "",
        requested_vae or "",
        self._normalize_vae_name(requested_vae),
        use_request_local_pinning,
        legacy_safe_payload,
        payload_sd_model,
        payload_sd_vae,
        payload_override_model,
        payload_override_vae,
        payload_width,
        payload_height,
        face_args.get("ad_tab_enable"),
        face_args.get("ad_use_inpaint_width_height"),
        face_args.get("ad_inpaint_width"),
        face_args.get("ad_inpaint_height"),
        hand_args.get("ad_tab_enable"),
        hand_args.get("ad_use_inpaint_width_height"),
        hand_args.get("ad_inpaint_width"),
        hand_args.get("ad_inpaint_height"),
    )
    logger.info(
        "[adetailer/args] %s",
        json.dumps(adetailer_args_payload, ensure_ascii=False, sort_keys=True),
    )
    for pass_label, pass_args in (("face", face_args), ("hands", hand_args)):
        if bool(pass_args.get("ad_use_inpaint_width_height")) and (
            int(pass_args.get("ad_inpaint_width") or payload_width) != payload_width
            or int(pass_args.get("ad_inpaint_height") or payload_height) != payload_height
        ):
            logger.warning(
                "[adetailer/inpaint-resolution] %s pass uses explicit inpaint size %sx%s against source %sx%s",
                pass_label,
                pass_args.get("ad_inpaint_width"),
                pass_args.get("ad_inpaint_height"),
                payload_width,
                payload_height,
            )

    localized_original: Image.Image | None = None
    if adetailer_mode == LOCALIZED_ONLY:
        # No whole-image img2img: the companion runs only the requested passes' masked inpaints and returns the
        # masks it used. The request keeps this stage's prompt, sampler and request-local pinning fields.
        with Image.open(input_image_path) as source_image:
            localized_original = source_image.convert("RGB")
        payload = build_request(
            original=localized_original,
            passes=requested_passes,
            generation={
                key: payload[key]
                for key in (
                    *(
                        "prompt",
                        "negative_prompt",
                        "sampler_name",
                        "steps",
                        "cfg_scale",
                        "seed",
                    ),
                    *("scheduler", "override_settings", "distilled_cfg_scale"),
                )
                if key in payload
            },
        )

    # Create progress callback that reports to controller
    def on_adetailer_progress(
        percent: float,
        eta: float | None,
        current_step: int | None = None,
        total_steps: int | None = None,
    ) -> None:
        if self.progress_controller:
            eta_text = f"ETA: {int(eta)}s" if eta else "ETA: --"
            if current_step is not None and total_steps is not None:
                eta_text = f"Step {current_step}/{total_steps}, {eta_text}"
            self.progress_controller.report_progress("adetailer", percent, eta_text)

    # Call adetailer endpoint (internally routes to img2img with ADETAILER_RETRY_POLICY)
    stage_start = time.monotonic()
    try:
        response = self._generate_images_with_progress(
            "adetailer",
            payload,
            poll_interval=0.5,
            progress_callback=on_adetailer_progress,
            stage_label="adetailer",
            cancel_token=cancel_token,
        )
    except Exception:
        logger.error(
            "[adetailer/diagnostics] request failed | requested_model=%s requested_vae=%s normalized_vae=%s request_local_pinning=%s experiment_legacy_safe_payload=%s payload_sd_model=%s payload_sd_vae=%s payload_override_model=%s payload_override_vae=%s width=%s height=%s face_use_inpaint_wh=%s face_inpaint=%sx%s hands_use_inpaint_wh=%s hands_inpaint=%sx%s",
            requested_model or "",
            requested_vae or "",
            self._normalize_vae_name(requested_vae),
            use_request_local_pinning,
            legacy_safe_payload,
            payload_sd_model,
            payload_sd_vae,
            payload_override_model,
            payload_override_vae,
            payload_width,
            payload_height,
            face_args.get("ad_use_inpaint_width_height"),
            face_args.get("ad_inpaint_width"),
            face_args.get("ad_inpaint_height"),
            hand_args.get("ad_use_inpaint_width_height"),
            hand_args.get("ad_inpaint_width"),
            hand_args.get("ad_inpaint_height"),
            exc_info=True,
        )
        raise
    stage_duration_ms = int((time.monotonic() - stage_start) * 1000)

    # Check for cancellation before response verification or publication.
    self._ensure_not_cancelled(cancel_token, "adetailer post-call")
    self._image_performance.begin_finalization()
    gen_info = self._extract_generation_info(response) if response else {}

    localized_outcome: LocalizedOutcome | None = None
    if localized_original is not None:
        info = response.get("info") if isinstance(response, dict) else None
        evidence = info.get("stablenew_localized") if isinstance(info, dict) else None
        if isinstance(evidence, dict):
            # The client carries the refined image as ``images[0]`` and the rest of the evidence under ``info``.
            returned = (response or {}).get("images") or []
            evidence = {**evidence, "image": returned[0] if returned else None}
        try:
            localized_outcome = verify_and_composite(
                original=localized_original,
                response=evidence,
                passes=requested_passes,
            )
        except LocalizedRefinementError as exc:
            raise _adetailer_refusal(
                f"localized refinement could not be verified, so nothing was published: {exc}"
            ) from exc
        if performance is not None:
            evidence = localized_outcome.record
            performance.passes = adetailer_passes(
                face=face_args, hands=hand_args, verified=evidence
            )
            performance.mask_count = evidence["effective_mask_count"]
            performance.passthrough = localized_outcome.image is None
        if localized_outcome.image is None:
            # No eligible mask (or nothing sampled): the input is the result, byte for byte.
            reason = (
                "no eligible face or hand mask"
                if localized_outcome.record["zero_mask_passthrough"]
                else "no mask was refined"
            )
            logger.info("[adetailer/localized] %s; input passes through unchanged", reason)
            return {
                "name": Path(input_image_path).stem,
                "stage": "adetailer",
                "skipped": True,
                "skip_reason": reason,
                "input_image": str(input_image_path),
                "path": str(input_image_path),
                EXECUTION_MODE_KEY: adetailer_mode,
                "adetailer_localized": localized_outcome.record,
                "adetailer_effectiveness": build_effectiveness(
                    face_args=face_args,
                    hand_args=hand_args,
                    request_completed=True,
                    input_image=input_image_path,
                    output_image=input_image_path,
                    adaptive_refinement=adaptive_refinement or None,
                    skipped_reason=reason,
                ),
            }
        # Only the verified composite is ever written: backend pixels inside the authorized region, source
        # pixels everywhere else.
        assert isinstance(response, dict)
        response["images"] = [encode_png(localized_outcome.image)]

    if not response or "images" not in response:
        logger.error("adetailer failed")
        self._note_no_output("adetailer", empty_response_reason(response))
        return None

    # Save enhanced image
    # Use provided image_name or fallback to timestamp
    if image_name:
        final_image_name = image_name
    else:
        final_image_name = self._default_stage_image_name(
            stage="adetailer",
            input_image_path=input_image_path,
        )
    image_path = unique_image_path(run_dir, final_image_name)

    # Extract stage history from input image
    stage_history = extract_stage_history(input_image_path)

    # Query WebUI for ACTUAL current model and VAE
    model_name = (
        requested_model
        or config.get("model")
        or config.get("sd_model_checkpoint")
        or self.client.get_current_model()
        or "Unknown"
    )
    vae_name = requested_vae or config.get("vae") or self.client.get_current_vae() or "Automatic"
    logger.info("[manifest/adetailer] model=%s vae=%s", model_name, vae_name)

    metadata = {
        "name": final_image_name,
        "stage": "adetailer",
        "timestamp": datetime.now().strftime("%Y%m%d_%H%M%S"),
        "original_prompt": prompt,
        "final_prompt": payload.get("prompt", prompt),
        "original_negative_prompt": base_ad_neg,
        "final_negative_prompt": ad_neg_final,
        "global_negative_applied": apply_global,
        "global_negative_terms": "",  # Always empty for ADetailer per design
        "input_image": str(input_image_path),
        "config": self._clean_metadata_payload(payload),
        "path": str(image_path),
        "prompt_optimization": build_prompt_optimization_record(prompt_optimizer_result),
        "prompt_optimizer_analysis": build_prompt_optimizer_analysis_record(
            prompt_optimizer_analysis
        ),
        "prompt_optimizer_v3": build_prompt_optimizer_v3_record(
            prompt_optimizer_result,
            prompt_optimizer_analysis,
        ),
        # PR-PIPE-001: Enhanced metadata fields
        "job_id": getattr(self, "_current_job_id", None),
        "run_id": run_dir.name,  # PR-METADATA-001: Cross-reference to run_metadata.json
        "model": model_name,
        "vae": vae_name,
        "seeds": self._build_seed_metadata(config, gen_info),  # D-MANIFEST-001
        "stage_duration_ms": stage_duration_ms,
        "pressure_assessment": pressure_assessment,
        "runtime_admission": runtime_admission,
        # Accumulated stage history from input image
        "stage_history": stage_history,
        # Legacy fields for backward compatibility
        "requested_seed": payload.get("seed", -1),
        "actual_seed": gen_info.get("seed"),
        "actual_subseed": gen_info.get("subseed"),
        EXECUTION_MODE_KEY: adetailer_mode,
    }
    if localized_outcome is not None:
        metadata["adetailer_localized"] = localized_outcome.record
    attach_runtime_warning(
        metadata,
        {
            "type": "runtime_admission",
            "status": runtime_admission.get("status"),
            "reasons": list(runtime_admission.get("reasons") or []),
        }
        if str(runtime_admission.get("status") or "healthy") != "healthy"
        else None,
    )
    attach_runtime_warning(metadata, entry_drift_warning)
    attach_runtime_warning(
        metadata,
        self._check_model_drift(
            stage_name="adetailer",
            requested_model=requested_model,
            when="exit",
        ),
    )
    if adaptive_refinement:
        metadata["adaptive_refinement"] = self._attach_prompt_patch_provenance(
            adaptive_refinement,
            stage_name="adetailer",
            original_positive=original_final_prompt,
            original_negative=original_final_negative,
            final_positive=final_prompt,
            final_negative=ad_neg_final,
        )
    writer = self._artifact_writer()
    response_images = response.get("images") if isinstance(response, dict) else None
    image_b64 = (
        response_images[0] if isinstance(response_images, list) and response_images else None
    )
    if image_b64 is None:
        logger.error("adetailer returned no image payload to save")
        self._note_no_output("adetailer", "the backend returned no image to save")
        return None
    actual_path = writer.save(
        image_b64, image_path, stage="adetailer", run_dir=run_dir, manifest=metadata
    )
    if isinstance(response_images, list):
        response_images[0] = None
    if isinstance(response, dict):
        response["images"] = []
    if actual_path and localized_outcome is not None and localized_original is not None:
        # Finalization proof on the file itself; a file that fails it is removed, never published.
        try:
            with Image.open(actual_path) as written:
                verify_published(
                    original=localized_original, published=written, outcome=localized_outcome
                )
        except (LocalizedRefinementError, OSError) as exc:
            Path(actual_path).unlink(missing_ok=True)
            raise _adetailer_refusal(
                f"the written image failed preservation verification and was removed: {exc}"
            ) from exc
    if actual_path:
        try:
            # Detection, execution, observable change and (unreviewed) improvement are recorded separately; the
            # comparison is the image sent to ADetailer against the image it returned, never a later stage's output.
            metadata["adetailer_effectiveness"] = build_effectiveness(
                face_args=face_args,
                hand_args=hand_args,
                request_completed=True,
                input_image=input_image_path,
                output_image=actual_path,
                infotexts=response_infotexts(response),
                adaptive_refinement=adaptive_refinement or None,
            )
        except Exception as exc:  # noqa: BLE001 - evidence must never fail a completed stage
            logger.warning("[adetailer/effectiveness] evidence unavailable: %s", exc)
        # Use actual image stem (includes _copy suffix if collision occurred)
        metadata = writer.record(
            metadata,
            stage="adetailer",
            primary_path=actual_path,
            manifest_path=Path(run_dir) / "manifests" / f"{actual_path.stem}.json",
            input_image_path=input_image_path,
            prompt_optimizer_result=prompt_optimizer_result,
            prompt_optimizer_config=prompt_optimizer_config,
            prompt_optimizer_analysis=prompt_optimizer_analysis,
        )

        logger.info(f"adetailer completed: {final_image_name}")
        return metadata

    return None


def run_adetailer_stage(
    self: Pipeline,
    input_image_path: Path,
    config: dict[str, Any],
    output_dir: Path,
    image_name: str,
    prompt: str | None = None,
    negative_prompt: str | None = None,
    cancel_token: Any = None,
) -> dict[str, Any] | None:
    """
    Run adetailer stage using the shared ADetailer helper.
    """
    try:
        self._ensure_not_cancelled(cancel_token, "adetailer stage start")
        output_dir.mkdir(parents=True, exist_ok=True)

        logger.info("ADETAILER_STAGE CONFIG KEYS: %s", list(config.keys()) if config else "EMPTY")
        logger.info(
            "ADETAILER_STAGE VALUES: denoise=%s, steps=%s, model=%s, sampler=%s",
            config.get("adetailer_denoise") if config else "NO_CONFIG",
            config.get("adetailer_steps") if config else "NO_CONFIG",
            config.get("adetailer_model") if config else "NO_CONFIG",
            config.get("adetailer_sampler") if config else "NO_CONFIG",
        )

        adetailer_cfg = dict(config or {})
        adetailer_cfg.setdefault(
            "pipeline", config.get("pipeline", {}) if isinstance(config, dict) else {}
        )
        if isinstance(config, dict) and "prompt_optimizer" in config:
            adetailer_cfg.setdefault("prompt_optimizer", config.get("prompt_optimizer"))
        # Use adetailer-specific prompts if provided, otherwise fallback to txt2img prompts
        config_positive = adetailer_cfg.get("adetailer_prompt", "").strip()
        config_negative = adetailer_cfg.get("adetailer_negative_prompt", "").strip()
        prompt_text = face_lora.stage_prompt(adetailer_cfg, config_positive, prompt)
        negative_text = config_negative if config_negative else (negative_prompt or "")
        logger.debug(
            "[adetailer/stage] config_positive='%s' config_negative='%s' using prompt='%s' negative='%s'",
            config_positive[:40] if config_positive else "(empty)",
            config_negative[:40] if config_negative else "(empty)",
            prompt_text[:40] if prompt_text else "(empty)",
            negative_text[:40] if negative_text else "(empty)",
        )
        result = self.run_adetailer(
            input_image_path,
            prompt_text,
            negative_text,
            adetailer_cfg,
            output_dir,
            image_name=image_name,
            cancel_token=cancel_token,
        )
        if result:
            self._last_adetailer_result = result
        return result
    except CancellationError:
        raise
    except (PipelineStageError, WebUIRuntimeIdentityMismatch):
        raise
    except Exception as e:
        logger.error(f"adetailer stage failed: {e}")
        self._note_no_output("adetailer", f"stage failed: {exception_reason(e)}")
        return None
