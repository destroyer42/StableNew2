"""The ADetailer pass of ``Pipeline`` and its stage wrapper."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image

from src.api.forge_localized_route import wait_for_localized_route
from src.api.types import GenerateError, GenerateErrorCode
from src.api.webui_runtime_identity import WebUIRuntimeIdentityMismatch
from src.config import app_config
from src.controller.runtime_state import CancellationError
from src.pipeline import adetailer_character_lora as face_lora
from src.pipeline import eye_repair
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
from src.pipeline.stages.adetailer_request import (
    InputImage,
    ModelChoice,
    PassArguments,
    PassPrompts,
    build_pass_arguments,
    build_payload,
    coerce_dimension,
    log_request,
    log_request_failure,
    resolve_prompts,
)
from src.prompting.prompt_optimizer_registry import (
    build_prompt_optimization_record,
    build_prompt_optimizer_analysis_record,
    build_prompt_optimizer_v3_record,
)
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


@dataclass(frozen=True)
class _FinishedRun:
    """One answered request with everything its record needs."""

    input_image_path: Path
    run_dir: Path
    prompt: str
    choice: ModelChoice
    prompts: PassPrompts
    passes: PassArguments
    mode: str
    payload: dict[str, Any]
    pressure_assessment: Any
    runtime_admission: dict[str, Any]
    entry_drift_warning: Any
    stage_duration_ms: int


def _choose_models(self: Pipeline, config: dict[str, Any], performance: Any) -> ModelChoice:
    """Read the checkpoint, VAE and pinning mode, and note them on the performance record."""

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
    return ModelChoice(
        requested_model=requested_model,
        requested_vae=requested_vae,
        request_local_pinning=use_request_local_pinning,
        legacy_safe_payload=legacy_safe_payload,
    )


def _load_input(
    self: Pipeline, input_image_path: Path, config: dict[str, Any]
) -> InputImage | None:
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

    return InputImage(
        encoded=init_image,
        width=actual_width or coerce_dimension(config.get("width"), 512),
        height=actual_height or coerce_dimension(config.get("height"), 512),
    )


def _admit_and_prepare_models(
    self: Pipeline, config: dict[str, Any], image: InputImage, choice: ModelChoice
) -> tuple[Any, dict[str, Any]]:
    """Admit the stage, then switch model and VAE unless the request pins them itself."""

    enabled_passes = int(bool(config.get("enable_face_pass", True))) + int(
        bool(config.get("enable_hands_pass", config.get("ad_hands_enabled", False)))
    )
    pressure_assessment, runtime_admission = self._admit_stage(
        "adetailer",
        width=image.width,
        height=image.height,
        batch_size=1,
        steps=int(config.get("adetailer_steps", config.get("steps", 14)) or 14),
        requested_model=choice.requested_model,
        enabled_passes=max(enabled_passes, 1),
    )

    if choice.request_local_pinning:
        logger.info("[adetailer/model-context] using request-local model/VAE pinning path")
    else:
        logger.info("[adetailer/model-context] using global model/VAE switch path")
        self._ensure_model_and_vae(choice.requested_model, choice.requested_vae)
    return pressure_assessment, runtime_admission


def _passes_rejected(passes: PassArguments) -> bool:
    rejected = {
        label: schema_issues(pass_args)
        for label, pass_args in passes.requested
        if schema_issues(pass_args)
    }
    if rejected:
        # The extension drops a pass whose arguments fail its schema without any error, so a requested pass would
        # silently not run (and a lone pass would leave a plain img2img). Fail closed instead of dispatching.
        logger.error(
            "[adetailer/contract] refusing to dispatch: requested pass argument(s) rejected by the pinned ADetailer-Neo schema: %s",
            json.dumps(rejected, sort_keys=True),
        )
        return True
    return False


def _no_pass_result(
    input_image_path: Path, passes: PassArguments, performance: Any
) -> dict[str, Any]:
    # With no pass requested the extension is a no-op, but WebUI would still run the stage's img2img over the
    # whole image. Send nothing and pass the input through unchanged.
    reason = "face and hand passes are both off"
    if performance is not None:
        performance.passthrough = True
    logger.info("[adetailer/no-pass] %s; no request sent, input passes through unchanged", reason)
    return {
        "name": Path(input_image_path).stem,
        "stage": "adetailer",
        "skipped": True,
        "skip_reason": reason,
        "input_image": str(input_image_path),
        "path": str(input_image_path),
        "adetailer_effectiveness": build_effectiveness(
            face_args=passes.face,
            hand_args=passes.hands,
            request_completed=False,
            input_image=input_image_path,
            output_image=None,
            dispatched=False,
            skipped_reason=reason,
        ),
    }


def _resolve_mode(config: dict[str, Any], passes: PassArguments, performance: Any) -> str:
    # An absent mode is a job compiled before localized-only existed: it keeps the whole-image request below.
    try:
        adetailer_mode = execution_mode(config)
    except LocalizedRefinementError as exc:
        raise _adetailer_refusal(str(exc)) from exc
    if performance is not None:
        performance.mode = adetailer_mode
    if adetailer_mode == LOCALIZED_ONLY:
        refusals = localized_refusals(passes.requested)
        if refusals:
            raise _adetailer_refusal("; ".join(refusals))
    return adetailer_mode


def _localized_request(
    input_image_path: Path, passes: PassArguments, payload: dict[str, Any]
) -> tuple[Image.Image, dict[str, Any]]:
    # No whole-image img2img: the companion runs only the requested passes' masked inpaints and returns the
    # masks it used. The request keeps this stage's prompt, sampler and request-local pinning fields.
    with Image.open(input_image_path) as source_image:
        original = source_image.convert("RGB")
    return original, build_request(
        original=original,
        passes=passes.requested,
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


def _send_request(self: Pipeline, payload: dict[str, Any], cancel_token: Any) -> Any:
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
    return self._generate_images_with_progress(
        "adetailer",
        payload,
        poll_interval=0.5,
        progress_callback=on_adetailer_progress,
        stage_label="adetailer",
        cancel_token=cancel_token,
    )


def _verify_localized(
    original: Image.Image, response: Any, passes: PassArguments, performance: Any
) -> LocalizedOutcome:
    """Prove the companion's answer and composite it; raise when it cannot be proven."""

    info = response.get("info") if isinstance(response, dict) else None
    evidence = info.get("stablenew_localized") if isinstance(info, dict) else None
    if isinstance(evidence, dict):
        # The client carries the refined image as ``images[0]`` and the rest of the evidence under ``info``.
        returned = (response or {}).get("images") or []
        evidence = {**evidence, "image": returned[0] if returned else None}
    try:
        outcome = verify_and_composite(
            original=original,
            response=evidence,
            passes=passes.requested,
        )
    except LocalizedRefinementError as exc:
        raise _adetailer_refusal(
            f"localized refinement could not be verified, so nothing was published: {exc}"
        ) from exc
    if performance is not None:
        evidence = outcome.record
        performance.passes = adetailer_passes(
            face=passes.face, hands=passes.hands, verified=evidence
        )
        performance.mask_count = evidence["effective_mask_count"]
        performance.passthrough = outcome.image is None
    return outcome


