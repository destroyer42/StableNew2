"""The ``img2img`` stage body of ``Pipeline``."""

from __future__ import annotations

import base64
import logging
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.api.webui_runtime_identity import WebUIRuntimeIdentityMismatch
from src.controller.runtime_state import CancellationError
from src.pipeline.global_prompt_policy import img2img_global_negative_switch
from src.pipeline.no_output_reason import empty_response_reason, exception_reason
from src.pipeline.runtime_admission import PipelineStageError, attach_runtime_warning
from src.pipeline.stage_artifact_writer import unique_image_path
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


def _variation(config: dict[str, Any]) -> dict[str, Any]:
    """The variation seed fields, or nothing: without a strength a variation seed does nothing."""

    strength = config.get("subseed_strength")
    if not strength:
        return {}
    return {"subseed": config.get("subseed", -1), "subseed_strength": strength}


def run_img2img_stage(
    self: Pipeline,
    input_image_path: Path,
    prompt: str,
    config: dict[str, Any],
    output_dir: Path,
    image_name: str,
    full_config: dict[str, Any] | None = None,
    cancel_token: Any = None,
) -> dict[str, Any] | None:
    """
    Run img2img stage for image cleanup/refinement.

    Args:
        input_image_path: Path to input image
        prompt: Text prompt
        config: img2img configuration
        output_dir: Output directory
        image_name: Base name for output image

    Returns:
        Generated image metadata or None if failed
    """
    try:
        self._ensure_not_cancelled(cancel_token, "img2img stage start")
        # Ensure output directory exists
        output_dir.mkdir(parents=True, exist_ok=True)

        # Frozen edits load and hash each snapshot once; the same verified bytes reach the wire.
        from src.pipeline.image_edit_inputs import KEY as IMAGE_EDIT_INPUTS
        from src.pipeline.image_edit_inputs import verified_inputs as verified_edit_inputs
        from src.pipeline.image_edit_inputs import verified_outpaint

        frozen_edit = frozen_outpaint = None
        if IMAGE_EDIT_INPUTS in config:
            frozen_edit = verified_edit_inputs(config, input_image_path)
            frozen_outpaint = verified_outpaint(config)
        input_image_b64 = (
            base64.b64encode(frozen_edit[0]).decode("ascii")
            if frozen_edit is not None
            else self._load_image_base64(
                input_image_path,
                **({"upright": True} if "apply_exif_orientation" in config else {}),
            )
        )
        if not input_image_b64:
            logger.error(f"Failed to load input image: {input_image_path}")
            self._note_no_output("img2img", "the input image could not be loaded")
            return None

        # Runtime admission, as every other WebUI stage has it (CODE-HEALTH (e)): img2img is often the first stage
        # of a reprocess, photo-optimize or Klein-edit job, so nothing else has admitted the runtime yet. The
        # workload launch policy is deliberately not applied: it has no img2img profile, and a profile restart
        # needs GPU qualification. Admission itself still recovers a poisoned runtime or refuses the stage.
        pressure_assessment, runtime_admission = self._admit_stage(
            "img2img",
            width=int(config.get("width", 512) or 512),
            height=int(config.get("height", 512) or 512),
            batch_size=int(config.get("batch_size", 1) or 1),
            steps=int(config.get("steps", 15) or 15),
            launch_policy=False,
        )

        # Set model and VAE if specified
        model_name = config.get("model")
        vae_name = config.get("vae")
        additional_modules = config.get("additional_modules")
        if model_name or vae_name or additional_modules:
            self._ensure_model_and_vae(model_name, vae_name, additional_modules)

        self._ensure_hypernetwork(
            config.get("hypernetwork"),
            config.get("hypernetwork_strength"),
        )
        adaptive_refinement = dict(config.get("adaptive_refinement") or {})

        # Build img2img payload
        # Combine negative prompt with optional adjustments
        base_negative = config.get("negative_prompt", "")
        neg_adjust = (config.get("negative_adjust") or "").strip()
        original_negative_prompt = (
            base_negative if not neg_adjust else f"{base_negative} {neg_adjust}".strip()
        )
        patch_application = apply_prompt_patch(
            prompt,
            original_negative_prompt,
            self._extract_prompt_patch_payload(adaptive_refinement),
        )
        patched_prompt = patch_application.positive.patched
        patched_negative_prompt = patch_application.negative.patched

        # Optionally apply global negative safety terms based on stage flag
        apply_global = img2img_global_negative_switch(full_config or config)
        global_terms, _ = self._global_prompt_terms(full_config or config, "global_negative_prompt")
        _, enhanced_negative, global_applied, global_terms = self._merge_stage_negative(
            patched_negative_prompt, apply_global, global_terms
        )
        if global_applied:
            try:
                logger.debug(
                    "dY>нЛ,? Applied global NSFW prevention (img2img stage) - Enhanced: '%s'",
                    (enhanced_negative[:100] + "...")
                    if len(enhanced_negative) > 100
                    else enhanced_negative,
                )
            except Exception:
                logger.warning(
                    "Could not log the global negative terms for job %s",
                    self._current_job_id,
                    exc_info=True,
                )

        sampler_config = self._parse_sampler_config(config)

        payload = {
            "init_images": [input_image_b64],
            "prompt": patched_prompt,
            "negative_prompt": enhanced_negative,
            "steps": config.get("steps", 15),
            "cfg_scale": config.get("cfg_scale", 7.0),
            "denoising_strength": config.get("denoising_strength", 0.3),
            "width": config.get("width", 512),
            "height": config.get("height", 512),
            "seed": config.get("seed", -1),
            "clip_skip": config.get("clip_skip", 2),
            "batch_size": 1,
            "n_iter": 1,
        }
        payload.update(_variation(config))

        mask_image_path = config.get("mask_image_path") or config.get("mask_path")
        if mask_image_path:
            mask_image_b64 = (
                base64.b64encode(frozen_edit[1]).decode("ascii")
                if frozen_edit is not None
                else self._load_image_base64(Path(str(mask_image_path)))
            )
            if not mask_image_b64:
                logger.error(f"Failed to load mask image: {mask_image_path}")
                self._note_no_output("img2img", "the mask image could not be loaded")
                return None
            payload["mask"] = mask_image_b64
            payload["mask_blur"] = int(config.get("mask_blur", 4))
            payload["inpaint_full_res"] = bool(config.get("inpaint_full_res", True))
            payload["inpaint_full_res_padding"] = int(config.get("inpaint_full_res_padding", 32))
            payload["inpainting_fill"] = int(config.get("inpainting_fill", 1))
            payload["inpainting_mask_invert"] = (
                1 if config.get("inpainting_mask_invert", False) else 0
            )

        payload.update(
            sampler_config,
            **{k: float(config[k]) for k in ("distilled_cfg_scale",) if config.get(k) is not None},
        )  # a locked shift (Z-Image Turbo 9.0)

        # Apply aesthetic adjustments AFTER global negative safety terms so they layer on top
        prompt_after, negative_after = self._apply_aesthetic_to_payload(
            payload, full_config or {"aesthetic": {}}
        )
        payload["prompt"] = prompt_after
        payload["negative_prompt"] = negative_after
        prompt_optimizer_result, prompt_optimizer_config, prompt_optimizer_analysis = (
            self._run_prompt_optimizer(
                positive_prompt=payload.get("prompt", ""),
                negative_prompt=payload.get("negative_prompt", ""),
                config=full_config or config,
                stage_name="img2img",
            )
        )
        payload["prompt"] = prompt_optimizer_result.positive.optimized_prompt
        payload["negative_prompt"] = prompt_optimizer_result.negative.optimized_prompt
        payload, prompt_optimizer_analysis = self._apply_prompt_stage_policy(
            stage_name="img2img",
            current_config=payload,
            source_config=dict(config or {}),
            prompt_optimizer_analysis=prompt_optimizer_analysis,
        )
        try:
            logger.debug(
                "[executor/img2img] final negative prompt (with%s global + aesthetic): '%s'",
                "" if apply_global else "out",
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

        # Log key parameters at INFO to correlate with WebUI progress
        try:
            logger.info(
                "img2img params => steps=%s, denoise=%s, sampler=%s, scheduler=%s",
                payload.get("steps"),
                payload.get("denoising_strength"),
                payload.get("sampler_name"),
                payload.get("scheduler"),
            )
        except Exception:
            logger.warning(
                "Could not log the request parameters for job %s",
                self._current_job_id,
                exc_info=True,
            )

        # Execute img2img through the shared progress/cancellation authority.
        response = self._generate_images_with_progress(
            "img2img",
            payload,
            poll_interval=0.5,
            stage_label="img2img",
            cancel_token=cancel_token,
        )
        # Cancellation wins even if the request returned successfully after
        # the interrupt and before artifact promotion.
        self._ensure_not_cancelled(cancel_token, "img2img post-call")
        if not response or "images" not in response or not response["images"]:
            logger.error("img2img request failed or returned no images")
            self._note_no_output("img2img", empty_response_reason(response))
            return None

        # Outpainting: restore the protected original at the one finalization boundary, or publish nothing.
        outpaint_evidence = None
        if frozen_outpaint is not None:
            from src.pipeline.outpaint_canvas import preserve_original

            try:
                preserved, outpaint_evidence = preserve_original(
                    response["images"][0], frozen_outpaint.original_bytes, frozen_outpaint.record
                )
            except ValueError as exc:
                logger.error(f"Outpaint finalization refused; no artifact was published: {exc}")
                return None
            outpaint_evidence["original_path"] = frozen_outpaint.original_path
            response["images"][0] = base64.b64encode(preserved).decode("ascii")

        # Save image
        image_path = unique_image_path(output_dir, image_name)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        gen_info = self._extract_generation_info(response)
        metadata = {
            "name": image_name,
            "stage": "img2img",
            "timestamp": timestamp,
            "source_image_path": str(input_image_path),
            "mask_image_path": str(mask_image_path) if mask_image_path else None,
            "original_prompt": prompt,
            "final_prompt": payload.get("prompt", patched_prompt),
            "original_negative_prompt": original_negative_prompt,
            "final_negative_prompt": payload.get("negative_prompt", ""),
            "global_negative_applied": global_applied,
            "global_negative_terms": global_terms if global_applied else "",
            "seed": payload.get("seed", -1),
            "subseed": payload.get("subseed", -1),
            "subseed_strength": payload.get("subseed_strength", 0.0),
            "input_image": str(input_image_path),
            "config": self._clean_metadata_payload(payload),
            "path": str(image_path),
            "seeds": self._build_seed_metadata(payload, gen_info),  # D-MANIFEST-001
            "prompt_optimization": build_prompt_optimization_record(prompt_optimizer_result),
            "prompt_optimizer_analysis": build_prompt_optimizer_analysis_record(
                prompt_optimizer_analysis
            ),
            "prompt_optimizer_v3": build_prompt_optimizer_v3_record(
                prompt_optimizer_result,
                prompt_optimizer_analysis,
            ),
            # Legacy fields for backward compatibility
            "requested_seed": payload.get("seed", -1),
            "actual_seed": gen_info.get("seed"),
            "actual_subseed": gen_info.get("subseed"),
            "all_seeds": gen_info.get("all_seeds"),
            "requested_subseed": payload.get("subseed", -1),
            "all_subseeds": gen_info.get("all_subseeds"),
        }
        # The checkpoint and VAE this stage ran with travel in the manifest like the adetailer and upscale stages'
        # do, so a later re-work of this image starts from the same checkpoint instead of "Unknown".
        if model_name:
            metadata["model"] = model_name
        if vae_name:
            metadata["vae"] = vae_name
        metadata["pressure_assessment"] = pressure_assessment
        metadata["runtime_admission"] = runtime_admission
        if str(runtime_admission.get("status") or "healthy") != "healthy":
            attach_runtime_warning(
                metadata,
                {
                    "type": "runtime_admission",
                    "status": runtime_admission.get("status"),
                    "reasons": list(runtime_admission.get("reasons") or []),
                },
            )
        if outpaint_evidence is not None:
            metadata["outpaint"] = outpaint_evidence
        if adaptive_refinement:
            metadata["adaptive_refinement"] = self._attach_prompt_patch_provenance(
                adaptive_refinement,
                stage_name="img2img",
                original_positive=prompt,
                original_negative=original_negative_prompt,
                final_positive=payload.get("prompt", patched_prompt),
                final_negative=payload.get("negative_prompt", enhanced_negative),
            )
        run_dir = self._resolve_run_dir(output_dir)
        writer = self._artifact_writer()
        response_images = response.get("images") if isinstance(response, dict) else None
        image_b64 = (
            response_images[0] if isinstance(response_images, list) and response_images else None
        )
        if image_b64 is None:
            logger.error("img2img returned no image payload to save")
            self._note_no_output("img2img", "the backend returned no image to save")
            return None
        actual_path = writer.save(
            image_b64, image_path, stage="img2img", run_dir=run_dir, manifest=metadata
        )
        if isinstance(response_images, list):
            response_images[0] = None
        if isinstance(response, dict):
            response["images"] = []
        if actual_path:
            # Use actual stem from saved path (includes _copy suffix if collision)
            metadata = writer.record(
                metadata,
                stage="img2img",
                primary_path=actual_path,
                manifest_path=Path(output_dir) / "manifests" / f"{actual_path.stem}.json",
                input_image_path=input_image_path,
                prompt_optimizer_result=prompt_optimizer_result,
                prompt_optimizer_config=prompt_optimizer_config,
                prompt_optimizer_analysis=prompt_optimizer_analysis,
            )

            logger.info(f"img2img completed: {image_path.name}")
            return metadata
        else:
            logger.error(f"Failed to save img2img image: {image_path}")
            self._note_no_output(
                "img2img", "the returned image could not be saved to the output folder"
            )
            return None

    except CancellationError:
        raise
    except (PipelineStageError, WebUIRuntimeIdentityMismatch):
        raise
    except Exception as e:
        logger.error(f"img2img stage failed: {e}")
        self._note_no_output("img2img", f"stage failed: {exception_reason(e)}")
        return None
