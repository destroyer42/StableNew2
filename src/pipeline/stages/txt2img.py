"""The ``txt2img`` stage body of ``Pipeline``."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.api.webui_runtime_identity import WebUIRuntimeIdentityMismatch
from src.conditioning.openpose import SLOT_FIELD as OPENPOSE_SLOT_FIELD
from src.conditioning.openpose import ConditioningError
from src.controller.runtime_state import CancellationError
from src.generation_profiles.contract import RECIPE_FLOW_SHIFT
from src.pipeline.backend_setting_evidence import setting_values
from src.pipeline.card_settings import HIRES_MODEL_KEY
from src.pipeline.global_prompt_policy import txt2img_global_switches
from src.pipeline.no_output_reason import empty_response_reason, exception_reason
from src.pipeline.runtime_admission import PipelineStageError
from src.pipeline.stage_artifact_writer import record_image_seeds, unique_image_path
from src.prompting.prompt_optimizer_registry import (
    build_prompt_optimization_record,
    build_prompt_optimizer_analysis_record,
    build_prompt_optimizer_v3_record,
)
from src.refinement.prompt_patcher import apply_prompt_patch

if TYPE_CHECKING:
    from src.pipeline.executor import Pipeline

# The executor's logger name: log records and their filters stay as they were.
logger = logging.getLogger("src.pipeline.executor")


def run_txt2img_stage(
    self: Pipeline,
    prompt: str,
    negative_prompt: str,
    config: dict[str, Any],
    output_dir: Path,
    image_name: str,
    cancel_token: Any = None,
    learning_sample_names: bool = False,
) -> dict[str, Any] | None:
    """
    Run single txt2img stage for individual prompt.

    Args:
        prompt: Text prompt
        negative_prompt: Negative prompt
        config: Configuration dictionary
        output_dir: Output directory
        image_index: Index for naming

    Returns:
        Generated image metadata or None if failed
    """
    # Looked up on the executor at call time, so a patch of ``src.pipeline.executor.<name>`` reaches here.
    from src.pipeline import executor as _executor

    get_global_webui_process_manager = _executor.get_global_webui_process_manager  # type: ignore[attr-defined]

    try:
        self._ensure_not_cancelled(cancel_token, "txt2img stage start")
        # Ensure output directory exists
        output_dir.mkdir(parents=True, exist_ok=True)

        # Verify directory creation succeeded
        if not output_dir.exists():
            logger.error(f"Failed to create output directory: {output_dir}")
            return None

        logger.debug(f"Output directory confirmed: {output_dir}")

        # Build txt2img payload - config may have txt2img sub-dict OR be flat
        # Support both formats for compatibility
        txt2img_config = config.get("txt2img", None)
        if txt2img_config is None:
            # Flat stage config, as built by WebUIFamilyImageBackend._txt2img_executor_config
            txt2img_config = config

        # Extract batch_size from config (images_per_prompt)
        stage_batch_size = config.get("batch_size", 1)
        logger.debug(
            "[executor/txt2img] config batch_size=%s stage_batch_size=%s",
            config.get("batch_size"),
            stage_batch_size,
        )
        requested_model = txt2img_config.get("model") or txt2img_config.get("sd_model_checkpoint")
        requested_vae = txt2img_config.get("vae")
        pressure_assessment, runtime_admission = self._admit_stage(
            "txt2img",
            width=int(txt2img_config.get("width", 512) or 512),
            height=int(txt2img_config.get("height", 512) or 512),
            batch_size=int(stage_batch_size or 1),
            steps=int(txt2img_config.get("steps", 20) or 20),
            requested_model=requested_model,
        )

        # Apply global positive and negative prompts to txt2img stage only
        apply_global_positive, apply_global_negative = txt2img_global_switches(config)
        frozen_positive, policy_source = self._global_prompt_terms(config, "global_positive_prompt")
        frozen_negative, _ = self._global_prompt_terms(config, "global_negative_prompt")
        adaptive_refinement = dict(config.get("adaptive_refinement") or {})
        from src.image_backends.exact_model_profile import resolve_model_profile
        from src.image_backends.forge_zimage_profile import (
            ZImageProfile,
            project_zimage_wire_payload,
            verify_zimage_dispatch_state,
        )

        exact_zimage = isinstance(
            resolve_model_profile(config.get("backend_options")), ZImageProfile
        )
        original_positive_prompt = prompt
        original_negative_prompt = negative_prompt
        prompt_patch = self._extract_prompt_patch_payload(adaptive_refinement)
        if exact_zimage and not prompt_patch:
            # The exact profile already has its composed prompt in the frozen NJR.
            patched_positive, patched_negative = prompt, negative_prompt
        else:
            patch_application = apply_prompt_patch(prompt, negative_prompt, prompt_patch)
            patched_positive = patch_application.positive.patched
            patched_negative = patch_application.negative.patched

        # Apply global positive (prepends quality/style terms).
        if exact_zimage and not (apply_global_positive and frozen_positive):
            enhanced_positive, positive_global_applied, positive_global_terms = (
                patched_positive,
                False,
                "",
            )
        else:
            _, enhanced_positive, positive_global_applied, positive_global_terms = (
                self._merge_stage_positive(patched_positive, apply_global_positive, frozen_positive)
            )
        if positive_global_applied:
            logger.debug(
                "✨ Applied global positive terms (txt2img stage) - Enhanced: '%s'",
                (enhanced_positive[:100] + "...")
                if len(enhanced_positive) > 100
                else enhanced_positive,
            )

        # Apply global negative (appends NSFW prevention terms)
        _, enhanced_negative, negative_global_applied, negative_global_terms = (
            self._merge_stage_negative(patched_negative, apply_global_negative, frozen_negative)
        )
        if negative_global_applied:
            logger.debug(
                "dY>нЛ,? Applied global negative terms (txt2img stage) - Enhanced: '%s'",
                (enhanced_negative[:100] + "...")
                if len(enhanced_negative) > 100
                else enhanced_negative,
            )

        # Check if refiner is configured for SDXL (native API support via override_settings)
        refiner_checkpoint = txt2img_config.get("refiner_checkpoint")
        # Allow either ratio (0-1) or absolute step count via refiner_switch_steps
        refiner_switch_at = txt2img_config.get("refiner_switch_at", 0.8)
        try:
            base_steps_for_switch = int(txt2img_config.get("steps", 20))
        except Exception:
            base_steps_for_switch = 20
        try:
            switch_steps = int(txt2img_config.get("refiner_switch_steps", 0) or 0)
        except Exception:
            switch_steps = 0
        if switch_steps and base_steps_for_switch > 0:
            # Convert absolute step to ratio clamped to (0,1)
            computed_ratio = max(0.01, min(0.99, switch_steps / float(base_steps_for_switch)))
            logger.info(
                "🔀 Converting refiner_switch_steps=%d of %d to ratio=%.3f",
                switch_steps,
                base_steps_for_switch,
                computed_ratio,
            )
            refiner_switch_at = computed_ratio
        # use_refiner must be explicitly True in config AND valid checkpoint/ratio
        # Read from txt2img_config (nested) or fall back to top-level config (flat payload)
        use_refiner_flag = txt2img_config.get("use_refiner", config.get("use_refiner", False))
        use_refiner = (
            use_refiner_flag  # Must be explicitly True
            and refiner_checkpoint
            and refiner_checkpoint != "None"
            and refiner_checkpoint.strip() != ""
            and 0.0 < refiner_switch_at < 1.0
        )

        # Log refiner status for debugging
        if not use_refiner_flag and refiner_checkpoint:
            logger.info(
                "[executor/txt2img] refiner disabled via use_refiner=False; checkpoint ignored"
            )
        elif use_refiner:
            logger.info(
                "[executor/txt2img] refiner enabled checkpoint=%s switch_at=%.3f",
                refiner_checkpoint,
                refiner_switch_at,
            )

        if use_refiner:
            # Compute expected switch step number within the base pass and within combined progress
            try:
                base_steps = int(txt2img_config.get("steps", 20))
            except Exception:
                base_steps = 20
            enable_hr = bool(txt2img_config.get("enable_hr", False))
            hr_steps_cfg = int(txt2img_config.get("hr_second_pass_steps", 0) or 0)
            effective_hr_steps = (
                (hr_steps_cfg if hr_steps_cfg > 0 else base_steps) if enable_hr else 0
            )
            expected_switch_step_base = max(1, int(round(refiner_switch_at * base_steps)))
            expected_switch_step_total = (
                expected_switch_step_base  # progress bars often show total steps
            )
            total_steps_progress = base_steps + effective_hr_steps
            logger.info(
                "[executor/txt2img] SDXL refiner enabled: %s | switch_at=%s (about step %d of base %d; about %d/%d total)",
                refiner_checkpoint,
                refiner_switch_at,
                expected_switch_step_base,
                base_steps,
                expected_switch_step_total,
                total_steps_progress,
            )

        # Debug: log what config we received
        logger.debug("[executor/txt2img] config keys=%s", list(txt2img_config.keys()))
        logger.debug(
            "[executor/txt2img] requested_model='%s' requested_vae='%s'",
            requested_model,
            requested_vae,
        )

        additional_modules = txt2img_config.get("additional_modules")
        if requested_model or requested_vae or additional_modules:
            self._ensure_model_and_vae(requested_model, requested_vae, additional_modules)
        self._check_model_drift(
            stage_name="txt2img",
            requested_model=requested_model,
            when="entry",
            request_local_override_expected=bool(requested_model),
        )

        # Use the requested model/VAE for manifest (what we asked for)
        # Query WebUI only as fallback if not specified in config
        if requested_model:
            model_name = requested_model
        else:
            logger.debug("[executor/txt2img] querying WebUI for current model")
            model_name = self.client.get_current_model() or "Unknown"

        # For VAE: check if key exists in config (even if empty string)
        if "vae" in txt2img_config:
            vae_name = requested_vae or ""  # Use empty string if explicitly set to empty
        else:
            logger.debug("[executor/txt2img] querying WebUI for current VAE")
            vae_name = self.client.get_current_vae() or "Automatic"

        logger.info("[manifest/txt2img] model=%s vae=%s", model_name, vae_name)

        self._ensure_hypernetwork(
            txt2img_config.get("hypernetwork"),
            txt2img_config.get("hypernetwork_strength"),
        )

        # Parse sampler configuration for this stage
        sampler_config = self._parse_sampler_config(txt2img_config)

        # Log configuration validation
        logger.debug("[executor/txt2img] input config=%s", json.dumps(txt2img_config, indent=2))

        logger.debug(
            "[executor/txt2img] about to create payload with batch_size=%s", stage_batch_size
        )
        payload = {
            "prompt": enhanced_positive,  # Use enhanced positive with global terms
            "negative_prompt": enhanced_negative,
            "steps": txt2img_config.get("steps", 20),
            "cfg_scale": txt2img_config.get("cfg_scale", 7.0),
            "width": txt2img_config.get("width", 512),
            "height": txt2img_config.get("height", 512),
            "seed": txt2img_config.get("seed", -1),
            "subseed": txt2img_config.get("subseed", -1),
            "subseed_strength": txt2img_config.get("subseed_strength", 0.0),
            "seed_resize_from_h": txt2img_config.get("seed_resize_from_h", -1),
            "seed_resize_from_w": txt2img_config.get("seed_resize_from_w", -1),
            "clip_skip": txt2img_config.get("clip_skip", 2),
            "batch_size": stage_batch_size,
            "n_iter": txt2img_config.get("n_iter", 1),
            "restore_faces": txt2img_config.get("restore_faces", False),
            "tiling": txt2img_config.get("tiling", False),
            "do_not_save_samples": txt2img_config.get("do_not_save_samples", True),
            "do_not_save_grid": txt2img_config.get("do_not_save_grid", True),
            # Include model and VAE in payload so WebUI uses them for this specific generation
            "sd_model": requested_model,
            "sd_vae": requested_vae,
        }
        if (shift := txt2img_config.get(RECIPE_FLOW_SHIFT)) is not None:
            payload["distilled_cfg_scale"] = float(shift)

        enable_hr = bool(txt2img_config.get("enable_hr", False))
        payload["enable_hr"] = enable_hr
        if enable_hr:
            payload.update(
                {
                    "hr_scale": txt2img_config.get("hr_scale", 2.0),
                    "hr_upscaler": txt2img_config.get("hr_upscaler", "Latent"),
                    "hr_second_pass_steps": txt2img_config.get("hr_second_pass_steps", 0),
                    "hr_resize_x": txt2img_config.get("hr_resize_x", 0),
                    "hr_resize_y": txt2img_config.get("hr_resize_y", 0),
                }
            )
            # Keep the VAE and text encoders of the first pass. Forge answers a hires request without this with an error.
            payload["hr_additional_modules"] = ["Use same choices"]
            if txt2img_config.get(HIRES_MODEL_KEY):
                payload["hr_checkpoint_name"] = txt2img_config[HIRES_MODEL_KEY]
            denoising_strength = txt2img_config.get("denoising_strength")
            if denoising_strength is not None:
                payload["denoising_strength"] = denoising_strength
        # Optional separate sampler for hires second pass
        try:
            hr_sampler_name = txt2img_config.get("hr_sampler_name")
            if hr_sampler_name:
                payload["hr_sampler_name"] = hr_sampler_name
        except Exception:
            logger.warning(
                "hr_sampler_name was left out of the payload for job %s",
                self._current_job_id,
                exc_info=True,
            )

        payload.update(sampler_config)

        prompt_after, negative_after = self._apply_aesthetic_to_payload(payload, config)
        payload["prompt"] = prompt_after
        payload["negative_prompt"] = negative_after
        prompt_optimizer_result, prompt_optimizer_config, prompt_optimizer_analysis = (
            self._run_prompt_optimizer(
                positive_prompt=payload.get("prompt", ""),
                negative_prompt=payload.get("negative_prompt", ""),
                config=config,
                stage_name="txt2img",
            )
        )
        payload["prompt"] = prompt_optimizer_result.positive.optimized_prompt
        payload["negative_prompt"] = prompt_optimizer_result.negative.optimized_prompt
        payload, prompt_optimizer_analysis = self._apply_prompt_stage_policy(
            stage_name="txt2img",
            current_config=payload,
            source_config=dict(txt2img_config or {}),
            prompt_optimizer_analysis=prompt_optimizer_analysis,
        )
        try:
            logger.debug(
                "[executor/txt2img] final negative prompt='%s'",
                (payload["negative_prompt"][:160] + "...")
                if len(payload["negative_prompt"]) > 160
                else payload["negative_prompt"],
            )
        except Exception:
            logger.warning(
                "Could not log the prompt for job %s",
                self._current_job_id,
                exc_info=True,
            )

        # Add styles if specified
        if txt2img_config.get("styles"):
            payload["styles"] = txt2img_config["styles"]

        # Add refiner support (SDXL native API - top-level parameters)
        if use_refiner:
            # WebUI v1.10+ supports native refiner via API parameters
            # This doesn't require explicit model switching, so Safe Mode shouldn't block it
            # However, if the refiner checkpoint name doesn't exist in WebUI, it may fail silently

            # Strip hash from checkpoint name if present (e.g., "model.safetensors [abc123]" -> "model.safetensors")
            # Defensive: ensure refiner_checkpoint is string before split
            try:
                ref_str = str(refiner_checkpoint) if refiner_checkpoint else ""
                refiner_checkpoint_clean = ref_str.split(" [")[0] if " [" in ref_str else ref_str
            except Exception:
                refiner_checkpoint_clean = str(refiner_checkpoint) if refiner_checkpoint else ""

            # Log Safe Mode status for transparency
            if not self.client.options_write_enabled:
                logger.info(
                    "[executor/txt2img] refiner enabled with Safe Mode active. "
                    "Using WebUI's native refiner API (no explicit model switch needed). "
                    "Refiner checkpoint: %s",
                    refiner_checkpoint_clean,
                )

            # Refiner parameters go at the top level of the payload
            payload["refiner_checkpoint"] = refiner_checkpoint_clean
            payload["refiner_switch_at"] = refiner_switch_at
            logger.debug(
                "[executor/txt2img] refiner params checkpoint=%s switch_at=%s",
                refiner_checkpoint_clean,
                refiner_switch_at,
            )

        # Log final payload for validation
        logger.debug("[executor/txt2img] sending payload=%s", json.dumps(payload, indent=2))
        logger.debug(
            "[executor/txt2img] final payload batch_size=%s n_iter=%s expected_images=%s",
            payload.get("batch_size"),
            payload.get("n_iter"),
            payload.get("batch_size", 1) * payload.get("n_iter", 1),
        )

        # Generate image
        self._apply_webui_defaults_once()

        def on_txt2img_progress(
            percent: float,
            eta: float | None,
            current_step: int | None = None,
            total_steps: int | None = None,
        ) -> None:
            if self.progress_controller:
                eta_text = f"ETA: {int(eta)}s" if eta else "ETA: --"
                if current_step is not None and total_steps is not None:
                    eta_text = f"Step {current_step}/{total_steps}, {eta_text}"
                self.progress_controller.report_progress("txt2img", percent, eta_text)

        from src.image_backends.forge_flux1_profile import project_flux1_wire_payload

        payload = project_zimage_wire_payload(config, payload, prompt=original_positive_prompt)
        payload = project_flux1_wire_payload(
            config, payload
        )  # PR-IMG-FLUX-130: distilled guidance; no-op otherwise
        zimage_selection = verify_zimage_dispatch_state(config, self.client)
        # PR-IMG-CNET-210: one ControlNet unit joins alwayson_scripts only on the request that is actually sent. The
        # unit-free ``payload`` stays the copy used for logs and manifests (it never carries image bytes), and the
        # snapshot is re-verified by hash here, immediately before the POST.
        from src.image_backends.forge_controlnet_units import (
            apply_conditioning,
            classify_response,
        )

        conditioning_config = (
            config
            if config.get(OPENPOSE_SLOT_FIELD) is not None
            or config.get("controlnet_units") is not None
            else txt2img_config
        )
        conditioning_field = (
            "controlnet_units"
            if conditioning_config.get("controlnet_units") is not None
            else OPENPOSE_SLOT_FIELD
        )
        wire_payload, conditioning_evidence = apply_conditioning(conditioning_config, payload)
        from src.pipeline.learning_sample_evidence import managed_runtime_observation

        learning_runtime_before = (
            managed_runtime_observation(get_global_webui_process_manager())
            if learning_sample_names
            else None
        )
        response = self._generate_images_with_progress(
            "txt2img",
            wire_payload,
            poll_interval=0.5,
            progress_callback=on_txt2img_progress,
            stage_label="txt2img",
            cancel_token=cancel_token,
        )
        self._image_performance.begin_finalization()
        if conditioning_evidence is not None:
            generated_expected = max(
                1, int(payload.get("batch_size", 1) or 1) * int(payload.get("n_iter", 1) or 1)
            )
            response, output_evidence = classify_response(
                response, conditioning_config, expected=generated_expected
            )
            conditioning_evidence = {**conditioning_evidence, **output_evidence}

        returned = response.get("images") if isinstance(response, dict) else None
        if isinstance(returned, list):
            self._image_performance.base_images_returned = len(returned)
            if self._image_performance.active is not None:
                self._image_performance.active.returned_images = len(returned)
        if not response or "images" not in response or not response["images"]:
            logger.error("txt2img failed - no images returned")
            self._note_no_output("txt2img", empty_response_reason(response))
            return None

        gen_info = self._extract_generation_info(response) if response else {}

        # Log how many images were actually generated
        num_images_received = len(response["images"])
        logger.debug(
            "[executor/txt2img] WebUI returned %s image(s) expected=%s",
            num_images_received,
            payload.get("batch_size", 1) * payload.get("n_iter", 1),
        )

        # Save ALL images with unique filenames
        # When multiple images are returned (batch_size > 1 OR n_iter > 1), use _batch{idx} suffix
        saved_paths = []
        batch_size = payload.get("batch_size", 1)
        n_iter = payload.get("n_iter", 1)
        expected_image_count = max(1, int(batch_size) * int(n_iter))
        run_dir = self._resolve_run_dir(output_dir)
        base_metadata = {
            "stage": "txt2img",
            **(
                {
                    "zimage_effective_request": dict(payload),
                    "zimage_selection": zimage_selection,
                    "zimage_profile": txt2img_config.get("zimage_provenance"),
                }
                if zimage_selection is not None
                else {}
            ),
            "timestamp": datetime.now().strftime("%Y%m%d_%H%M%S"),
            "original_prompt": original_positive_prompt,
            "final_prompt": payload.get("prompt", enhanced_positive),
            "global_positive_applied": positive_global_applied,
            "global_positive_terms": positive_global_terms if positive_global_applied else "",
            "global_positive_enabled": bool(apply_global_positive),
            "frozen_global_positive_terms": frozen_positive,
            "original_negative_prompt": original_negative_prompt,
            "final_negative_prompt": payload.get("negative_prompt", enhanced_negative),
            "global_negative_applied": negative_global_applied,
            "global_negative_terms": negative_global_terms if negative_global_applied else "",
            "global_negative_enabled": bool(apply_global_negative),
            "frozen_global_negative_terms": frozen_negative,
            "global_prompt_policy_source": policy_source,
            "seed": payload.get("seed", -1),
            "subseed": payload.get("subseed", -1),
            "subseed_strength": payload.get("subseed_strength", 0.0),
            "config": self._clean_metadata_payload(payload),
            "job_id": getattr(self, "_current_job_id", None),
            "requested_seed": payload.get("seed", -1),
            "actual_seed": gen_info.get("seed"),
            "actual_subseed": gen_info.get("subseed"),
            "all_seeds": gen_info.get("all_seeds"),
            "requested_subseed": payload.get("subseed", -1),
            "all_subseeds": gen_info.get("all_subseeds"),
            "backend_textual_inversion": gen_info.get("backend_textual_inversion"),
            "backend_reported_settings": gen_info.get("backend_reported_settings"),
            "dispatched_settings": setting_values(payload),
            "model": model_name,
            "vae": vae_name,
            "pressure_assessment": pressure_assessment,
            "runtime_admission": runtime_admission,
            "prompt_optimization": build_prompt_optimization_record(prompt_optimizer_result),
            "prompt_optimizer_analysis": build_prompt_optimizer_analysis_record(
                prompt_optimizer_analysis
            ),
            "prompt_optimizer_v3": build_prompt_optimizer_v3_record(
                prompt_optimizer_result,
                prompt_optimizer_analysis,
            ),
        }
        if str(runtime_admission.get("status") or "healthy") != "healthy":
            base_metadata["runtime_warnings"] = [
                {
                    "type": "runtime_admission",
                    "status": runtime_admission.get("status"),
                    "reasons": list(runtime_admission.get("reasons") or []),
                }
            ]
        if conditioning_evidence is not None:
            base_metadata[conditioning_field] = dict(conditioning_evidence)
        writer = self._artifact_writer()
        saved_variants: list[tuple[Path, dict[str, Any]]] = []
        response_images = response.get("images") if isinstance(response, dict) else None
        if not isinstance(response_images, list):
            response_images = list(response.get("images") or [])

        for batch_idx in range(num_images_received):
            # Learning artifacts have an externally meaningful sample
            # identity; normal outputs retain their legacy batch suffix.
            # This applies when batch_size > 1 OR n_iter > 1
            if num_images_received > 1:
                batch_image_name = (
                    f"{image_name}_s{batch_idx + 1:02d}"
                    if learning_sample_names
                    else f"{image_name}_batch{batch_idx}"
                )
            else:
                # Single image: use original name
                batch_image_name = f"{image_name}_s01" if learning_sample_names else image_name

            # PR-FILENAME-001: Apply collision failsafe
            image_path = unique_image_path(output_dir, batch_image_name)

            logger.debug(
                "[executor/txt2img] saving image %s/%s: %s",
                batch_idx + 1,
                num_images_received,
                image_path.name,
            )
            image_metadata = dict(base_metadata)
            record_image_seeds(
                image_metadata, gen_info, batch_idx, payload, self._build_seed_metadata
            )
            image_metadata["name"] = batch_image_name
            image_metadata["path"] = str(image_path)
            image_metadata["output_path"] = str(image_path)
            if learning_sample_names:
                from src.pipeline.learning_sample_evidence import observed_sample

                sample = observed_sample(
                    str(image_path),
                    batch_idx,
                    gen_info,
                    num_images_received,
                    str(getattr(self, "_current_job_id", "") or ""),
                )
                if sample is not None:
                    image_metadata["learning_sample"] = sample
            actual_path = writer.save(
                response_images[batch_idx],
                image_path,
                stage="txt2img",
                run_dir=run_dir,
                manifest=image_metadata,
            )
            response_images[batch_idx] = None
            if not actual_path:
                logger.error("Failed to save image %s", image_path)
                continue

            saved_paths.append(actual_path)
            if image_metadata.get("learning_sample"):
                image_metadata["learning_sample"]["path"] = str(actual_path)
            manifest_dir = output_dir / "manifests"
            manifest_dir.mkdir(exist_ok=True, parents=True)
            variant_manifest_path = manifest_dir / f"{actual_path.stem}.json"
            saved_variants.append((variant_manifest_path, image_metadata))
        if isinstance(response, dict):
            response["images"] = []

        # Use the first image for metadata and return value (backward compatibility)
        if saved_paths:
            image_path = saved_paths[0]
            # Always use original image_name for metadata (without _batch suffix)
            batch_image_name = image_name
        else:
            logger.error("No images were saved successfully")
            self._note_no_output(
                "txt2img", "the returned images could not be saved to the output folder"
            )
            return None

        saved_image_count = len(saved_paths)
        partial_success = (
            0 < saved_image_count < expected_image_count
            or 0 < num_images_received < expected_image_count
            or saved_image_count < num_images_received
        )
        if partial_success:
            logger.warning(
                "txt2img partial success: expected=%s returned=%s saved=%s",
                expected_image_count,
                num_images_received,
                saved_image_count,
            )

        for variant_manifest_path, image_metadata in saved_variants:
            image_metadata["expected_images"] = expected_image_count
            image_metadata["returned_images"] = num_images_received
            image_metadata["saved_images"] = saved_image_count
            image_metadata["partial_success"] = partial_success
            image_metadata["recovery_classification"] = (
                "partial_image_response" if partial_success else None
            )
            # The record names the requested path, and a failing artifact record fails the stage.
            writer.record(
                image_metadata,
                stage="txt2img",
                primary_path=image_metadata["path"],
                manifest_path=variant_manifest_path,
                attach_errors_raise=True,
                failure_message="Failed to save variant manifest",
                saved_message="Saved variant manifest",
                prompt_optimizer_result=prompt_optimizer_result,
                prompt_optimizer_config=prompt_optimizer_config,
                prompt_optimizer_analysis=prompt_optimizer_analysis,
            )

        if True:  # Keep original indentation for metadata block
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            metadata = {
                "name": image_name,
                "stage": "txt2img",
                "timestamp": timestamp,
                "original_prompt": original_positive_prompt,
                "final_prompt": payload.get("prompt", enhanced_positive),
                "global_positive_applied": positive_global_applied,
                "global_positive_terms": positive_global_terms if positive_global_applied else "",
                "global_positive_enabled": bool(apply_global_positive),
                "frozen_global_positive_terms": frozen_positive,
                "original_negative_prompt": original_negative_prompt,
                "final_negative_prompt": payload.get("negative_prompt", enhanced_negative),
                "global_negative_applied": negative_global_applied,
                "global_negative_terms": negative_global_terms if negative_global_applied else "",
                "global_negative_enabled": bool(apply_global_negative),
                "frozen_global_negative_terms": frozen_negative,
                "global_prompt_policy_source": policy_source,
                "seed": payload.get("seed", -1),
                "subseed": payload.get("subseed", -1),
                "subseed_strength": payload.get("subseed_strength", 0.0),
                "requested_seed": payload.get("seed", -1),
                "actual_seed": gen_info.get("seed"),
                "all_seeds": gen_info.get("all_seeds"),
                "requested_subseed": payload.get("subseed", -1),
                "actual_subseed": gen_info.get("subseed"),
                "all_subseeds": gen_info.get("all_subseeds"),
                "backend_textual_inversion": gen_info.get("backend_textual_inversion"),
                "backend_reported_settings": gen_info.get("backend_reported_settings"),
                "dispatched_settings": setting_values(payload),
                "config": self._clean_metadata_payload(payload),
                "output_path": str(image_path),
                "path": str(image_path),
                "all_paths": [
                    str(p) for p in saved_paths
                ],  # All generated images for batch processing
                "expected_images": expected_image_count,
                "returned_images": num_images_received,
                "saved_images": saved_image_count,
                "partial_success": partial_success,
                "recovery_classification": "partial_image_response" if partial_success else None,
                "pressure_assessment": pressure_assessment,
                "runtime_admission": runtime_admission,
                "prompt_optimization": build_prompt_optimization_record(prompt_optimizer_result),
                "prompt_optimizer_analysis": build_prompt_optimizer_analysis_record(
                    prompt_optimizer_analysis
                ),
                "prompt_optimizer_v3": build_prompt_optimizer_v3_record(
                    prompt_optimizer_result,
                    prompt_optimizer_analysis,
                ),
            }
            if str(runtime_admission.get("status") or "healthy") != "healthy":
                metadata["runtime_warnings"] = [
                    {
                        "type": "runtime_admission",
                        "status": runtime_admission.get("status"),
                        "reasons": list(runtime_admission.get("reasons") or []),
                    }
                ]
            if conditioning_evidence is not None:
                metadata[conditioning_field] = dict(conditioning_evidence)
        if adaptive_refinement:
            metadata["adaptive_refinement"] = self._attach_prompt_patch_provenance(
                adaptive_refinement,
                stage_name="txt2img",
                original_positive=original_positive_prompt,
                original_negative=original_negative_prompt,
                final_positive=payload.get("prompt", enhanced_positive),
                final_negative=payload.get("negative_prompt", enhanced_negative),
            )

        metadata = self._attach_manifest_artifact(
            metadata=metadata,
            stage="txt2img",
            primary_path=image_path,
            manifest_path=saved_variants[0][0] if saved_variants else None,
            output_paths=[str(path) for path in saved_paths],
        )

        if learning_sample_names:
            metadata["learning_samples"] = {
                "contract": "learning_samples/1",
                "runtime_before": learning_runtime_before,
                "runtime_after": managed_runtime_observation(get_global_webui_process_manager()),
                "samples": [
                    m["learning_sample"] for _, m in saved_variants if m.get("learning_sample")
                ],
            }
        # Manifests already saved per-variant in the loop above
        return metadata

    except CancellationError:
        raise
    except (PipelineStageError, WebUIRuntimeIdentityMismatch, ConditioningError):
        raise
    except Exception as e:
        logger.error(f"txt2img stage failed: {str(e)}")
        self._note_no_output("txt2img", f"stage failed: {exception_reason(e)}")
        return None