def _localized_passthrough(
    input_image_path: Path,
    passes: PassArguments,
    prompts: PassPrompts,
    outcome: LocalizedOutcome,
) -> dict[str, Any]:
    # No eligible mask (or nothing sampled): the input is the result, byte for byte.
    reason = (
        "no eligible face or hand mask"
        if outcome.record["zero_mask_passthrough"]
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
        EXECUTION_MODE_KEY: LOCALIZED_ONLY,
        "adetailer_localized": outcome.record,
        "adetailer_effectiveness": build_effectiveness(
            face_args=passes.face,
            hand_args=passes.hands,
            request_completed=True,
            input_image=input_image_path,
            output_image=input_image_path,
            adaptive_refinement=prompts.adaptive_refinement or None,
            skipped_reason=reason,
        ),
    }


def _stage_metadata(
    self: Pipeline,
    run: _FinishedRun,
    gen_info: dict[str, Any],
    final_image_name: str,
    image_path: Path,
    outcome: LocalizedOutcome | None,
) -> dict[str, Any]:
    prompts, config, payload = run.prompts, run.prompts.config, run.payload
    # Extract stage history from input image
    stage_history = extract_stage_history(run.input_image_path)

    # Query WebUI for ACTUAL current model and VAE
    model_name = (
        run.choice.requested_model
        or config.get("model")
        or config.get("sd_model_checkpoint")
        or self.client.get_current_model()
        or "Unknown"
    )
    vae_name = (
        run.choice.requested_vae
        or config.get("vae")
        or self.client.get_current_vae()
        or "Automatic"
    )
    logger.info("[manifest/adetailer] model=%s vae=%s", model_name, vae_name)

    metadata = {
        "name": final_image_name,
        "stage": "adetailer",
        "timestamp": datetime.now().strftime("%Y%m%d_%H%M%S"),
        "original_prompt": run.prompt,
        "final_prompt": payload.get("prompt", run.prompt),
        "original_negative_prompt": prompts.base_negative,
        "final_negative_prompt": prompts.negative,
        "global_negative_applied": False,  # ADetailer uses its own prompts
        "global_negative_terms": "",  # Always empty for ADetailer per design
        "input_image": str(run.input_image_path),
        "config": self._clean_metadata_payload(payload),
        "path": str(image_path),
        "prompt_optimization": build_prompt_optimization_record(prompts.optimizer_result),
        "prompt_optimizer_analysis": build_prompt_optimizer_analysis_record(
            prompts.optimizer_analysis
        ),
        "prompt_optimizer_v3": build_prompt_optimizer_v3_record(
            prompts.optimizer_result,
            prompts.optimizer_analysis,
        ),
        # PR-PIPE-001: Enhanced metadata fields
        "job_id": getattr(self, "_current_job_id", None),
        "run_id": run.run_dir.name,  # PR-METADATA-001: Cross-reference to run_metadata.json
        "model": model_name,
        "vae": vae_name,
        "seeds": self._build_seed_metadata(config, gen_info),  # D-MANIFEST-001
        "stage_duration_ms": run.stage_duration_ms,
        "pressure_assessment": run.pressure_assessment,
        "runtime_admission": run.runtime_admission,
        # Accumulated stage history from input image
        "stage_history": stage_history,
        # Legacy fields for backward compatibility
        "requested_seed": payload.get("seed", -1),
        "actual_seed": gen_info.get("seed"),
        "actual_subseed": gen_info.get("subseed"),
        EXECUTION_MODE_KEY: run.mode,
    }
    if outcome is not None:
        metadata["adetailer_localized"] = outcome.record
    attach_runtime_warning(
        metadata,
        {
            "type": "runtime_admission",
            "status": run.runtime_admission.get("status"),
            "reasons": list(run.runtime_admission.get("reasons") or []),
        }
        if str(run.runtime_admission.get("status") or "healthy") != "healthy"
        else None,
    )
    attach_runtime_warning(metadata, run.entry_drift_warning)
    attach_runtime_warning(
        metadata,
        self._check_model_drift(
            stage_name="adetailer",
            requested_model=run.choice.requested_model,
            when="exit",
        ),
    )
    if prompts.adaptive_refinement:
        metadata["adaptive_refinement"] = self._attach_prompt_patch_provenance(
            prompts.adaptive_refinement,
            stage_name="adetailer",
            original_positive=prompts.original_positive,
            original_negative=prompts.original_negative,
            final_positive=prompts.positive,
            final_negative=prompts.negative,
        )
    return metadata


