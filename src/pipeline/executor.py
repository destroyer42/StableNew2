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

from PIL import Image  # noqa: F401 - patched here by the ADetailer tests

from src.api.client import (
    PROGRESS_STALL_THRESHOLD_SEC,
    STALL_INTERRUPT_THRESHOLD_SEC,
    WebUIPayloadValidationError,
)
from src.api.types import GenerateError, GenerateErrorCode
from src.api.webui_process_manager import get_global_webui_process_manager
from src.config import app_config  # noqa: F401 - patched here by the ADetailer trace tests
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
    trace_image_stage,
)
from src.pipeline.model_synchronizer import (
    A1111ModelSynchronizer,
    ModelSynchronizationError,
    ModelSynchronizationResult,
    normalize_model_name,
    operator_model_title,
)
from src.pipeline.no_output_reason import operator_reason
from src.pipeline.runtime_admission import (
    PipelineStageError,
    RuntimeAdmission,
)
from src.pipeline.stage_artifact_writer import (
    StageArtifactWriter,
    attach_manifest_artifact,
    build_image_metadata_payload,
    image_metadata_builder,
    write_manifest_file,
)
from src.pipeline.stages.adetailer import run_adetailer as _run_adetailer
from src.pipeline.stages.adetailer import run_adetailer_stage as _run_adetailer_stage
from src.pipeline.stages.img2img import run_img2img_stage as _run_img2img_stage
from src.pipeline.stages.svd_native import run_svd_native_stage as _run_svd_native_stage
from src.pipeline.stages.txt2img import run_txt2img_stage as _run_txt2img_stage
from src.pipeline.stages.upscale import run_upscale_stage as _run_upscale_stage
from src.prompting.contracts import PromptOptimizerAnalysisBundle
from src.prompting.prompt_optimizer_config import PromptOptimizerConfig
from src.prompting.prompt_optimizer_orchestrator import PromptOptimizerOrchestrator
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
from src.utils.webui_resource_names import canonicalize_vae_lookup_key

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
        return _run_adetailer(
            self,
            input_image_path,
            prompt,
            negative_prompt,
            config,
            run_dir,
            image_name,
            cancel_token,
        )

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
        return _run_adetailer_stage(
            self,
            input_image_path,
            config,
            output_dir,
            image_name,
            prompt,
            negative_prompt,
            cancel_token,
        )
