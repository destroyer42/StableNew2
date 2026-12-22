"""Pipeline execution module"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image

from src.api.client import (
    PROGRESS_STALL_THRESHOLD_SEC,
    STALL_INTERRUPT_THRESHOLD_SEC,
    WebUIPayloadValidationError,
)
from src.api.types import GenerateError, GenerateErrorCode
from src.api.webui_process_manager import get_global_webui_process_manager
from src.api.webui_runtime_identity import WebUIRuntimeIdentityMismatch
from src.config import app_config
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
from src.pipeline.backend_setting_evidence import setting_values
from src.pipeline.generation_dispatcher import (
    EXTERNAL_WEBUI_STALL_ACTION_REQUIRED,  # noqa: F401 - imported from here by the stall tests
    DispatchPorts,
    GenerationDispatcher,
    StallLimits,
)
from src.pipeline.global_prompt_policy import (
    FROZEN_POLICY_SOURCE,
    LEGACY_POLICY_SOURCE,
    has_frozen_global_prompt_policy,
)
from src.pipeline.image_performance import (
    ImagePerformanceTrace,
    adetailer_passes,
    trace_image_stage,
)
from src.pipeline.model_synchronizer import (
    A1111ModelSynchronizer,
    ModelSynchronizationError,
    ModelSynchronizationResult,
    normalize_model_name,
    operator_model_title,
)
from src.pipeline.no_output_reason import empty_response_reason, exception_reason, operator_reason
from src.pipeline.runtime_admission import (
    PipelineStageError,
    RuntimeAdmission,
    attach_runtime_warning,
)
from src.pipeline.stage_artifact_writer import (
    StageArtifactWriter,
    attach_manifest_artifact,
    build_image_metadata_payload,
    extract_stage_history,
    image_metadata_builder,
    unique_image_path,
    write_manifest_file,
)
from src.pipeline.stages.img2img import run_img2img_stage as _run_img2img_stage
from src.pipeline.stages.svd_native import run_svd_native_stage as _run_svd_native_stage
from src.pipeline.stages.txt2img import run_txt2img_stage as _run_txt2img_stage
from src.pipeline.stages.upscale import run_upscale_stage as _run_upscale_stage
from src.prompting.contracts import PromptOptimizerAnalysisBundle
from src.prompting.prompt_optimizer_config import PromptOptimizerConfig
from src.prompting.prompt_optimizer_orchestrator import PromptOptimizerOrchestrator
from src.prompting.prompt_optimizer_registry import (
    build_prompt_optimization_record,
    build_prompt_optimizer_analysis_record,
    build_prompt_optimizer_v3_record,
)
from src.prompting.prompt_optimizer_service import PromptOptimizerService
from src.prompting.prompt_splitter import split_prompt_chunks
from src.prompting.prompt_types import PromptOptimizationPairResult
from src.prompting.stage_policy_engine import StagePolicyEngine
from src.refinement.prompt_patcher import apply_prompt_patch
from src.utils.atomic_io import atomic_write_json
from src.utils.embedding_prompt_utils import (
    is_invocable_embedding_name,
    render_embedding_invocation,
    textual_inversion_report,
)
from src.utils.process_inspector_v2 import collect_gpu_snapshot, collect_process_risk_snapshot
from src.utils.webui_resource_names import canonicalize_vae_lookup_key, normalize_vae_config_value

from ..api import SDWebUIClient
from ..controller.runtime_state import CancellationError
from ..utils import (
    ConfigManager,
    StructuredLogger,
    load_image_to_base64,
    merge_global_negative,
    save_image_from_base64,
)
from ..utils.negative_helpers_v2 import merge_global_positive

if TYPE_CHECKING:
    from src.services.diagnostics_service_v2 import DiagnosticsServiceV2


@lru_cache(maxsize=128)
def _cached_image_base64(path_str: str, upright: bool = False) -> str | None:
    """LRU cache for recently loaded images to cut down disk reads."""
    return load_image_to_base64(Path(path_str), upright=upright)


logger = logging.getLogger(__name__)

_RECOVERY_TIMEOUT_KEYWORDS = ("read timed out", "readtimeout", "timeout", "timed out")
_NONRECOVERABLE_HTTP_500_MARKERS = (
    "nansexception",
    "tensor with nans",
    "cuda out of memory",
    "out of memory",
    "outofmemoryerror",
    "not enough precision to represent the picture",
    "does not support half type",
)


def _capture_webui_tail() -> dict[str, Any] | None:
    manager = get_global_webui_process_manager()
    if manager is None:
        return None
    return manager.get_recent_output_tail()


def _extract_http_500_application_signature(summary: Mapping[str, Any] | None) -> str:
    if not isinstance(summary, Mapping):
        return ""
    response_snippet = summary.get("response_snippet")
    if not isinstance(response_snippet, str) or not response_snippet.strip():
        return ""
    parsed: Any
    try:
        parsed = json.loads(response_snippet)
    except Exception:
        return ""
    if not isinstance(parsed, dict):
        return ""
    parts = [
        str(parsed.get("error") or "").strip(),
        str(parsed.get("errors") or "").strip(),
        str(parsed.get("detail") or "").strip(),
        str(parsed.get("body") or "").strip(),
    ]
    signature = " | ".join(part for part in parts if part)
    return signature.lower()


_MAX_IMAGE_DIMENSION = 4096
_MAX_STAGE_STEPS = 150

# PR-HARDEN-007: Post-recovery health probe uses a longer timeout to allow
# model loading to complete (~12-20s on observed hardware) before declaring failure.
POST_RECOVERY_HEALTH_CHECK_TIMEOUT_SEC = 30.0
POST_RECOVERY_GRACE_WINDOW_SEC = 120.0

# Per-stage sampling/no-progress hard-stall overrides. ADetailer extension work
# after nominal sampling completion is bounded by the client's transport timeout.
STALL_INTERRUPT_THRESHOLD_BY_STAGE: dict[str, float] = {
    "adetailer": 45.0,
}
# For ordinary stages, if WebUI reports completion but the request never returns,
# treat that as a separate end-of-request stall and interrupt sooner.
POST_PROGRESS_RESPONSE_STALL_THRESHOLD_SEC = 20.0
POST_INTERRUPT_STALL_GRACE_SEC = 30.0

_ALLOWED_TEXT_CONTROL_CODES = {9, 10}


def _strip_control_chars(value: str) -> str:
    return "".join(ch for ch in value if ord(ch) >= 32 or ord(ch) in _ALLOWED_TEXT_CONTROL_CODES)


def _raise_payload_error(stage: str, message: str) -> None:
    raise WebUIPayloadValidationError(f"Stage {stage} payload invalid: {message}")


def _sanitize_text_field(payload: dict[str, Any], field: str) -> None:
    value = payload.get(field)
    if not isinstance(value, str):
        return
    sanitized = _strip_control_chars(value)
    if sanitized != value:
        payload[field] = sanitized


def _ensure_int_range(
    stage: str,
    payload: dict[str, Any],
    field: str,
    *,
    max_value: int,
) -> None:
    value = payload.get(field)
    if value is None:
        return
    if isinstance(value, bool):
        _raise_payload_error(stage, f"{field} must be a positive integer")
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        _raise_payload_error(stage, f"{field} must be numeric")
    if not numeric.is_integer():
        _raise_payload_error(stage, f"{field} must be an integer")
    integer = int(numeric)
    if integer <= 0 or integer > max_value:
        _raise_payload_error(stage, f"{field} must be between 1 and {max_value}")
    payload[field] = integer


def _ensure_cfg_scale(stage: str, payload: dict[str, Any]) -> None:
    value = payload.get("cfg_scale")
    if value is None:
        return
    try:
        cfg_value = float(value)
    except (TypeError, ValueError):
        _raise_payload_error(stage, "cfg_scale must be numeric")
    if not math.isfinite(cfg_value):
        _raise_payload_error(stage, "cfg_scale must be finite")
    payload["cfg_scale"] = cfg_value


def _validate_webui_payload(stage: str, payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        _raise_payload_error(stage, "payload must be a dictionary")
    sanitized = dict(payload)
    _sanitize_text_field(sanitized, "prompt")
    _sanitize_text_field(sanitized, "negative_prompt")
    _ensure_int_range(stage, sanitized, "width", max_value=_MAX_IMAGE_DIMENSION)
    _ensure_int_range(stage, sanitized, "height", max_value=_MAX_IMAGE_DIMENSION)
    _ensure_int_range(stage, sanitized, "steps", max_value=_MAX_STAGE_STEPS)
    _ensure_cfg_scale(stage, sanitized)
    try:
        json.dumps(sanitized, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise WebUIPayloadValidationError(
            f"Stage {stage} payload contains non-serializable values: {exc}"
        ) from exc
    return sanitized


_DIAGNOSTICS_SERVICE_INSTANCE: DiagnosticsServiceV2 | None = None


def _get_diagnostics_service() -> DiagnosticsServiceV2:
    global _DIAGNOSTICS_SERVICE_INSTANCE
    if _DIAGNOSTICS_SERVICE_INSTANCE is None:
        from src.services.diagnostics_service_v2 import DiagnosticsServiceV2

        _DIAGNOSTICS_SERVICE_INSTANCE = DiagnosticsServiceV2(Path("reports") / "diagnostics")
    return _DIAGNOSTICS_SERVICE_INSTANCE


class Pipeline:
    """Main pipeline orchestrator for txt2img → img2img → upscale → video"""

    def __init__(
        self,
        client: SDWebUIClient,
        structured_logger: StructuredLogger,
        status_callback: Callable[[dict[str, Any]], None] | None = None,
    ):
        """
        Initialize pipeline.

        Args:
            client: SD WebUI API client
            structured_logger: Structured logger instance
            status_callback: Optional callback for runtime status updates during execution
        """
        self.client = client
        self.logger = structured_logger
        self.config_manager = ConfigManager()  # For global negative prompt handling
        self.progress_controller = None
        self._status_callback = status_callback
        self._current_model: str | None = None
        self._model_synchronizer = A1111ModelSynchronizer(client)
        self._current_vae: str | None = None
        self._current_modules: tuple[str, ...] | None = None
        self._current_hypernetwork: str | None = None
        self._current_hn_strength: float | None = None
        self._webui_defaults_applied = False
        self._true_ready_gated = False  # Track if we've already waited for true-readiness
        self._last_adetailer_result: dict[str, Any] | None = None
        # PR-HARDEN-007: Track time of last successful recovery to extend post-recovery health probe
        self._last_recovery_time: float | None = None
        # PR-PIPE-001: Track current job ID for manifest linkage
        self._current_job_id: str | None = None
        self._current_njr_sha256: str | None = None
        #: NAME-INFO: the pack block the job's images carry (set by the runner).
        self._current_pack_block: dict[str, Any] | None = None
        # Images/records written without full provenance during the current run (audit B9); reset per run.
        self._provenance_incomplete: list[dict[str, Any]] = []
        # Stage tracking for runtime status
        self._current_stage_chain: list[str] = []
        self._current_stage_index: int = 0
        self._current_stage_start_time: datetime | None = None
        self._current_actual_seed: int | None = None
        # PR-PIPE-004: Progress polling infrastructure
        self._current_generation_progress: float = 0.0
        self._progress_lock = threading.Lock()
        self._image_performance = ImagePerformanceTrace()
        self._run_started_at_monotonic: float | None = None
        self._run_model_switch_count: int = 0
        self._run_vae_switch_count: int = 0
        # Operator-readable reason of the last verified checkpoint problem in this run (see take_model_sync_failure).
        self._model_sync_failure_message: str | None = None
        # The first concrete reason a stage of this run produced nothing (N11; see take_no_output_reason).
        self._no_output_reason: str | None = None
        self._stage_policy_engine = StagePolicyEngine()
        # Ports are read at call time, so a test that replaces the client or patches this module's
        # get_global_webui_process_manager / collect_* names is honoured (slice 5).
        self._runtime_admission = RuntimeAdmission(
            client=lambda: self.client,
            image_performance=lambda: self._image_performance,
            job_id=lambda: self._current_job_id,
            remaining_stages=lambda: self._remaining_stage_chain(),
            recover=lambda **kwargs: self._attempt_webui_recovery(**kwargs),
            process_manager=lambda: get_global_webui_process_manager(),
            gpu_snapshot=lambda: collect_gpu_snapshot(),
            process_risk=lambda: collect_process_risk_snapshot(),
        )
        self._generation_dispatcher = GenerationDispatcher(self._dispatch_ports())

    def _begin_run_metrics(self) -> None:
        """Reset per-run efficiency counters."""
        self._image_performance = ImagePerformanceTrace()
        self._run_started_at_monotonic = time.monotonic()
        self._run_model_switch_count = 0
        self._run_vae_switch_count = 0
        self._model_sync_failure_message = None
        self._no_output_reason = None

    def take_model_sync_failure(self) -> str | None:
        """Return (and clear) the operator-readable checkpoint-mismatch reason recorded during this run.

        A stage that cannot get the selected checkpoint loaded returns no output rather than raising, so the
        runner reads the specific reason here instead of reporting a generic "no images" failure.  ``None``
        when no verified checkpoint problem occurred (including backend-unreachable verification failures).
        """
        message, self._model_sync_failure_message = self._model_sync_failure_message, None
        return message

    def _note_no_output(self, stage: str, reason: str) -> None:
        """Remember why ``stage`` produced nothing. The first reason in a run is the cause; later ones follow from it."""

        if self._no_output_reason is None:
            self._no_output_reason = operator_reason(f"{stage}: {reason}")

    def take_no_output_reason(self) -> str | None:
        """Return (and clear) why this run produced no output: a verified checkpoint mismatch first, else the first
        reason a stage recorded. ``None`` when nothing was recorded."""

        model_sync = self.take_model_sync_failure()
        stage_reason, self._no_output_reason = self._no_output_reason, None
        return model_sync or stage_reason

    def _record_model_switch(self) -> None:
        self._run_model_switch_count += 1

    def _record_vae_switch(self) -> None:
        self._run_vae_switch_count += 1

    def get_run_efficiency_metrics(self, images_processed: int) -> dict[str, Any]:
        """Return a structured run-efficiency snapshot for logs/UI/history."""
        if self._run_started_at_monotonic is None:
            elapsed_seconds = 0.0
        else:
            elapsed_seconds = max(0.0, time.monotonic() - self._run_started_at_monotonic)
        images_per_minute = 0.0
        if elapsed_seconds > 0 and images_processed > 0:
            images_per_minute = (images_processed / elapsed_seconds) * 60.0
        return {
            "elapsed_seconds": round(elapsed_seconds, 3),
            "images_processed": int(images_processed),
            "images_per_minute": round(images_per_minute, 3),
            "model_switches": int(self._run_model_switch_count),
            "vae_switches": int(self._run_vae_switch_count),
        }

    def _run_prompt_optimizer(
        self,
        *,
        positive_prompt: str,
        negative_prompt: str,
        config: dict[str, Any] | None,
        stage_name: str,
    ) -> tuple[PromptOptimizationPairResult, PromptOptimizerConfig, PromptOptimizerAnalysisBundle]:
        config_payload = dict((config or {}).get("prompt_optimizer") or {})
        try:
            optimizer_config = PromptOptimizerConfig.from_dict(config_payload)
        except Exception as exc:
            logger.warning(
                "Prompt optimizer disabled due to invalid config for %s: %s", stage_name, exc
            )
            optimizer_config = PromptOptimizerConfig(enabled=False)
        service = PromptOptimizerService(optimizer_config)
        orchestrator = PromptOptimizerOrchestrator(service=service)
        enabled = service.should_optimize_for_pipeline(stage_name)
        positive_prompt = str(positive_prompt or "")
        negative_prompt = str(negative_prompt or "")
        positive_chunks = len(split_prompt_chunks(positive_prompt))
        negative_chunks = len(split_prompt_chunks(negative_prompt))
        if enabled:
            logger.info(
                "PROMPT OPTIMIZER ENABLED | pipeline=%s | positive_chunks=%d | negative_chunks=%d",
                stage_name,
                positive_chunks,
                negative_chunks,
            )
        else:
            logger.info(
                "PROMPT OPTIMIZER DISABLED | pipeline=%s | positive_chunks=%d | negative_chunks=%d",
                stage_name,
                positive_chunks,
                negative_chunks,
            )
        orchestrated = orchestrator.orchestrate(
            positive_prompt=positive_prompt,
            negative_prompt=negative_prompt,
            stage_name=stage_name,
            config=config,
        )
        result = orchestrated.optimization
        logger.info(
            "PROMPT OPTIMIZER RESULT | pipeline=%s | positive_changed=%s | negative_changed=%s | positive_len=%d->%d | negative_len=%d->%d",
            stage_name,
            result.positive.changed,
            result.negative.changed,
            len(result.positive.original_prompt),
            len(result.positive.optimized_prompt),
            len(result.negative.original_prompt),
            len(result.negative.optimized_prompt),
        )
        if optimizer_config.warn_on_large_chunk_count and (
            positive_chunks >= optimizer_config.large_chunk_warning_threshold
            or negative_chunks >= optimizer_config.large_chunk_warning_threshold
        ):
            logger.warning(
                "PROMPT OPTIMIZER CHUNK WARNING | pipeline=%s | positive_chunks=%d | negative_chunks=%d | threshold=%d",
                stage_name,
                positive_chunks,
                negative_chunks,
                optimizer_config.large_chunk_warning_threshold,
            )
        if optimizer_config.log_before_after:
            logger.debug("ORIGINAL POSITIVE: %s", result.positive.original_prompt)
            logger.debug("OPTIMIZED POSITIVE: %s", result.positive.optimized_prompt)
            logger.debug("ORIGINAL NEGATIVE: %s", result.negative.original_prompt)
            logger.debug("OPTIMIZED NEGATIVE: %s", result.negative.optimized_prompt)
        if optimizer_config.log_bucket_assignments:
            logger.debug(
                "PROMPT OPTIMIZER BUCKETS | pipeline=%s | positive=%s",
                stage_name,
                result.positive.buckets,
            )
            logger.debug(
                "PROMPT OPTIMIZER BUCKETS | pipeline=%s | negative=%s",
                stage_name,
                result.negative.buckets,
            )
            if result.positive.dropped_duplicates or result.negative.dropped_duplicates:
                logger.debug(
                    "PROMPT OPTIMIZER DROPPED | pipeline=%s | positive=%s | negative=%s",
                    stage_name,
                    result.positive.dropped_duplicates,
                    result.negative.dropped_duplicates,
                )
        return result, optimizer_config, orchestrated.analysis

    def _build_prompt_analysis(
        self,
        *,
        positive_prompt: str,
        negative_prompt: str,
        config: dict[str, Any] | None,
        stage_name: str,
    ) -> PromptOptimizerAnalysisBundle:
        config_payload = dict((config or {}).get("prompt_optimizer") or {})
        try:
            optimizer_config = PromptOptimizerConfig.from_dict(config_payload)
        except Exception:
            optimizer_config = PromptOptimizerConfig(enabled=False)
        service = PromptOptimizerService(optimizer_config)
        orchestrator = PromptOptimizerOrchestrator(service=service)
        return orchestrator.orchestrate(
            positive_prompt=str(positive_prompt or ""),
            negative_prompt=str(negative_prompt or ""),
            stage_name=stage_name,
            config=config,
        ).analysis

    def _apply_prompt_stage_policy(
        self,
        *,
        stage_name: str,
        current_config: dict[str, Any],
        source_config: dict[str, Any],
        prompt_optimizer_analysis: PromptOptimizerAnalysisBundle,
    ) -> tuple[dict[str, Any], PromptOptimizerAnalysisBundle]:
        application = self._stage_policy_engine.apply(
            stage_name=stage_name,
            current_config=current_config,
            source_config=source_config,
            prompt_context=prompt_optimizer_analysis.context,
            intent=prompt_optimizer_analysis.intent,
        )
        if application.bundle.applied_decisions:
            logger.info(
                "PROMPT STAGE POLICY APPLIED | stage=%s | settings=%s",
                stage_name,
                application.bundle.applied_settings,
            )
        elif application.bundle.recommended_decisions:
            logger.info(
                "PROMPT STAGE POLICY RECOMMENDATIONS | stage=%s | count=%d",
                stage_name,
                len(application.bundle.recommended_decisions),
            )
        updated_analysis = replace(
            prompt_optimizer_analysis,
            stage_policy=application.bundle,
            warnings=list(
                dict.fromkeys([*prompt_optimizer_analysis.warnings, *application.bundle.warnings])
            ),
        )
        return application.config, updated_analysis

    def _attach_manifest_artifact(
        self, *, metadata: dict[str, Any], **record: Any
    ) -> dict[str, Any]:
        return attach_manifest_artifact(
            metadata, job_id=getattr(self, "_current_job_id", None), **record
        )

    def _write_manifest_file(self, **manifest: Any) -> None:
        write_manifest_file(
            write_json=atomic_write_json,
            extra=getattr(self, "_current_phone_settings", None),
            **manifest,
        )

    def _artifact_writer(self) -> StageArtifactWriter:
        """The one save-the-picture-and-records path, bound to this run."""

        return StageArtifactWriter(
            save_image=save_image_from_base64,
            metadata_builder=self._build_image_metadata_builder,
            attach_artifact=self._attach_manifest_artifact,
            write_manifest=self._write_manifest_file,
        )

    @staticmethod
    def _extract_prompt_patch_payload(adaptive_refinement: dict[str, Any] | None) -> dict[str, Any]:
        if not isinstance(adaptive_refinement, dict):
            return {}
        decision_bundle = adaptive_refinement.get("decision_bundle")
        if not isinstance(decision_bundle, dict):
            return {}
        prompt_patch = decision_bundle.get("prompt_patch")
        if not isinstance(prompt_patch, dict):
            return {}
        return dict(prompt_patch)

    def _attach_prompt_patch_provenance(
        self,
        adaptive_refinement: dict[str, Any] | None,
        *,
        stage_name: str,
        original_positive: str,
        original_negative: str,
        final_positive: str,
        final_negative: str,
    ) -> dict[str, Any]:
        payload = dict(adaptive_refinement or {})
        patch_application = apply_prompt_patch(
            original_positive,
            original_negative,
            self._extract_prompt_patch_payload(payload),
        )
        prompt_provenance = patch_application.to_dict()
        prompt_provenance.update(
            {
                "stage_name": stage_name,
                "final_positive": str(final_positive or ""),
                "final_negative": str(final_negative or ""),
            }
        )
        payload["prompt_patch_provenance"] = prompt_provenance
        return payload

    def _clean_metadata_payload(self, payload: Any) -> Any:
        """Remove large binary blobs (e.g., base64 images) from metadata payloads."""
        if not isinstance(payload, dict):
            return payload

        excluded_keys = {
            "image",
            "images",
            "init_images",
            "input_image",
            "input_images",
            "mask",
            "image_cfg_scale",
        }
        cleaned: dict[str, Any] = {}
        for key, value in payload.items():
            if key in excluded_keys:
                continue
            cleaned[key] = value
        return cleaned

    def _build_image_metadata_payload(self, **image: Any) -> dict[str, Any]:
        return build_image_metadata_payload(
            job_id=getattr(self, "_current_job_id", None),
            njr_sha256=self._current_njr_sha256,
            pack_block=getattr(self, "_current_pack_block", None),
            **image,
        )

    def _resolve_run_dir(self, output_dir: Path) -> Path:
        stage_dirs = {"txt2img", "img2img", "adetailer", "upscaled", "upscale"}
        if output_dir.name in stage_dirs and output_dir.parent.exists():
            return output_dir.parent
        return output_dir

    def _build_image_metadata_builder(self, **image: Any):
        return image_metadata_builder(
            build_payload=self._build_image_metadata_payload,
            job_id=getattr(self, "_current_job_id", None),
            njr_sha256=self._current_njr_sha256,
            provenance_incomplete=self._provenance_incomplete,
            **image,
        )

    def _ensure_stage_prefix(self, image_name: str, stage: str) -> str:
        prefix = f"{stage}_"
        if image_name.startswith(prefix):
            return image_name
        if stage == "upscale" and image_name.startswith("upscaled_"):
            return image_name
        return f"{prefix}{image_name}"

    def _default_stage_image_name(self, *, stage: str, input_image_path: Path | None = None) -> str:
        if input_image_path is not None:
            stem = re.sub(r"\s+", "_", Path(input_image_path).stem.strip()) or stage
            stem = re.sub(r"[^A-Za-z0-9_-]", "_", stem)
            return self._ensure_stage_prefix(stem, stage)
        return stage

    def _merge_stage_negative(
        self, base_negative: str, apply_global: bool, global_terms: str
    ) -> tuple[str, str, bool, str]:
        """Compute original/final negative prompts plus metadata."""
        return merge_global_negative(
            base_negative, str(global_terms or "").strip() if apply_global else ""
        )

    def _merge_stage_positive(
        self, base_positive: str, apply_global: bool, global_terms: str
    ) -> tuple[str, str, bool, str]:
        """Compute original/final positive prompts plus metadata."""
        return merge_global_positive(
            base_positive, str(global_terms or "").strip() if apply_global else ""
        )

    def _global_prompt_terms(self, config: Mapping[str, Any], key: str) -> tuple[str, str]:
        """Read frozen NJR terms, with an explicit compatibility fallback."""

        if has_frozen_global_prompt_policy(config):
            return str(config.get(key) or "").strip(), FROZEN_POLICY_SOURCE
        if key == "global_positive_prompt":
            return self.config_manager.get_global_positive_prompt().strip(), LEGACY_POLICY_SOURCE
        return self.config_manager.get_global_negative_prompt().strip(), LEGACY_POLICY_SOURCE

    def set_progress_controller(self, controller: Any | None) -> None:
        """Attach a progress reporting controller."""

        self.progress_controller = controller

    def _emit_status_update(self, status_data: dict[str, Any]) -> None:
        """Emit runtime status update if callback is configured.

        Args:
            status_data: Dictionary containing status fields like:
                - job_id: str
                - current_stage: str (e.g., "txt2img", "img2img")
                - stage_detail: str | None
                - stage_index: int (0-based current stage)
                - total_stages: int
                - progress: float (0.0 to 1.0)
                - actual_seed: int | None
                - current_step: int
                - total_steps: int
        """
        if self._status_callback:
            try:
                self._status_callback(status_data)
            except Exception as exc:
                logger.warning(f"Status callback error: {exc}")

    def _emit_stage_start(self, stage_name: str, total_steps: int = 0) -> None:
        """Emit status update at the start of a pipeline stage.

        Args:
            stage_name: Name of the stage starting (e.g., "txt2img", "img2img")
            total_steps: Total steps for this stage (if known)
        """
        if not self._status_callback or not self._current_job_id:
            return

        self._current_stage_start_time = datetime.utcnow()

        status_data = {
            "job_id": self._current_job_id,
            "current_stage": stage_name,
            "stage_detail": None,
            "stage_index": self._current_stage_index,
            "total_stages": len(self._current_stage_chain) if self._current_stage_chain else 1,
            "progress": 0.0,
            "eta_seconds": None,
            "started_at": self._current_stage_start_time,
            "actual_seed": self._current_actual_seed,
            "current_step": 0,
            "total_steps": total_steps,
        }

        self._emit_status_update(status_data)

    def _emit_stage_detail_update(
        self,
        *,
        progress: float,
        stage_detail: str | None = None,
        eta_seconds: float | None = None,
        current_step: int = 0,
        total_steps: int = 0,
        stage_name: str | None = None,
    ) -> None:
        """Emit a runtime update for a finer-grained phase within the current stage."""
        if not self._status_callback or not self._current_job_id:
            return

        resolved_stage = stage_name
        if not resolved_stage:
            if self._current_stage_chain and 0 <= self._current_stage_index < len(
                self._current_stage_chain
            ):
                resolved_stage = self._current_stage_chain[self._current_stage_index]
            else:
                resolved_stage = "pipeline"

        status_data = {
            "job_id": self._current_job_id,
            "current_stage": resolved_stage,
            "stage_detail": stage_detail,
            "stage_index": self._current_stage_index,
            "total_stages": len(self._current_stage_chain) if self._current_stage_chain else 1,
            "progress": max(0.0, min(1.0, float(progress))),
            "eta_seconds": eta_seconds,
            "started_at": self._current_stage_start_time or datetime.utcnow(),
            "actual_seed": self._current_actual_seed,
            "current_step": int(current_step),
            "total_steps": int(total_steps),
        }
        self._emit_status_update(status_data)

    def _apply_webui_defaults_once(self) -> None:
        """
        Apply StableNew-required WebUI defaults (metadata, upscale safety) once per run.
        """

        if self._webui_defaults_applied:
            return

        try:
            if hasattr(self.client, "apply_metadata_defaults"):
                self.client.apply_metadata_defaults()

            if hasattr(self.client, "apply_upscale_performance_defaults"):
                self.client.apply_upscale_performance_defaults()

            self._webui_defaults_applied = True
        except Exception as exc:
            logger.warning("Could not apply WebUI defaults: %s", exc)

    def _normalize_model_name(self, raw: str | None) -> str | None:
        """Normalize harmless A1111 checkpoint identity variations."""
        return normalize_model_name(raw)

    def _normalize_vae_name(self, raw: str | None) -> str:
        return canonicalize_vae_lookup_key(raw)

    # ------------------------------------------------------------------
    # Internal helpers for throughput improvements
    # ------------------------------------------------------------------

    def _ensure_model_and_vae(
        self,
        model_name: str | None,
        vae_name: str | None,
        additional_modules: Sequence[str] | None = None,
    ) -> None:
        """Set model and/or VAE. Model and VAE switches are independent operations.

        ``additional_modules`` (a backend-projected Forge module set, e.g. Klein's text encoder plus
        VAE) replaces the single-VAE path: the complete set is written and verified once, and the
        implicit "model switched without a VAE -> Automatic" reset is skipped so it cannot clear it.
        """
        model_switched = False
        if self._normalize_model_name(model_name):
            try:
                synchronization = self._synchronize_checkpoint(str(model_name))
            except Exception as exc:
                self._current_model = None
                if isinstance(exc, ModelSynchronizationError):
                    self._model_sync_failure_message = (
                        exc.operator_message() or self._model_sync_failure_message
                    )
                raise
            self._current_model = synchronization.actual_model
            model_switched = synchronization.switched
            if model_switched:
                logger.info("Verified WebUI model switch to: %s", model_name)
                self._record_model_switch()
            else:
                logger.debug("WebUI model already verified: %s", model_name)

        if additional_modules:
            modules = tuple(str(item) for item in additional_modules)
            setter = getattr(self.client, "set_additional_modules", None)
            if not callable(setter):
                raise RuntimeError(
                    "This WebUI client cannot select an additional module set; the requested "
                    f"modules {list(modules)} would not be applied."
                )
            if modules != self._current_modules or not self._modules_still_applied(modules):
                self._current_modules = None
                logger.info("Switching WebUI modules to: %s", ", ".join(modules))
                with self._image_performance.operation(
                    "vae_switch", "stage_preparation", write_requested=True, target="forge_modules"
                ) as evidence:
                    if setter(list(modules)) is not True:
                        evidence["outcome"] = "refused"
                        raise RuntimeError(
                            f"The WebUI module selection {list(modules)} was not applied; refusing to "
                            "generate without the required modules."
                        )
                    evidence["outcome"] = "verified"
                self._current_modules = modules
                self._current_vae = None
                self._record_vae_switch()
            return

        # Handle VAE switching (independent of model - always execute if vae_name provided)
        self._current_modules = None
        try:
            if vae_name:
                desired_vae = self._normalize_vae_name(vae_name)
                current_vae = self._normalize_vae_name(self._current_vae)
                if desired_vae != current_vae:
                    logger.info(f"Switching to VAE: {vae_name}")
                    self._write_stage_vae(vae_name, reason="stage_preparation")
            elif model_switched:
                # If a new model is loaded and no explicit VAE is requested, clear any
                # stale VAE override so WebUI can use the model's preferred default.
                logger.info("Model switched without explicit VAE; resetting VAE to Automatic")
                self._write_stage_vae("Automatic", reason="checkpoint_changed")
        except Exception:
            self._current_vae = None
            raise

    def _synchronize_checkpoint(self, model: str) -> ModelSynchronizationResult:
        trace = self._image_performance
        stage = trace.active
        with trace.operation(
            "model_sync",
            "stage_preparation",
            requested_checkpoint=operator_model_title(model),
            switch_requested=False,
            switch_verified=False,
            observed_checkpoint=None,
        ) as evidence:
            try:
                result = self._model_synchronizer.synchronize(model)
            except ModelSynchronizationError as exc:
                evidence.update(
                    outcome="refused" if exc.is_checkpoint_problem else "failed",
                    switch_requested=exc.switch_requested,
                    observed_checkpoint=operator_model_title(exc.actual) if exc.actual else None,
                )
                raise
            else:
                evidence.update(
                    outcome="switch_verified" if result.switched else "already_verified",
                    switch_requested=result.switched,
                    switch_verified=result.switched,
                    observed_checkpoint=operator_model_title(result.actual_model),
                )
                return result
            finally:
                if stage is not None:
                    stage.checkpoint.setdefault("effective", operator_model_title(model))
                    stage.checkpoint.setdefault("request_local_pinning", False)
                    stage.checkpoint.update(
                        observed=evidence["observed_checkpoint"],
                        switch_requested=evidence["switch_requested"],
                        switch_verified=evidence["switch_verified"],
                    )

    def _write_stage_vae(self, name: str, *, reason: str) -> None:
        with self._image_performance.operation(
            "vae_switch", reason, requested_vae=operator_model_title(name), write_requested=True
        ) as evidence:
            applied = self.client.set_vae(name)
            if applied is False:
                evidence["outcome"] = "refused"
                self._current_vae = None
                return
            self._current_vae = name
            if applied is True:
                evidence["outcome"] = "acknowledged"
                self._record_vae_switch()

    def _modules_still_applied(self, modules: Sequence[str]) -> bool:
        """Read-only check that the endpoint still reports exactly ``modules`` (external drift)."""

        reader = getattr(self.client, "get_additional_modules", None)
        observed = reader() if callable(reader) else None
        if observed is None:
            return False

        def keys(names: Sequence[str]) -> list[str]:
            return sorted(
                str(name).replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
                for name in names
            )

        return keys(observed) == keys(modules)

    def _remaining_stage_chain(self) -> list[str]:
        if not self._current_stage_chain:
            return []
        index = int(self._current_stage_index or 0)
        if index < 0 or index >= len(self._current_stage_chain):
            return []
        return [str(stage or "") for stage in self._current_stage_chain[index + 1 :]]

    # Runtime admission (CODE-HEALTH slice 5). The logic is RuntimeAdmission's (src/pipeline/runtime_admission.py);
    # these are the stage bodies' seams, which tests patch, and _admit_stage runs them in the one fixed order.
    def _assess_stage_pressure(self, **kwargs: Any) -> dict[str, Any]:
        return self._runtime_admission.assess_stage_pressure(**kwargs)

    def _mitigate_stage_pressure(self, assessment: Mapping[str, Any]) -> None:
        self._runtime_admission.mitigate_stage_pressure(assessment)

    def _maybe_apply_workload_launch_policy(self, **kwargs: Any) -> str | None:
        return self._runtime_admission.maybe_apply_workload_launch_policy(**kwargs)

    def _maybe_autodowngrade_upscale_for_pressure(self, **kwargs: Any) -> dict[str, Any]:
        return self._runtime_admission.maybe_autodowngrade_upscale_for_pressure(**kwargs)

    def _ensure_runtime_admissible(self, **kwargs: Any) -> dict[str, Any]:
        return self._runtime_admission.ensure_runtime_admissible(**kwargs)

    def _check_model_drift(self, **kwargs: Any) -> dict[str, Any] | None:
        return self._runtime_admission.check_model_drift(**kwargs)

    def _admit_stage(
        self,
        stage_name: str,
        *,
        width: int,
        height: int,
        batch_size: int,
        steps: int,
        requested_model: str | None = None,
        enabled_passes: int | None = None,
        launch_policy: bool = True,
        upscale_source: tuple[dict[str, Any], int, int] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Assess pressure, downgrade an unsafe upscale, mitigate, apply the launch policy, admit the runtime.

        Every WebUI-family stage runs this one sequence. ``upscale_source`` (config, input width, input height) turns
        on the unsafe-upscale resize downgrade, which may lower ``config["upscaling_resize"]``. img2img passes
        ``launch_policy=False``: it has no launch profile, and a profile restart needs GPU qualification. Returns the
        pressure assessment and the runtime admission.
        """
        passes = {} if enabled_passes is None else {"enabled_passes": enabled_passes}
        pressure = self._assess_stage_pressure(
            stage_name=stage_name,
            width=width,
            height=height,
            batch_size=batch_size,
            steps=steps,
            **passes,
        )
        if upscale_source is not None:
            config, orig_width, orig_height = upscale_source
            pressure = self._maybe_autodowngrade_upscale_for_pressure(
                config=config,
                orig_width=orig_width,
                orig_height=orig_height,
                pressure_assessment=pressure,
            )
        self._mitigate_stage_pressure(pressure)
        if launch_policy:
            self._maybe_apply_workload_launch_policy(
                stage_name=stage_name,
                requested_model=requested_model,
                pressure_assessment=pressure,
                **passes,
            )
        admission = self._ensure_runtime_admissible(
            stage_name=stage_name, pressure_assessment=pressure
        )
        return pressure, admission

    def _ensure_hypernetwork(self, name: str | None, strength: float | None) -> None:
        """
        Ensure the requested hypernetwork (and optional strength) is active.

        Args:
            name: Hypernetwork name or None/"None" to disable.
            strength: Optional strength override.
        """

        normalized = None
        if isinstance(name, str) and name.strip():
            candidate = name.strip()
            if candidate.lower() != "none":
                normalized = candidate

        target_strength = float(strength) if strength is not None else None

        if normalized == self._current_hypernetwork and (
            (target_strength is None and self._current_hn_strength is None)
            or (
                target_strength is not None
                and self._current_hn_strength is not None
                and abs(self._current_hn_strength - target_strength) < 1e-3
            )
        ):
            return

        try:
            self.client.set_hypernetwork(normalized, target_strength)
            self._current_hypernetwork = normalized
            self._current_hn_strength = target_strength
        except Exception:
            # Reset cached state so future attempts are not skipped
            self._current_hypernetwork = None
            self._current_hn_strength = None
            raise

    def _load_image_base64(self, path: Path, upright: bool = False) -> str | None:
        """Load images through the shared cache to avoid redundant disk IO."""
        return _cached_image_base64(str(path), upright)

    def _ensure_not_cancelled(self, cancel_token, context: str) -> None:
        """Raise CancellationError if a cancel token has been triggered."""
        if (
            cancel_token
            and getattr(cancel_token, "is_cancelled", None)
            and cancel_token.is_cancelled()
        ):
            logger.info("Cancellation requested, aborting %s", context)
            raise CancellationError(f"Cancelled during {context}")

    def _classify_recovery_failure(
        self,
        *,
        stage: str,
        error: GenerateError | None = None,
        diagnostics: dict[str, Any] | None = None,
        reason_hint: str | None = None,
    ) -> str | None:
        if reason_hint:
            return reason_hint
        if error and error.details and error.details.get("recovery_classification"):
            return str(error.details.get("recovery_classification"))
        details = diagnostics or {}
        summary = details.get("request_summary") or {}
        error_message = str(
            details.get("error_message") or (error.message if error else "")
        ).lower()
        try:
            status_code = int(summary.get("status"))
        except (TypeError, ValueError):
            status_code = None
        if details.get("crash_suspected"):
            return "request_connection_failure"
        if details.get("webui_unavailable"):
            if any(keyword in error_message for keyword in _RECOVERY_TIMEOUT_KEYWORDS):
                return "request_timeout_escalated"
            return "request_connection_failure"
        if status_code == 500:
            signature = _extract_http_500_application_signature(summary)
            if signature and any(
                marker in signature for marker in _NONRECOVERABLE_HTTP_500_MARKERS
            ):
                return "request_http_500_application_error"
            if signature:
                return "request_http_500_application_error"
            return "request_http_500"
        if any(keyword in error_message for keyword in _RECOVERY_TIMEOUT_KEYWORDS):
            return "request_timeout_escalated"
        return None

    def _should_attempt_stage_recovery(
        self,
        *,
        stage: str,
        error: GenerateError | None = None,
        diagnostics: dict[str, Any] | None = None,
        reason_hint: str | None = None,
    ) -> tuple[bool, str | None]:
        if error is not None:
            from src.api.webui_failure_evidence import DispatchCertainty, assess_exception

            certainty = assess_exception(PipelineStageError(error)).certainty
            if certainty in {DispatchCertainty.DISPATCHED, DispatchCertainty.UNKNOWN}:
                return False, "generation_dispatch_not_replayable"
        classification = self._classify_recovery_failure(
            stage=stage,
            error=error,
            diagnostics=diagnostics,
            reason_hint=reason_hint,
        )
        # PR-QUEUE-WEBUI-171: ``request_http_500`` is deliberately absent. The server answered the dispatched
        # generation POST, so replaying it after a restart is not "retrying a lost request"; the failure is
        # recorded and the queue assesses the backend independently.
        return classification in {
            "true_ready_timeout",
            "pre_stage_health_failed",
            "request_connection_failure",
            "request_timeout_escalated",
        }, classification

    def _attempt_webui_recovery(
        self,
        *,
        stage: str,
        reason: str,
        max_attempts: int = 1,
        base_delay: float = 1.0,
        max_delay: float = 4.0,
        profile_override: str | None = None,
    ) -> bool:
        manager = get_global_webui_process_manager()
        if manager is None:
            logger.warning(
                "Executor recovery requested for %s but no WebUI process manager is available",
                reason,
            )
            return False
        if profile_override and not RuntimeAdmission.manager_supports_launch_profile(
            manager, profile_override
        ):
            logger.warning(
                "Executor WebUI recovery for stage=%s reason=%s skipped: the manager does not "
                "support launch profile %s; its runtime was left untouched",
                stage,
                reason,
                profile_override,
            )
            return False
        logger.warning(
            "Executor attempting WebUI recovery for stage=%s reason=%s profile_override=%s",
            stage,
            reason,
            profile_override,
        )
        try:
            if hasattr(self.client, "set_startup_probe_grace"):
                self.client.set_startup_probe_grace(15.0)
        except Exception:
            logger.debug("Failed to set startup probe grace before recovery", exc_info=True)
        try:
            with self._image_performance.operation(
                "managed_runtime_recovery",
                reason,
                runtime_stage=stage,
                profile=profile_override,
            ) as evidence:
                recovered = manager.restart_webui(
                    wait_ready=True,
                    max_attempts=max_attempts,
                    base_delay=base_delay,
                    max_delay=max_delay,
                    profile_override=profile_override,
                )
                evidence["outcome"] = "completed" if recovered else "failed"
        except Exception as exc:
            logger.error(
                "Executor WebUI recovery failed for stage=%s reason=%s: %s",
                stage,
                reason,
                exc,
            )
            return False
        if recovered:
            self._true_ready_gated = False
            # PR-HARDEN-007: Record recovery time so downstream health checks can use
            # a longer probe timeout during the WebUI model-loading grace window.
            self._last_recovery_time = time.monotonic()
            try:
                if hasattr(self.client, "clear_runtime_failure_state"):
                    self.client.clear_runtime_failure_state()
            except Exception:
                logger.debug(
                    "Failed to clear client runtime failure state after recovery", exc_info=True
                )
            try:
                if hasattr(self.client, "clear_startup_probe_grace"):
                    self.client.clear_startup_probe_grace()
            except Exception:
                logger.debug("Failed to clear startup probe grace after recovery", exc_info=True)
        return bool(recovered)

    def _ensure_webui_true_ready(self) -> None:
        """
        Defensive gate: ensure WebUI is truly ready (API + boot marker) before any generation.

        Called once per pipeline run, before the first generation call.
        Raises PipelineStageError if WebUI doesn't become truly ready within timeout.
        """
        if self._true_ready_gated:
            # Already gated in this pipeline run
            return

        from src.api.webui_api import WebUIAPI, WebUIReadinessTimeout

        attempted_recovery = False
        while True:
            try:
                # Fast-path for normal runtime operation: if the API is already live,
                # options are readable, and the backend is idle, generation can begin
                # without re-checking a historical stdout boot marker.
                if self._is_webui_generation_ready():
                    self._true_ready_gated = True
                    logger.info("Pipeline generation gate: WebUI live API readiness confirmed")
                    return

                manager = get_global_webui_process_manager()
                helper = WebUIAPI(client=self.client)

                get_stdout_tail = None
                if manager and hasattr(manager, "get_stdout_tail_text"):
                    get_stdout_tail = manager.get_stdout_tail_text

                helper.wait_until_true_ready(
                    timeout_s=120.0,
                    poll_interval_s=2.0,
                    get_stdout_tail=get_stdout_tail,
                )
                self._true_ready_gated = True
                logger.info("Pipeline generation gate: WebUI TRUE-READY confirmed")
                return
            except WebUIReadinessTimeout as exc:
                if not attempted_recovery and self._attempt_webui_recovery(
                    stage="pre-generation-gate",
                    reason="true_ready_timeout",
                ):
                    attempted_recovery = True
                    continue
                error = GenerateError(
                    code=GenerateErrorCode.PAYLOAD_VALIDATION,
                    message=f"WebUI not truly ready within timeout: {exc.checks_status}",
                    stage="pre-generation-gate",
                    details={
                        "total_waited_s": exc.total_waited,
                        "checks": exc.checks_status,
                        "stdout_tail": exc.stdout_tail[:1000],
                        "recovery_classification": "true_ready_timeout",
                        "recovery_attempted": attempted_recovery,
                        "recovery_succeeded": False,
                        "recovery_attempt_count": 1 if attempted_recovery else 0,
                    },
                )
                logger.error(
                    "Pipeline generation gate failed: WebUI not truly ready. Checks: %s",
                    exc.checks_status,
                )
                raise PipelineStageError(error) from exc
            except PipelineStageError:
                raise
            except Exception as exc:
                logger.error("Unexpected error in true-readiness gate: %s", exc)
                error = GenerateError(
                    code=GenerateErrorCode.UNKNOWN,
                    message=f"True-readiness gate check failed: {exc}",
                    stage="pre-generation-gate",
                    details={
                        "recovery_attempted": attempted_recovery,
                        "recovery_succeeded": False,
                        "recovery_attempt_count": 1 if attempted_recovery else 0,
                    },
                )
                raise PipelineStageError(error) from exc

    def _is_webui_generation_ready(self) -> bool:
        """Return True when the WebUI API is already live and idle for generation."""
        try:
            if not self.client.check_api_ready(max_retries=1, retry_delay=0.1):
                return False
        except Exception:
            return False

        session = getattr(self.client, "_session", None)
        base_url = getattr(self.client, "base_url", "").rstrip("/")
        if session is None or not base_url:
            return False

        try:
            options_response = session.get(f"{base_url}/sdapi/v1/options", timeout=5.0)
            if options_response.status_code != 200:
                return False
        except Exception:
            return False

        try:
            progress_response = session.get(f"{base_url}/sdapi/v1/progress", timeout=5.0)
            if progress_response.status_code != 200:
                return False
            payload = progress_response.json()
            state = payload.get("state") or {}
            progress = float(payload.get("progress", 0.0) or 0.0)
            current_job = str(state.get("job") or "").strip()
            return progress == 0.0 and not current_job
        except Exception:
            return False

    def _check_webui_health_before_stage(self, stage: str) -> None:
        """
        PR-HARDEN-003: Lightweight per-stage health check.

        Unlike _ensure_webui_true_ready() which runs once per pipeline,
        this runs before EACH stage to detect mid-pipeline WebUI failures
        (e.g., VRAM exhaustion, crash between stages) early rather than
        waiting for a full generation timeout.

        Args:
            stage: Current stage name for error reporting

        Raises:
            PipelineStageError: If WebUI is not responding
        """
        try:
            # PR-HARDEN-007: Use a longer probe timeout within the post-recovery grace window
            # to avoid triggering a second recovery while WebUI is still loading models.
            _in_recovery_window = (
                self._last_recovery_time is not None
                and (time.monotonic() - self._last_recovery_time) < POST_RECOVERY_GRACE_WINDOW_SEC
            )
            _probe_timeout = POST_RECOVERY_HEALTH_CHECK_TIMEOUT_SEC if _in_recovery_window else 5.0
            if not self.client.check_connection(timeout=_probe_timeout):
                recovered = self._attempt_webui_recovery(
                    stage=stage,
                    reason="pre_stage_health_failed",
                )
                if recovered:
                    self._ensure_webui_true_ready()
                    # Post-recovery: always use extended timeout for the confirmation probe
                    if self.client.check_connection(timeout=POST_RECOVERY_HEALTH_CHECK_TIMEOUT_SEC):
                        logger.info(
                            "Recovered WebUI health before %s stage; continuing execution",
                            stage,
                        )
                        return
                error = GenerateError(
                    code=GenerateErrorCode.CONNECTION,
                    message=f"WebUI health check failed before {stage} stage",
                    stage=stage,
                    details={
                        "check_type": "pre-stage-health",
                        "timeout": _probe_timeout,
                        "recovery_classification": "pre_stage_health_failed",
                        "recovery_attempted": True,
                        "recovery_succeeded": False,
                        "recovery_attempt_count": 1,
                    },
                )
                logger.error(
                    "PR-HARDEN-003: Pre-stage health check failed for %s - WebUI not responding",
                    stage,
                )
                raise PipelineStageError(error)
            logger.debug("PR-HARDEN-003: Pre-stage health check passed for %s", stage)
        except PipelineStageError:
            raise
        except Exception as exc:
            # Don't fail the pipeline for unexpected check errors - log and continue
            logger.warning(
                "PR-HARDEN-003: Pre-stage health check error for %s (continuing): %s",
                stage,
                exc,
            )

    def _extract_generation_info(self, response: dict[str, Any]) -> dict[str, Any]:
        """
        Extract generation metadata from WebUI response.

        Args:
            response: Raw WebUI API response with 'info' field

        Returns:
            Dict with extracted seed, subseed, and other useful fields.
            Returns empty dict if extraction fails.
        """
        info = response.get("info")
        if info is None:
            return {}

        # WebUI returns info as JSON string
        if isinstance(info, str):
            try:
                info = json.loads(info)
            except json.JSONDecodeError:
                logger.warning("Failed to parse WebUI info as JSON")
                return {}

        if not isinstance(info, dict):
            return {}

        return {
            "seed": info.get("seed"),
            "subseed": info.get("subseed"),
            "all_seeds": info.get("all_seeds"),
            "all_subseeds": info.get("all_subseeds"),
            "backend_textual_inversion": textual_inversion_report(info),
            "backend_reported_settings": setting_values(info),
        }

    def _build_seed_metadata(
        self, config: dict[str, Any], gen_info: dict[str, Any]
    ) -> dict[str, Any]:
        """
        Build comprehensive seed tracking structure for manifests (D-MANIFEST-001).

        Creates nested seeds object with both user input (original) and final values used by WebUI.
        This enables full reproducibility by tracking what the user requested vs what was actually used.

        Args:
            config: Pipeline config with user's seed/subseed input
            gen_info: Extracted generation info from WebUI response

        Returns:
            Dict with nested seed structure containing original and final values
        """
        original_seed = config.get("seed", -1)
        original_subseed = config.get("subseed", -1)
        original_subseed_strength = config.get("subseed_strength", 0.0)

        final_seed = gen_info.get("seed", -1)
        final_subseed = gen_info.get("subseed", -1)

        return {
            "original_seed": original_seed,
            "final_seed": final_seed,
            "original_subseed": original_subseed,
            "final_subseed": final_subseed,
            "subseed_strength": original_subseed_strength,
        }

    def _generate_images(self, stage: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        return self._generation_dispatcher.generate_images(stage, payload)

    def _poll_progress_loop(self, *args: Any, **kwargs: Any) -> None:
        self._generation_dispatcher.poll_progress_loop(*args, **kwargs)

    def _generate_images_with_progress(
        self, stage: str, payload: dict[str, Any], **kwargs: Any
    ) -> dict[str, Any] | None:
        return self._generation_dispatcher.generate_images_with_progress(stage, payload, **kwargs)

    def _dispatch_ports(self) -> DispatchPorts:
        """Bind the dispatcher to this run's state and to this module's names, all read at call time."""

        def mark_not_ready() -> None:
            self._true_ready_gated = False

        def note_actual_seed(seed: int) -> None:
            self._current_actual_seed = seed

        def note_generation_progress(progress: float) -> None:
            with self._progress_lock:
                self._current_generation_progress = progress

        return DispatchPorts(
            client=lambda: self.client,
            process_manager=lambda: get_global_webui_process_manager(),
            webui_tail=lambda: _capture_webui_tail(),
            diagnostics_service=lambda: _get_diagnostics_service(),
            monotonic=lambda: time.monotonic(),
            stall_limits=lambda: StallLimits(
                warning_sec=PROGRESS_STALL_THRESHOLD_SEC,
                interrupt_sec=STALL_INTERRUPT_THRESHOLD_SEC,
                interrupt_by_stage=STALL_INTERRUPT_THRESHOLD_BY_STAGE,
                response_sec=POST_PROGRESS_RESPONSE_STALL_THRESHOLD_SEC,
                interrupt_grace_sec=POST_INTERRUPT_STALL_GRACE_SEC,
            ),
            job_id=lambda: self._current_job_id,
            stage_chain=lambda: self._current_stage_chain,
            stage_index=lambda: self._current_stage_index,
            stage_started_at=lambda: self._current_stage_start_time,
            actual_seed=lambda: self._current_actual_seed,
            note_actual_seed=note_actual_seed,
            note_generation_progress=note_generation_progress,
            image_performance=lambda: self._image_performance,
            status_callback=lambda: self._status_callback,
            emit_status=lambda status: self._emit_status_update(status),
            validate_payload=lambda stage, payload: _validate_webui_payload(stage, payload),
            ensure_not_cancelled=lambda token, context: self._ensure_not_cancelled(token, context),
            ensure_ready=lambda: self._ensure_webui_true_ready(),
            check_health=lambda stage: self._check_webui_health_before_stage(stage),
            mark_not_ready=mark_not_ready,
            should_recover=lambda **kwargs: self._should_attempt_stage_recovery(**kwargs),
            recover=lambda **kwargs: self._attempt_webui_recovery(**kwargs),
            generate_images=lambda stage, payload: self._generate_images(stage, payload),
            poll_loop=lambda: self._poll_progress_loop,
        )

    def _apply_aesthetic_to_payload(
        self, payload: dict[str, Any], full_config: dict[str, Any]
    ) -> tuple[str, str]:
        """Attach aesthetic gradient script data or fallback prompts to the payload."""

        prompt = payload.get("prompt", "")
        negative = payload.get("negative_prompt", "")

        aesthetic_cfg = (full_config or {}).get("aesthetic", {})
        if not aesthetic_cfg.get("enabled"):
            return prompt, negative

        mode = aesthetic_cfg.get("mode", "script")
        if mode == "script":
            script_args = self._build_aesthetic_script_args(aesthetic_cfg)
            if script_args:
                scripts = payload.setdefault("alwayson_scripts", {})
                scripts["Aesthetic embeddings"] = {"args": script_args}
            else:
                mode = "prompt"

        def append_phrase(base: str, addition: str) -> str:
            addition = (addition or "").strip()
            if not addition:
                return base
            return f"{base}, {addition}" if base else addition

        if mode == "prompt":
            text = aesthetic_cfg.get("text", "").strip()
            if text:
                if aesthetic_cfg.get("text_is_negative"):
                    negative = append_phrase(negative, text)
                else:
                    prompt = append_phrase(prompt, text)

            fallback = aesthetic_cfg.get("fallback_prompt", "").strip()
            if fallback:
                prompt = append_phrase(prompt, fallback)

            embedding = aesthetic_cfg.get("embedding")
            if embedding and embedding != "None":
                if not isinstance(embedding, str) or not is_invocable_embedding_name(embedding):
                    raise PipelineStageError(
                        GenerateError(
                            code=GenerateErrorCode.PAYLOAD_VALIDATION,
                            message=f"Aesthetic embedding {embedding!r} cannot be invoked safely; "
                            "select a name without prompt syntax or surrounding whitespace.",
                        )
                    )
                if not re.search(rf"(?<![\w.:-]){re.escape(embedding)}(?![\w.-])", prompt):
                    prompt = append_phrase(prompt, render_embedding_invocation(embedding))

        return prompt, negative

    def _build_aesthetic_script_args(self, cfg: dict[str, Any]) -> list[Any] | None:
        """Construct Always-on script args for the Aesthetic Gradient extension."""

        try:
            weight = float(cfg.get("weight", 0.9))
        except (TypeError, ValueError):
            weight = 0.9
        try:
            steps = int(cfg.get("steps", 5))
        except (TypeError, ValueError):
            steps = 5
        try:
            learning_rate = float(cfg.get("learning_rate", 0.0001))
        except (TypeError, ValueError):
            learning_rate = 0.0001
        slerp = bool(cfg.get("slerp", False))
        embedding = cfg.get("embedding", "None") or "None"
        text = cfg.get("text", "")
        try:
            angle = float(cfg.get("slerp_angle", 0.1))
        except (TypeError, ValueError):
            angle = 0.1
        text_negative = bool(cfg.get("text_is_negative", False))

        return [weight, steps, f"{learning_rate}", slerp, embedding, text, angle, text_negative]

    def _parse_sampler_config(self, config: dict[str, Any]) -> dict[str, str]:
        """
        Parse sampler configuration and extract scheduler if present.

        Args:
            config: Configuration dict that may contain sampler_name and scheduler

        Returns:
            Dict with 'sampler_name' and optional 'scheduler'
        """
        raw_sampler = config.get("sampler_name", "Euler a")
        sampler_name = (raw_sampler or "Euler a").strip() or "Euler a"
        # Strip and check for actual value (not just empty string)
        scheduler_value = (config.get("scheduler") or "").strip()

        scheduler_mappings = {
            "Karras": "Karras",
            "Exponential": "Exponential",
            "Polyexponential": "Polyexponential",
            "SGM Uniform": "SGM Uniform",
        }

        # Only try to extract from sampler name if no explicit scheduler provided
        if not scheduler_value:
            for scheduler_keyword, mapped in scheduler_mappings.items():
                if scheduler_keyword in sampler_name:
                    sampler_name = sampler_name.replace(scheduler_keyword, "").strip()
                    scheduler_value = mapped
                    break

        payload: dict[str, str] = {"sampler_name": sampler_name}
        # Include scheduler in payload if provided (not empty)
        if scheduler_value:
            payload["scheduler"] = scheduler_value
            logger.debug("Including scheduler in payload: '%s'", scheduler_value)
        else:
            logger.debug("No scheduler specified, WebUI will use default")
        return payload

    @staticmethod
    def _adetailer_refusal(message: str) -> PipelineStageError:
        """A visible, fail-closed ADetailer stage failure (never a silent fallback to whole-image processing)."""

        logger.error("[adetailer/localized] %s", message)
        return PipelineStageError(
            GenerateError(
                code=GenerateErrorCode.ADETAILER_CONFIG, message=message, stage="adetailer"
            )
        )

    def run_adetailer(
        self,
        input_image_path: Path,
        prompt: str,
        negative_prompt: str,
        config: dict[str, Any],
        run_dir: Path,
        image_name: str | None = None,
        cancel_token=None,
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
                model_lower.startswith(prefix)
                for prefix in ["face_", "hand_", "person_", "mediapipe"]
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
            "ad_use_inpaint_width_height": bool(
                config.get("ad_hands_use_inpaint_width_height", False)
            ),
            "ad_inpaint_width": _coerce_dimension(
                config.get("ad_hands_inpaint_width"), payload_width
            ),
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
            raise self._adetailer_refusal(str(exc)) from exc
        if performance is not None:
            performance.mode = adetailer_mode
        if adetailer_mode == LOCALIZED_ONLY:
            refusals = localized_refusals(requested_passes)
            if refusals:
                raise self._adetailer_refusal("; ".join(refusals))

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
                raise self._adetailer_refusal(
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
        vae_name = (
            requested_vae or config.get("vae") or self.client.get_current_vae() or "Automatic"
        )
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
                raise self._adetailer_refusal(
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

    @trace_image_stage("txt2img")
    def run_txt2img_stage(
        self,
        prompt: str,
        negative_prompt: str,
        config: dict[str, Any],
        output_dir: Path,
        image_name: str,
        cancel_token=None,
        learning_sample_names: bool = False,
    ) -> dict[str, Any] | None:
        return _run_txt2img_stage(
            self,
            prompt,
            negative_prompt,
            config,
            output_dir,
            image_name,
            cancel_token,
            learning_sample_names,
        )

    def run_img2img_stage(
        self,
        input_image_path: Path,
        prompt: str,
        config: dict[str, Any],
        output_dir: Path,
        image_name: str,
        full_config: dict[str, Any] | None = None,
        cancel_token=None,
    ) -> dict[str, Any] | None:
        return _run_img2img_stage(
            self,
            input_image_path,
            prompt,
            config,
            output_dir,
            image_name,
            full_config,
            cancel_token,
        )

    def run_svd_native_stage(
        self,
        *,
        input_image_path: Path | None,
        stage_config: dict[str, Any],
        output_dir: Path,
        job_id: str,
        cancel_token=None,
        context_metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        return _run_svd_native_stage(
            self,
            input_image_path=input_image_path,
            stage_config=stage_config,
            output_dir=output_dir,
            job_id=job_id,
            cancel_token=cancel_token,
            context_metadata=context_metadata,
        )

    def run_upscale_stage(
        self,
        input_image_path: Path,
        config: dict[str, Any],
        output_dir: Path,
        image_name: str,
        cancel_token=None,
    ) -> dict[str, Any] | None:
        return _run_upscale_stage(
            self, input_image_path, config, output_dir, image_name, cancel_token
        )

    @trace_image_stage("adetailer")
    def run_adetailer_stage(
        self,
        input_image_path: Path,
        config: dict[str, Any],
        output_dir: Path,
        image_name: str,
        prompt: str | None = None,
        negative_prompt: str | None = None,
        cancel_token=None,
    ) -> dict[str, Any] | None:
        """
        Run adetailer stage using the shared ADetailer helper.
        """
        try:
            self._ensure_not_cancelled(cancel_token, "adetailer stage start")
            output_dir.mkdir(parents=True, exist_ok=True)

            logger.info(
                "ADETAILER_STAGE CONFIG KEYS: %s", list(config.keys()) if config else "EMPTY"
            )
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
