"""The ``upscale`` stage body of ``Pipeline``."""

from __future__ import annotations

import base64
import logging
import time
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image
from requests import HTTPError  # type: ignore[import-untyped]

from src.api.client import WebUIGenerationOutcomeUnknownError, WebUIUnavailableError
from src.api.webui_runtime_identity import WebUIRuntimeIdentityMismatch
from src.controller.runtime_state import CancellationError
from src.pipeline.card_settings import (
    BATCH_REQUEST_KEY,
    FACE_RESTORER_KEY,
    REDRAW_UPSCALER_KEY,
    UPSCALER_TILE_KEY,
)
from src.pipeline.image_performance import observe_cleanup
from src.pipeline.no_output_reason import empty_response_reason, exception_reason
from src.pipeline.runtime_admission import PipelineStageError, attach_runtime_warning
from src.pipeline.stage_artifact_writer import extract_stage_history, unique_image_path
from src.pipeline.stages.upscale_extras import send_extras_upscale
from src.prompting.prompt_optimizer_registry import (
    build_prompt_optimizer_analysis_record,
    build_prompt_optimizer_v3_record_from_prompts,
)
from src.refinement.prompt_patcher import apply_prompt_patch

if TYPE_CHECKING:
    from src.pipeline.executor import Pipeline

# The executor's logger name: log records and their filters stay as they were.
logger = logging.getLogger("src.pipeline.executor")