def _save_result(
    self: Pipeline,
    run: _FinishedRun,
    response: Any,
    metadata: dict[str, Any],
    image_name: str,
    image_path: Path,
    original: Image.Image | None,
    outcome: LocalizedOutcome | None,
) -> dict[str, Any] | None:
    """Write the image, prove a localized one on the file itself, then record it."""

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
        image_b64, image_path, stage="adetailer", run_dir=run.run_dir, manifest=metadata
    )
    if isinstance(response_images, list):
        response_images[0] = None
    if isinstance(response, dict):
        response["images"] = []
    if actual_path and outcome is not None and original is not None:
        # Finalization proof on the file itself; a file that fails it is removed, never published.
        try:
            with Image.open(actual_path) as written:
                verify_published(original=original, published=written, outcome=outcome)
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
                face_args=run.passes.face,
                hand_args=run.passes.hands,
                request_completed=True,
                input_image=run.input_image_path,
                output_image=actual_path,
                infotexts=response_infotexts(response),
                adaptive_refinement=run.prompts.adaptive_refinement or None,
            )
        except Exception as exc:  # noqa: BLE001 - evidence must never fail a completed stage
            logger.warning("[adetailer/effectiveness] evidence unavailable: %s", exc)
        # Use actual image stem (includes _copy suffix if collision occurred)
        metadata = writer.record(
            metadata,
            stage="adetailer",
            primary_path=actual_path,
            manifest_path=Path(run.run_dir) / "manifests" / f"{actual_path.stem}.json",
            input_image_path=run.input_image_path,
            prompt_optimizer_result=run.prompts.optimizer_result,
            prompt_optimizer_config=run.prompts.optimizer_config,
            prompt_optimizer_analysis=run.prompts.optimizer_analysis,
        )

        logger.info(f"adetailer completed: {image_name}")
        return metadata

    return None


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
    performance = self._image_performance.active
    choice = _choose_models(self, config, performance)

    logger.info(f"Starting ADetailer for: {input_image_path.name}")
    image = _load_input(self, input_image_path, config)
    if image is None:
        return None
    pressure_assessment, runtime_admission = _admit_and_prepare_models(self, config, image, choice)

    prompts = resolve_prompts(self, config, prompt, negative_prompt)
    passes = build_pass_arguments(prompts, choice, image.width, image.height)
    if performance is not None:
        performance.passes = adetailer_passes(face=passes.face, hands=passes.hands, verified=None)
    if passes.eyes:
        raise _adetailer_refusal(f"{eye_repair.NOT_COMFY}.")
    if _passes_rejected(passes):
        return None
    if not passes.requested:
        return _no_pass_result(input_image_path, passes, performance)
    mode = _resolve_mode(prompts.config, passes, performance)

    payload = build_payload(prompts, passes, choice, image)
    entry_drift_warning = self._check_model_drift(
        stage_name="adetailer",
        requested_model=choice.requested_model,
        when="entry",
    )
    identity = log_request(self, payload, passes, choice, image)
    localized_original: Image.Image | None = None
    if mode == LOCALIZED_ONLY:
        localized_original, payload = _localized_request(input_image_path, passes, payload)
        missing = wait_for_localized_route(
            self.client,
            lambda: self._ensure_not_cancelled(cancel_token, "adetailer add-on wait"),
        )
        if missing:
            raise _adetailer_refusal(missing)

    stage_start = time.monotonic()
    try:
        response = _send_request(self, payload, cancel_token)
    except Exception:
        log_request_failure(self, identity, passes, choice, image)
        raise
    stage_duration_ms = int((time.monotonic() - stage_start) * 1000)

    # Check for cancellation before response verification or publication.
    self._ensure_not_cancelled(cancel_token, "adetailer post-call")
    self._image_performance.begin_finalization()
    gen_info = self._extract_generation_info(response) if response else {}

    localized_outcome: LocalizedOutcome | None = None
    if localized_original is not None:
        localized_outcome = _verify_localized(localized_original, response, passes, performance)
        if localized_outcome.image is None:
            return _localized_passthrough(input_image_path, passes, prompts, localized_outcome)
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
    run = _FinishedRun(
        input_image_path=input_image_path,
        run_dir=run_dir,
        prompt=prompt,
        choice=choice,
        prompts=prompts,
        passes=passes,
        mode=mode,
        payload=payload,
        pressure_assessment=pressure_assessment,
        runtime_admission=runtime_admission,
        entry_drift_warning=entry_drift_warning,
        stage_duration_ms=stage_duration_ms,
    )
    metadata = _stage_metadata(self, run, gen_info, final_image_name, image_path, localized_outcome)
    return _save_result(
        self,
        run,
        response,
        metadata,
        final_image_name,
        image_path,
        localized_original,
        localized_outcome,
    )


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