def run_upscale_stage(
    self: Pipeline,
    input_image_path: Path,
    config: dict[str, Any],
    output_dir: Path,
    image_name: str,
    cancel_token: Any = None,
) -> dict[str, Any] | None:
    """
    Run upscale stage for image enhancement.

    Args:
        input_image_path: Path to input image
        config: Upscale configuration
        output_dir: Output directory
        image_name: Base name for output image

    Returns:
        Generated image metadata or None if failed
    """
    try:
        self._ensure_not_cancelled(cancel_token, "upscale stage start")

        requested_model = config.get("model") or config.get("sd_model_checkpoint")
        # Handle VAE: get from config but don't default to fallback if empty
        requested_vae = (
            config.get("vae")
            if "vae" in config
            else (config.get("sd_vae") if "sd_vae" in config else config.get("vae_name"))
        )

        # Ensure output directory exists
        output_dir.mkdir(parents=True, exist_ok=True)

        # Load input image as base64
        input_image_b64 = self._load_image_base64(input_image_path)
        if not input_image_b64:
            logger.error(f"Failed to load input image: {input_image_path}")
            self._note_no_output("upscale", "the input image could not be loaded")
            return None

        upscale_mode = config.get("upscale_mode", "single")
        adaptive_refinement = dict(config.get("adaptive_refinement") or {})
        original_positive_prompt = str(config.get("prompt", "") or "")
        original_negative_prompt = str(config.get("negative_prompt", "") or "")
        patch_application = apply_prompt_patch(
            original_positive_prompt,
            original_negative_prompt,
            self._extract_prompt_patch_payload(adaptive_refinement),
        )
        patched_positive_prompt = patch_application.positive.patched
        patched_negative_prompt = patch_application.negative.patched
        prompt_optimizer_analysis = self._build_prompt_analysis(
            positive_prompt=patched_positive_prompt,
            negative_prompt=patched_negative_prompt,
            config=config,
            stage_name="upscale",
        )
        config, prompt_optimizer_analysis = self._apply_prompt_stage_policy(
            stage_name="upscale",
            current_config=dict(config or {}),
            source_config=dict(config or {}),
            prompt_optimizer_analysis=prompt_optimizer_analysis,
        )
        prompt_optimizer_v3 = build_prompt_optimizer_v3_record_from_prompts(
            positive_original=patched_positive_prompt,
            negative_original=patched_negative_prompt,
            positive_final=patched_positive_prompt,
            negative_final=patched_negative_prompt,
            bundle=prompt_optimizer_analysis,
        )

        # DEBUG: Log full upscale config
        logger.info(
            "UPSCALE CONFIG RECEIVED: mode=%s, upscaler=%s, resize=%s, steps=%s, sampler=%s, denoise=%s",
            upscale_mode,
            config.get("upscaler", "NOT_SET"),
            config.get("upscaling_resize", "NOT_SET"),
            config.get("steps", "NOT_SET"),
            config.get("sampler_name", "NOT_SET"),
            config.get("denoising_strength", "NOT_SET"),
        )

        # REMOVED: ensure_safe_upscale_defaults() was interfering with user's tile_size=0 config
        # Forcing ESRGAN_tile to 512 broke the upscaler's tiling logic
        # User has been running tile_size=0 successfully - don't override it
        pressure_assessment: dict[str, Any] | None = None
        runtime_admission: dict[str, Any] | None = None
        entry_drift_warning: dict[str, Any] | None = None
        setting_warnings: list[dict[str, Any]] = []

        # Pre-upscale memory management (upscale is memory-intensive)
        try:
            import gc

            import psutil  # type: ignore[import-untyped]

            mem = psutil.virtual_memory()
            mem_percent = mem.percent
            mem_available_gb = mem.available / (1024**3)

            # Upscale can use a lot of RAM - check memory pressure
            if mem_percent > 85.0 or mem_available_gb < 3.0:
                logger.warning(
                    "[executor/upscale] high memory pressure before upscale: %.1f%% used, %.1fGB available; freeing caches",
                    mem_percent,
                    mem_available_gb,
                )

                # Force GC and VRAM clear to free memory
                gc.collect()
                if hasattr(self.client, "free_vram"):
                    observe_cleanup(
                        self.client,
                        self._image_performance,
                        reason="pressure_mitigation",
                        stage="upscale",
                        unload_model=False,
                        force_gc=True,
                    )

        except Exception as exc:
            logger.debug("Pre-upscale memory check failed (non-fatal): %s", exc)

        if upscale_mode == "img2img":
            # Use img2img for upscaling with denoising
            # First get original image dimensions to calculate target size
            try:
                image_bytes = base64.b64decode(input_image_b64)
                with Image.open(BytesIO(image_bytes)) as pil_image:
                    orig_width, orig_height = pil_image.size
            except Exception as exc:
                logger.error("Failed to inspect image dimensions for upscale: %s", exc)
                return None

            upscale_factor = config.get("upscaling_resize", 2.0)
            target_width = int(orig_width * upscale_factor)
            target_height = int(orig_height * upscale_factor)
            pressure_assessment, runtime_admission = self._admit_stage(
                "upscale",
                width=target_width,
                height=target_height,
                batch_size=1,
                steps=int(config.get("steps", 20) or 20),
                requested_model=requested_model,
                upscale_source=(config, orig_width, orig_height),
            )
            upscale_factor = float(config.get("upscaling_resize", upscale_factor) or upscale_factor)
            target_width = int(orig_width * upscale_factor)
            target_height = int(orig_height * upscale_factor)

            logger.info(
                "UPSCALE DIAG: mode=img2img, upscaler=%s, resize=%s, input=%sx%s, target=%sx%s",
                config.get("upscaler", "4xUltrasharp_4xUltrasharpV10"),
                upscale_factor,
                orig_width,
                orig_height,
                target_width,
                target_height,
            )

            payload = {
                "init_images": [input_image_b64],
                "prompt": patched_positive_prompt,
                "negative_prompt": patched_negative_prompt,
                "steps": config.get("steps", 20),
                "cfg_scale": config.get("cfg_scale", 7.0),
                "denoising_strength": config.get("denoising_strength", 0.35),
                "width": target_width,
                "height": target_height,
                "sampler_name": config.get("sampler_name", "Euler a"),
                "scheduler": config.get("scheduler", "normal"),
                "seed": config.get("seed", -1),
                "clip_skip": config.get("clip_skip", 2),
                "batch_size": 1,
                "n_iter": 1,
            }
            override_settings: dict[str, Any] = {}
            if requested_model:
                payload["sd_model"] = requested_model
                override_settings["sd_model_checkpoint"] = requested_model
            if requested_vae:
                payload["sd_vae"] = requested_vae
                override_settings["sd_vae"] = requested_vae
            if config.get(REDRAW_UPSCALER_KEY):
                override_settings["upscaler_for_img2img"] = config[REDRAW_UPSCALER_KEY]
            if config.get(UPSCALER_TILE_KEY):
                override_settings["ESRGAN_tile"] = int(config[UPSCALER_TILE_KEY])
            if config.get(FACE_RESTORER_KEY):
                payload["restore_faces"] = True
                override_settings["face_restoration_model"] = config[FACE_RESTORER_KEY]
            if override_settings:
                payload["override_settings"] = override_settings
            entry_drift_warning = self._check_model_drift(
                stage_name="upscale",
                requested_model=requested_model,
                when="entry",
                request_local_override_expected=bool(requested_model),
            )

            try:
                logger.info(
                    "upscale(img2img) params => steps=%s, denoise=%s, sampler=%s, scheduler=%s, target=%sx%s",
                    payload.get("steps"),
                    payload.get("denoising_strength"),
                    payload.get("sampler_name"),
                    payload.get("scheduler"),
                    target_width,
                    target_height,
                )
            except Exception:
                logger.warning(
                    "Could not log the request parameters for job %s",
                    self._current_job_id,
                    exc_info=True,
                )

            # Apply global negative if any (upscale-as-img2img path may include a negative prompt)
            global_applied = False
            global_terms = ""
            try:
                original_neg = payload.get("negative_prompt", "")
                if original_neg:
                    apply_global = (
                        config.get("pipeline", {}) if isinstance(config, dict) else {}
                    ).get("apply_global_negative_upscale", True)
                    frozen_terms, _ = self._global_prompt_terms(config, "global_negative_prompt")
                    _, enhanced_neg, global_applied, global_terms = self._merge_stage_negative(
                        original_neg, apply_global, frozen_terms
                    )
                    payload["negative_prompt"] = enhanced_neg
                    if global_applied:
                        logger.debug(
                            "Applied global NSFW prevention (upscale img2img) - Enhanced: '%s'",
                            (enhanced_neg[:120] + "...")
                            if len(enhanced_neg) > 120
                            else enhanced_neg,
                        )
                    else:
                        logger.info("Global negative skipped for upscale(img2img) stage")
            except Exception:
                logger.warning(
                    "Global negative terms were NOT applied to the upscale prompt for job %s; upscaling without them",
                    self._current_job_id,
                    exc_info=True,
                )

            # Track timing for this stage
            stage_start = time.monotonic()
            response = self._generate_images("img2img", payload)
            stage_duration_ms = int((time.monotonic() - stage_start) * 1000)
            response_key = "images"
            image_key = 0
        else:
            # Use extra-single-image upscaling via client API
            upscaler = config.get("upscaler", "4xUltrasharp_4xUltrasharpV10")
            upscaling_resize = config.get("upscaling_resize", 2.0)
            gfpgan_vis = config.get("gfpgan_visibility", 0.0)
            codeformer_vis = config.get("codeformer_visibility", 0.0)
            codeformer_weight = config.get("codeformer_weight", 0.5)

            orig_width: int | None = None  # type: ignore[no-redef]
            orig_height: int | None = None  # type: ignore[no-redef]
            try:
                image_bytes = base64.b64decode(input_image_b64)
                with Image.open(BytesIO(image_bytes)) as pil_image:
                    orig_width, orig_height = pil_image.size
            except Exception as exc:
                logger.warning(
                    "UPSCALE DIAG: failed to read input size for %s: %s",
                    input_image_path.name,
                    exc,
                )

            logger.info(
                "UPSCALE DIAG: mode=single, upscaler=%s, resize=%s, input=%sx%s, target=%sx%s",
                upscaler,
                upscaling_resize,
                orig_width if orig_width is not None else "?",
                orig_height if orig_height is not None else "?",
                int(orig_width * upscaling_resize) if orig_width is not None else "?",
                int(orig_height * upscaling_resize) if orig_height is not None else "?",
            )
            if orig_width is not None and orig_height is not None:
                pressure_assessment, runtime_admission = self._admit_stage(
                    "upscale",
                    width=int(orig_width * upscaling_resize),
                    height=int(orig_height * upscaling_resize),
                    batch_size=1,
                    steps=int(config.get("steps", 20) or 20),
                    requested_model=requested_model,
                    upscale_source=(config, orig_width, orig_height),
                )
                upscaling_resize = float(
                    config.get("upscaling_resize", upscaling_resize) or upscaling_resize
                )
            if runtime_admission is None:
                runtime_admission = self._ensure_runtime_admissible(
                    stage_name="upscale",
                    pressure_assessment=pressure_assessment,
                )
            entry_drift_warning = self._check_model_drift(
                stage_name="upscale",
                requested_model=requested_model,
                when="entry",
            )

            # Track timing for this stage
            stage_start = time.monotonic()
            # Deliberate (CODE-HEALTH (e)): single mode posts to the extras endpoint, not a sampler generation, so
            # it bypasses _generate_images_with_progress. It already passed the same admission as img2img-mode
            # upscale above (pressure, launch policy, runtime admission with its connection probe and recovery)
            # and the entry drift check; the client applies UPSCALE_RETRY_POLICY and its own timeout. The parts it
            # skips do not apply to extras: the txt2img/img2img payload validator and /progress stall polling.
            extras_request = {
                "upscaler": upscaler,
                "upscaling_resize": upscaling_resize,
                "gfpgan_visibility": gfpgan_vis,
                "codeformer_visibility": codeformer_vis,
                "codeformer_weight": codeformer_weight,
            }
            response, setting_warnings = send_extras_upscale(
                self,
                config=config,
                input_path=input_image_path,
                image_base64=input_image_b64,
                size=(orig_width, orig_height) if orig_width and orig_height else None,
                request=extras_request,
            )
            stage_duration_ms = int((time.monotonic() - stage_start) * 1000)
            response_key = "image"
            image_key = None

        if not response or response_key not in response:
            logger.error("Upscale request failed or returned no image")
            self._note_no_output("upscale", empty_response_reason(response))
            return None

        # Save image
        image_path = unique_image_path(output_dir, image_name)

        # Extract the correct image data based on upscale mode
        if image_key is None:
            image_data = response[response_key]
        else:
            if not response[response_key] or len(response[response_key]) <= image_key:
                logger.error("No image data returned from upscale")
                self._note_no_output("upscale", "the backend returned no image data")
                return None
            image_data = response[response_key][image_key]

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        # Build metadata config based on upscale mode
        if upscale_mode == "img2img":
            config_dict = self._clean_metadata_payload(payload)
            neg_prompt = payload.get("negative_prompt")
        else:
            # Single-image mode doesn't have full payload - include all relevant params
            # BUGFIX: Include steps, sampler, scheduler, denoise in manifest for single mode
            config_dict = {
                **extras_request,
                **{
                    key: config[key]
                    for key in (UPSCALER_TILE_KEY, FACE_RESTORER_KEY, BATCH_REQUEST_KEY)
                    if config.get(key)
                },
                "steps": config.get("steps", 20),
                "denoising_strength": config.get("denoising_strength", 0.35),
                "sampler_name": config.get("sampler_name", "Euler a"),
                "scheduler": config.get("scheduler", "normal"),
            }
            neg_prompt = None

        # Extract stage history from input image
        stage_history = extract_stage_history(input_image_path)

        # Query WebUI for ACTUAL current model and VAE
        model_name = (
            config.get("model")
            or config.get("sd_model_checkpoint")
            or self.client.get_current_model()
            or "Unknown"
        )
        vae_name = (
            requested_vae or config.get("vae") or self.client.get_current_vae() or "Automatic"
        )
        logger.info("[manifest/upscale] model=%s vae=%s", model_name, vae_name)

        metadata = {
            "name": image_name,
            "stage": "upscale",
            "timestamp": timestamp,
            "input_image": str(input_image_path),
            "final_negative_prompt": neg_prompt,
            "global_negative_applied": global_applied if "global_applied" in locals() else False,
            "global_negative_terms": global_terms
            if "global_terms" in locals() and global_applied
            else "",
            "config": config_dict,
            "path": str(image_path),
            # PR-PIPE-001: Enhanced metadata fields
            "job_id": getattr(self, "_current_job_id", None),
            "model": model_name,
            "vae": vae_name,
            "requested_seed": config.get("seed") if upscale_mode == "img2img" else None,
            "actual_seed": None,  # Upscale doesn't return seed info
            "actual_subseed": None,  # Upscale doesn't return seed info
            "stage_duration_ms": stage_duration_ms,
            "pressure_assessment": pressure_assessment
            or {
                "schema": "stablenew.stage-pressure.v1",
                "stage": "upscale",
                "status": "normal",
                "reasons": [],
            },
            "runtime_admission": runtime_admission
            or {
                "schema": "stablenew.runtime-admission.v1",
                "stage": "upscale",
                "status": "healthy",
                "reasons": [],
            },
            "prompt_optimizer_analysis": build_prompt_optimizer_analysis_record(
                prompt_optimizer_analysis
            ),
            "prompt_optimizer_v3": prompt_optimizer_v3,
            # Accumulated stage history from previous stages
            "stage_history": stage_history,
        }
        attach_runtime_warning(
            metadata,
            {
                "type": "runtime_admission",
                "status": (runtime_admission or {}).get("status"),
                "reasons": list((runtime_admission or {}).get("reasons") or []),
            }
            if runtime_admission and str(runtime_admission.get("status") or "healthy") != "healthy"
            else None,
        )
        attach_runtime_warning(metadata, entry_drift_warning)
        for setting_warning in setting_warnings:
            attach_runtime_warning(metadata, setting_warning)
        attach_runtime_warning(
            metadata,
            self._check_model_drift(
                stage_name="upscale",
                requested_model=requested_model,
                when="exit",
                request_local_override_expected=bool(requested_model and upscale_mode == "img2img"),
            ),
        )
        if adaptive_refinement:
            metadata["adaptive_refinement"] = self._attach_prompt_patch_provenance(
                adaptive_refinement,
                stage_name="upscale",
                original_positive=original_positive_prompt,
                original_negative=original_negative_prompt,
                final_positive=payload.get("prompt", patched_positive_prompt)
                if upscale_mode == "img2img"
                else patched_positive_prompt,
                final_negative=payload.get("negative_prompt", patched_negative_prompt)
                if upscale_mode == "img2img"
                else patched_negative_prompt,
            )
        run_dir = self._resolve_run_dir(output_dir)
        writer = self._artifact_writer()
        actual_path = writer.save(
            image_data, image_path, stage="upscale", run_dir=run_dir, manifest=metadata
        )
        if image_key is None:
            response[response_key] = None
        elif isinstance(response.get(response_key), list):
            response[response_key][image_key] = None
        if actual_path:
            # Use actual stem from saved path (includes _copy suffix if collision)
            metadata = writer.record(
                metadata,
                stage="upscale",
                primary_path=actual_path,
                manifest_path=Path(output_dir) / "manifests" / f"{actual_path.stem}.json",
                input_image_path=input_image_path,
                prompt_optimizer_v3=prompt_optimizer_v3,
            )

            logger.info(f"Upscale completed: {image_path.name}")

            # Post-upscale memory check (warn if still under pressure)
            try:
                import psutil

                mem = psutil.virtual_memory()
                if mem.percent > 90.0:
                    logger.warning(
                        "[executor/upscale] memory still high after upscale: %.1f%% used; consider reducing upscale factor or batch size",
                        mem.percent,
                    )
            except Exception:
                logger.warning(
                    "Memory check after upscale failed for job %s",
                    self._current_job_id,
                    exc_info=True,
                )

            return metadata
        else:
            logger.error(f"Failed to save upscaled image: {image_path}")
            self._note_no_output(
                "upscale", "the upscaled image could not be saved to the output folder"
            )
            return None

    except CancellationError:
        raise
    except (
        PipelineStageError,
        WebUIRuntimeIdentityMismatch,
        WebUIGenerationOutcomeUnknownError,
        WebUIUnavailableError,
        HTTPError,
    ):
        raise
    except Exception as e:
        import traceback

        logger.error(f"Upscale stage failed: {e}")
        self._note_no_output("upscale", f"stage failed: {exception_reason(e)}")
        logger.error(f"Traceback:\n{traceback.format_exc()}")
        return None
