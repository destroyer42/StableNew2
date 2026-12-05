# Subsystem: Pipeline
# Role: Runtime admission for WebUI-family stages

"""Whether a WebUI-family stage may start now, and what is done first (CODE-HEALTH slice 5).

Moved out of ``Pipeline`` unchanged: the stage pressure model and its mitigation, the workload launch policy, the
runtime health probe with its soft recovery and guarded restart, the unsafe-upscale resize downgrade, and the
model-drift check. ``Pipeline._admit_stage`` runs them in one fixed order for every stage.

``RuntimeAdmission`` holds no per-run state. Everything it needs from the executor or the host comes in as a port,
read at call time: the WebUI client, the image performance trace, the job id (for log lines), the stages still to
run, the executor's WebUI recovery, the process manager, and the GPU and process snapshots. The executor binds the
last three to its own module names, so a test that patches ``src.pipeline.executor.<name>`` still reaches here.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Mapping
from typing import Any

from src.api.types import GenerateError, GenerateErrorCode
from src.config import app_config
from src.pipeline.image_performance import observe_cleanup
from src.pipeline.model_synchronizer import checkpoint_names_match, operator_model_title
from src.utils import LogContext, log_with_ctx

logger = logging.getLogger(__name__)

# Upscale pressure band (owner, 2026-12-05: "allow a true 2048"). A target of this many output pixels or more is
# "unsafe" and is lowered to ``UPSCALE_SAFE_TARGET_PIXELS``. 2048x2048 (4,194,304) is admitted whole; the threshold sits
# just above it so a 1024x1024 picture at 2.0 is no longer cut to 1896x1896.
UPSCALE_UNSAFE_PIXELS = 4_300_000
UPSCALE_SAFE_TARGET_PIXELS = 4_194_304


class PipelineStageError(Exception):
    def __init__(self, error: GenerateError):
        stage = error.stage or "pipeline"
        super().__init__(f"{stage} error: {error.message}")
        self.error = error


def attach_runtime_warning(
    metadata: dict[str, Any],
    warning: Mapping[str, Any] | None,
) -> None:
    if not warning:
        return
    warnings = metadata.setdefault("runtime_warnings", [])
    if isinstance(warnings, list):
        warnings.append(dict(warning))


class RuntimeAdmission:
    """Pressure, launch policy, runtime admission and model drift for one ``Pipeline``."""

    def __init__(
        self,
        *,
        client: Callable[[], Any],
        image_performance: Callable[[], Any],
        job_id: Callable[[], Any],
        remaining_stages: Callable[[], list[str]],
        recover: Callable[..., bool],
        process_manager: Callable[[], Any],
        gpu_snapshot: Callable[[], Any],
        process_risk: Callable[[], Mapping[str, Any]],
    ) -> None:
        self._client = client
        self._image_performance = image_performance
        self._job_id = job_id
        self._remaining_stages = remaining_stages
        self._recover = recover
        self._process_manager = process_manager
        self._gpu_snapshot = gpu_snapshot
        self._process_risk = process_risk

    def assess_stage_pressure(
        self,
        *,
        stage_name: str,
        width: int,
        height: int,
        batch_size: int = 1,
        steps: int | None = None,
        enabled_passes: int = 0,
    ) -> dict[str, Any]:
        width = max(int(width or 0), 1)
        height = max(int(height or 0), 1)
        batch_size = max(int(batch_size or 1), 1)
        pixel_count = width * height
        megapixels = pixel_count / 1_000_000.0
        stage_multiplier = {
            "txt2img": 1.0,
            "adetailer": 1.15 + (0.2 * max(enabled_passes - 1, 0)),
            "upscale": 1.35,
        }.get(stage_name, 1.0)
        step_multiplier = 1.0 + (max(int(steps or 0) - 20, 0) / 80.0)
        effective_load = megapixels * batch_size * stage_multiplier * step_multiplier

        status = "normal"
        reasons: list[str] = []
        if effective_load >= 7.0 or (stage_name == "upscale" and pixel_count >= 3_000_000):
            status = "high_pressure"
            reasons.append("stage geometry is large for SDXL-class processing")
        if effective_load >= 10.0 or (
            stage_name == "upscale" and pixel_count >= UPSCALE_UNSAFE_PIXELS
        ):
            status = "unsafe"
            reasons.append("stage geometry is in a known timeout/OOM risk band")

        gpu_snapshot = self._gpu_snapshot()
        if (
            gpu_snapshot
            and isinstance(gpu_snapshot.get("devices"), list)
            and gpu_snapshot["devices"]
        ):
            primary = gpu_snapshot["devices"][0]
            try:
                used_mb = float(primary.get("memory_used_mb", 0.0) or 0.0)
                total_mb = float(primary.get("memory_total_mb", 0.0) or 0.0)
                utilization = float(primary.get("utilization_gpu_pct", 0.0) or 0.0)
                vram_pct = ((used_mb / total_mb) * 100.0) if total_mb > 0 else 0.0
                if vram_pct >= 90.0 or utilization >= 95.0:
                    if status == "normal":
                        status = "high_pressure"
                    reasons.append(
                        f"live GPU pressure high ({vram_pct:.1f}% VRAM, {utilization:.1f}% util)"
                    )
                if vram_pct >= 96.0:
                    status = "unsafe"
                    reasons.append(f"live GPU pressure near saturation ({vram_pct:.1f}% VRAM)")
            except Exception:  # noqa: BLE001 - an unusable GPU reading only means pressure is assessed without it
                logger.warning(
                    "GPU pressure reading was unusable for job %s; assessed without it",
                    self._job_id(),
                    exc_info=True,
                )

        return {
            "schema": "stablenew.stage-pressure.v1",
            "stage": stage_name,
            "status": status,
            "width": width,
            "height": height,
            "batch_size": batch_size,
            "steps": int(steps or 0),
            "megapixels": round(megapixels, 3),
            "effective_load": round(effective_load, 3),
            "reasons": reasons,
            "gpu_snapshot": gpu_snapshot,
        }

    def mitigate_stage_pressure(self, assessment: Mapping[str, Any]) -> None:
        status = str(assessment.get("status") or "normal")
        if status not in {"high_pressure", "unsafe"}:
            return
        level = logging.ERROR if status == "unsafe" else logging.WARNING
        log_with_ctx(
            logger,
            level,
            f"[executor/pressure] {assessment.get('stage')} stage entering {status}",
            ctx=LogContext(subsystem="pipeline", stage=str(assessment.get("stage") or "")),
            extra_fields={
                "event": "stage_pressure_warning",
                "outcome": status,
                "megapixels": assessment.get("megapixels"),
                "effective_load": assessment.get("effective_load"),
                "reasons": assessment.get("reasons"),
            },
        )
        try:
            if hasattr(self._client(), "free_vram"):
                observe_cleanup(
                    self._client(),
                    self._image_performance(),
                    reason="pressure_mitigation",
                    stage=assessment.get("stage"),
                    unload_model=False,
                    force_gc=True,
                )
        except Exception as exc:  # noqa: BLE001 - cache clearing is best effort; the stage still runs
            logger.debug("Pressure mitigation cache clear failed: %s", exc)

    @staticmethod
    def manager_supports_launch_profile(manager: Any, profile: str | None) -> bool:
        """Whether the manager's own configuration can apply ``profile`` (a manager that cannot say: yes)."""

        supports = getattr(manager, "supports_launch_profile", None)
        if not callable(supports):
            return True
        return bool(supports(profile))

    def maybe_apply_workload_launch_policy(
        self,
        *,
        stage_name: str,
        requested_model: str | None,
        pressure_assessment: Mapping[str, Any] | None = None,
        enabled_passes: int = 0,
    ) -> str | None:
        assessment = dict(pressure_assessment or {})
        recommended = app_config.recommend_webui_launch_profile_for_workload(
            model_name=requested_model,
            stage_name=stage_name,
            width=assessment.get("width"),
            height=assessment.get("height"),
            batch_size=int(assessment.get("batch_size", 1) or 1),
            steps=int(assessment.get("steps", 0) or 0),
            enabled_passes=enabled_passes,
            downstream_stages=self._remaining_stages(),
        )
        manager = self._process_manager()
        current_profile = (
            manager.get_launch_profile()
            if manager and hasattr(manager, "get_launch_profile")
            else app_config.get_webui_launch_profile()
        )
        experiment_profile = None
        if str(stage_name or "").strip().lower() == "adetailer":
            experiment_profile = app_config.get_adetailer_experiment_launch_profile(
                model_name=requested_model
            )
            if experiment_profile:
                recommended = experiment_profile

        if experiment_profile and current_profile == experiment_profile:
            return experiment_profile

        if not experiment_profile and (
            recommended == "standard" or app_config.is_guarded_webui_launch_profile(current_profile)
        ):
            return str(current_profile or recommended or "standard")

        if manager is not None and not self.manager_supports_launch_profile(manager, recommended):
            # The recommendation is an optimization: a manager whose qualified launch authority does not
            # declare this profile keeps running exactly as launched. Pressure/admission still decide
            # whether the stage may proceed.
            log_with_ctx(
                logger,
                logging.WARNING,
                f"[executor/launch-policy] {stage_name} workload prefers {recommended}, "
                "which this runtime does not support; keeping its qualified launch command",
                ctx=LogContext(subsystem="pipeline", stage=stage_name),
                extra_fields={
                    "event": "workload_launch_profile_unsupported",
                    "outcome": "recommendation_not_applied",
                    "current_profile": current_profile,
                    "recommended_profile": recommended,
                    "runtime_identity": getattr(manager, "runtime_identity", None),
                    "model_name": requested_model,
                },
            )
            return str(current_profile or "standard")

        log_with_ctx(
            logger,
            logging.INFO,
            f"[executor/launch-policy] {stage_name} workload prefers {recommended}",
            ctx=LogContext(subsystem="pipeline", stage=stage_name),
            extra_fields={
                "event": "workload_launch_profile_recommended",
                "outcome": "guarded_upgrade",
                "current_profile": current_profile,
                "recommended_profile": recommended,
                "experiment_profile": experiment_profile,
                "model_name": requested_model,
                "downstream_stages": self._remaining_stages(),
                "megapixels": assessment.get("megapixels"),
                "effective_load": assessment.get("effective_load"),
            },
        )

        recovered = self._recover(
            stage=stage_name,
            reason="workload_launch_policy_upgrade",
            profile_override=recommended,
            max_attempts=1,
        )
        if recovered:
            return recommended
        return str(current_profile or "standard")

    def _build_runtime_cause(
        self,
        *,
        code: str,
        severity: str,
        message: str,
        details: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": str(code),
            "severity": str(severity),
            "message": str(message),
        }
        if details:
            payload["details"] = dict(details)
        return payload

    def _summarize_runtime_causes(
        self, causes: list[dict[str, Any]]
    ) -> tuple[str, list[str], str | None]:
        status = "healthy"
        primary_cause = None
        reasons: list[str] = []
        severity_rank = {"healthy": 0, "degraded": 1, "poisoned": 2}
        for cause in causes:
            message = str(cause.get("message") or "").strip()
            if message:
                reasons.append(message)
            cause_severity = str(cause.get("severity") or "healthy")
            if severity_rank.get(cause_severity, 0) > severity_rank.get(status, 0):
                status = cause_severity
                primary_cause = str(cause.get("code") or "") or None
        return status, reasons, primary_cause

    def runtime_cause_codes(self, runtime_state: Mapping[str, Any]) -> list[str]:
        causes = runtime_state.get("runtime_causes")
        if not isinstance(causes, list):
            return []
        return [
            str(cause.get("code") or "")
            for cause in causes
            if isinstance(cause, Mapping) and str(cause.get("code") or "")
        ]

    def attempt_runtime_soft_recovery(
        self,
        *,
        stage_name: str,
        runtime_state: Mapping[str, Any],
        pressure_assessment: Mapping[str, Any] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        recovery_trace: list[dict[str, Any]] = []

        reprobed_state = self.assess_runtime_state(
            stage_name=stage_name,
            pressure_assessment=pressure_assessment,
        )
        recovery_trace.append(
            {
                "step": "reprobe",
                "status": reprobed_state.get("status"),
                "cause_codes": self.runtime_cause_codes(reprobed_state),
            }
        )
        if str(reprobed_state.get("status") or "healthy") != "poisoned":
            return reprobed_state, recovery_trace

        cause_codes = set(self.runtime_cause_codes(reprobed_state))

        if "stale_progress" in cause_codes and hasattr(
            self._client(), "reset_stale_progress_state"
        ):
            reset_ok = False
            try:
                reset_ok = bool(
                    self._client().reset_stale_progress_state(timeout_s=8.0, poll_interval_s=0.5)
                )
            except Exception as exc:  # noqa: BLE001 - a failed interrupt is recorded in the recovery trace
                recovery_trace.append(
                    {
                        "step": "interrupt",
                        "success": False,
                        "error": str(exc),
                    }
                )
            else:
                recovery_trace.append(
                    {
                        "step": "interrupt",
                        "success": reset_ok,
                    }
                )
            reprobed_state = self.assess_runtime_state(
                stage_name=stage_name,
                pressure_assessment=pressure_assessment,
            )
            recovery_trace.append(
                {
                    "step": "reprobe_after_interrupt",
                    "status": reprobed_state.get("status"),
                    "cause_codes": self.runtime_cause_codes(reprobed_state),
                }
            )
            if str(reprobed_state.get("status") or "healthy") != "poisoned":
                return reprobed_state, recovery_trace
            cause_codes = set(self.runtime_cause_codes(reprobed_state))

        if "duplicate_process" in cause_codes:
            manager = self._process_manager()
            recovery_trace.append(
                {
                    "step": "automatic_orphan_cleanup_skipped",
                    "success": False,
                    "reason": "explicit_process_ownership_required",
                    "manager_owns_process": bool(
                        manager is not None and getattr(manager, "owns_process", False)
                    ),
                }
            )

        cleared_state = False
        try:
            if hasattr(self._client(), "clear_runtime_failure_state"):
                self._client().clear_runtime_failure_state()
                cleared_state = True
        except Exception as exc:  # noqa: BLE001 - a failed clear is recorded in the recovery trace
            recovery_trace.append(
                {
                    "step": "clear_failure_state",
                    "success": False,
                    "error": str(exc),
                }
            )
        else:
            recovery_trace.append(
                {
                    "step": "clear_failure_state",
                    "success": cleared_state,
                }
            )
        reprobed_state = self.assess_runtime_state(
            stage_name=stage_name,
            pressure_assessment=pressure_assessment,
        )
        recovery_trace.append(
            {
                "step": "reprobe_after_clear",
                "status": reprobed_state.get("status"),
                "cause_codes": self.runtime_cause_codes(reprobed_state),
            }
        )
        return reprobed_state, recovery_trace

    def maybe_autodowngrade_upscale_for_pressure(
        self,
        *,
        config: dict[str, Any],
        orig_width: int,
        orig_height: int,
        pressure_assessment: Mapping[str, Any],
    ) -> dict[str, Any]:
        assessment = dict(pressure_assessment or {})
        if str(assessment.get("status") or "normal") != "unsafe":
            return assessment

        current_resize = float(config.get("upscaling_resize", 2.0) or 2.0)
        base_pixels = max(int(orig_width or 0) * int(orig_height or 0), 1)
        safe_target_pixels = UPSCALE_SAFE_TARGET_PIXELS
        safe_resize = math.sqrt(safe_target_pixels / float(base_pixels))
        # Forge's upscaler rounds each output side to a multiple of 8 (``round(side * scale / 8) * 8``): land the
        # new factor on that grid so the recorded size is the delivered one (1024 at 2.0 became 1897, delivered 1896).
        grid_sides = [
            max(8, math.floor(int(side) * safe_resize / 8) * 8)
            for side in (orig_width, orig_height)
            if side
        ]
        if len(grid_sides) == 2:
            safe_resize = min(grid_sides[0] / int(orig_width), grid_sides[1] / int(orig_height))
        safe_resize = max(1.0, min(current_resize, round(safe_resize, 4)))
        if safe_resize >= current_resize:
            return assessment

        config["upscaling_resize"] = safe_resize
        delivered = [
            max(8, round(int(side) * safe_resize / 8) * 8) for side in (orig_width, orig_height)
        ]
        downgraded_assessment = self.assess_stage_pressure(
            stage_name="upscale",
            width=delivered[0],
            height=delivered[1],
            batch_size=1,
            steps=int(config.get("steps", 20) or 20),
        )
        # Recorded with the stage (the manifest keeps the assessment): the operator asked for ``requested_resize``.
        downgraded_assessment["resize_downgrade"] = {
            "requested_resize": current_resize,
            "applied_resize": safe_resize,
            "delivered_size": delivered,
            "safe_target_pixels": safe_target_pixels,
            "reason": "the requested size is in the unsafe upscale band for this host",
        }
        log_with_ctx(
            logger,
            logging.WARNING,
            "[executor/pressure] upscale unsafe pressure auto-downgraded resize",
            ctx=LogContext(subsystem="pipeline", stage="upscale"),
            extra_fields={
                "event": "stage_pressure_autodowngrade",
                "outcome": downgraded_assessment.get("status"),
                "previous_resize": current_resize,
                "new_resize": safe_resize,
                "previous_megapixels": assessment.get("megapixels"),
                "new_megapixels": downgraded_assessment.get("megapixels"),
                "reasons": assessment.get("reasons"),
            },
        )
        return downgraded_assessment

    def assess_runtime_state(
        self,
        *,
        stage_name: str,
        pressure_assessment: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        runtime_causes: list[dict[str, Any]] = []
        manager = self._process_manager()
        launch_profile = (
            manager.get_launch_profile()
            if manager and hasattr(manager, "get_launch_profile")
            else None
        )
        connection_ok = False
        try:
            connection_ok = bool(self._client().check_connection(timeout=3.0))
        except Exception:  # noqa: BLE001 - any probe failure means the connection is dead
            connection_ok = False
        if not connection_ok:
            runtime_causes.append(
                self._build_runtime_cause(
                    code="connection_dead",
                    severity="poisoned",
                    message="webui connection check failed",
                )
            )

        failure_state = {}
        try:
            if hasattr(self._client(), "get_runtime_failure_state"):
                failure_state = dict(self._client().get_runtime_failure_state())
        except Exception:  # noqa: BLE001 - an unreadable failure state counts as none
            failure_state = {}
        readiness = failure_state.get("readiness") if isinstance(failure_state, Mapping) else None
        if isinstance(readiness, Mapping):
            cooldown_remaining = float(readiness.get("cooldown_remaining_s", 0.0) or 0.0)
            hard_failures = float(readiness.get("hard_failures", 0.0) or 0.0)
            if cooldown_remaining > 0.0:
                runtime_causes.append(
                    self._build_runtime_cause(
                        code="startup_backoff",
                        severity="poisoned",
                        message=f"readiness backoff active ({cooldown_remaining:.1f}s)",
                        details={"cooldown_remaining_s": cooldown_remaining},
                    )
                )
            elif hard_failures >= 2.0:
                runtime_causes.append(
                    self._build_runtime_cause(
                        code="recent_readiness_failures",
                        severity="degraded",
                        message=f"recent readiness hard failures ({int(hard_failures)})",
                        details={"hard_failures": int(hard_failures)},
                    )
                )
        endpoint_cooldowns = (
            failure_state.get("resource_endpoint_cooldowns")
            if isinstance(failure_state, Mapping)
            else None
        )
        if isinstance(endpoint_cooldowns, Mapping) and endpoint_cooldowns:
            runtime_causes.append(
                self._build_runtime_cause(
                    code="resource_endpoint_backoff",
                    severity="degraded",
                    message="resource endpoint cooldowns active",
                    details={"endpoints": dict(endpoint_cooldowns)},
                )
            )

        progress_snapshot = None
        try:
            if hasattr(self._client(), "get_progress_snapshot"):
                progress_snapshot = self._client().get_progress_snapshot()
        except Exception:  # noqa: BLE001 - an unreadable progress snapshot counts as none
            progress_snapshot = None
        if isinstance(progress_snapshot, Mapping):
            state = progress_snapshot.get("state") or {}
            progress = float(progress_snapshot.get("progress", 0.0) or 0.0)
            current_job = str(state.get("job") or "").strip()
            if progress >= 0.999 and current_job:
                runtime_causes.append(
                    self._build_runtime_cause(
                        code="stale_progress",
                        severity="poisoned",
                        message=f"stale progress state present ({current_job})",
                        details={"job": current_job, "progress": progress},
                    )
                )

        process_risk = self._process_risk()
        risk_status = str(process_risk.get("status") or "normal")
        if risk_status == "critical":
            runtime_causes.append(
                self._build_runtime_cause(
                    code="duplicate_process",
                    severity="poisoned",
                    message="duplicate or suspicious StableNew/WebUI process state detected",
                    details={"process_risk": dict(process_risk)},
                )
            )
        elif risk_status == "warning":
            runtime_causes.append(
                self._build_runtime_cause(
                    code="process_warning",
                    severity="degraded",
                    message="suspicious long-lived StableNew-like processes detected",
                    details={"process_risk": dict(process_risk)},
                )
            )

        pressure_status = str((pressure_assessment or {}).get("status") or "normal")
        if pressure_status in {
            "high_pressure",
            "unsafe",
        } and not app_config.is_guarded_webui_launch_profile(launch_profile):
            runtime_causes.append(
                self._build_runtime_cause(
                    code="unguarded_heavy_workload",
                    severity="degraded",
                    message="guarded WebUI launch profile not active for heavy workload",
                )
            )
        if pressure_status == "unsafe":  # warn, don't block (owner, 2026-11-28): the stage runs
            runtime_causes.append(
                self._build_runtime_cause(
                    code="unsafe_pressure",
                    severity="degraded",
                    message="stage pressure classified unsafe; running anyway",
                    details={"pressure_assessment": dict(pressure_assessment or {})},
                )
            )

        status, reasons, primary_cause = self._summarize_runtime_causes(runtime_causes)

        return {
            "schema": "stablenew.runtime-admission.v1",
            "stage": stage_name,
            "status": status,
            "primary_cause": primary_cause,
            "runtime_causes": runtime_causes,
            "launch_profile": launch_profile,
            "connection_ok": connection_ok,
            "failure_state": failure_state,
            "progress_snapshot": progress_snapshot,
            "process_risk": process_risk,
            "reasons": reasons,
        }

    def _build_runtime_admission_error(
        self,
        *,
        stage_name: str,
        runtime_state: Mapping[str, Any],
        pressure_assessment: Mapping[str, Any] | None = None,
    ) -> PipelineStageError:
        error = GenerateError(
            code=GenerateErrorCode.CONNECTION,
            message=f"Runtime admission refused before {stage_name}: {runtime_state.get('status')}",
            stage=stage_name,
            details={
                "runtime_admission": dict(runtime_state),
                "pressure_assessment": dict(pressure_assessment or {}),
                "recovery_classification": "runtime_admission_refused",
            },
        )
        return PipelineStageError(error)

    def ensure_runtime_admissible(
        self,
        *,
        stage_name: str,
        pressure_assessment: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        runtime_state = self.assess_runtime_state(
            stage_name=stage_name,
            pressure_assessment=pressure_assessment,
        )
        status = str(runtime_state.get("status") or "healthy")
        if status == "healthy":
            return runtime_state

        log_with_ctx(
            logger,
            logging.WARNING if status == "degraded" else logging.ERROR,
            f"[executor/runtime] {stage_name} runtime state is {status}",
            ctx=LogContext(subsystem="pipeline", stage=stage_name),
            extra_fields={
                "event": "runtime_admission_state",
                "outcome": status,
                "reasons": runtime_state.get("reasons"),
                "cause_codes": self.runtime_cause_codes(runtime_state),
                "launch_profile": runtime_state.get("launch_profile"),
            },
        )

        # Independent runtime authorities need explicit ownership resolution;
        # restarting our own runtime cannot safely resolve another tree.
        if "duplicate_process" in self.runtime_cause_codes(runtime_state):
            raise self._build_runtime_admission_error(
                stage_name=stage_name,
                runtime_state=runtime_state,
                pressure_assessment=pressure_assessment,
            )

        pressure_status = str((pressure_assessment or {}).get("status") or "normal")
        runtime_state, recovery_trace = self.attempt_runtime_soft_recovery(
            stage_name=stage_name,
            runtime_state=runtime_state,
            pressure_assessment=pressure_assessment,
        )
        runtime_state = dict(runtime_state)
        runtime_state["recovery_trace"] = recovery_trace
        status = str(runtime_state.get("status") or "healthy")
        if status == "healthy":
            return runtime_state

        if "duplicate_process" in self.runtime_cause_codes(runtime_state):
            raise self._build_runtime_admission_error(
                stage_name=stage_name,
                runtime_state=runtime_state,
                pressure_assessment=pressure_assessment,
            )

        launch_profile = str(runtime_state.get("launch_profile") or "")
        guarded_active = app_config.is_guarded_webui_launch_profile(launch_profile)
        cause_codes = set(self.runtime_cause_codes(runtime_state))
        has_unsafe_pressure = "unsafe_pressure" in cause_codes or pressure_status == "unsafe"
        should_force_guarded = pressure_status in {"high_pressure", "unsafe"} and not guarded_active
        # A guarded restart is only possible on a manager that declares that profile; otherwise the
        # runtime keeps its qualified command and the existing pressure/admission checks below decide.
        guarded_supported = self.manager_supports_launch_profile(
            self._process_manager(), "sdxl_guarded"
        )
        force_guarded_restart = should_force_guarded and guarded_supported
        if should_force_guarded and not guarded_supported:
            recovery_trace.append(
                {"step": "launch_profile_unsupported", "profile": "sdxl_guarded", "applied": False}
            )
        should_attempt_recovery = (
            status == "poisoned" and not has_unsafe_pressure
        ) or force_guarded_restart
        if should_attempt_recovery and self._recover(
            stage=stage_name,
            reason="runtime_poisoned_or_guarded_required",
            profile_override="sdxl_guarded" if force_guarded_restart else None,
        ):
            try:
                if hasattr(self._client(), "clear_runtime_failure_state"):
                    self._client().clear_runtime_failure_state()
            except Exception:  # noqa: BLE001 - clearing after a restart is best effort
                logger.debug("Failed to clear runtime failure state after recovery", exc_info=True)
            runtime_state = self.assess_runtime_state(
                stage_name=stage_name,
                pressure_assessment=pressure_assessment,
            )
            runtime_state = dict(runtime_state)
            runtime_state["recovery_trace"] = recovery_trace + [
                {
                    "step": "restart",
                    "success": True,
                    "profile_override": "sdxl_guarded" if force_guarded_restart else None,
                }
            ]
            if str(runtime_state.get("status") or "healthy") in {"healthy", "degraded"}:
                return runtime_state
        if str(runtime_state.get("status") or "healthy") == "poisoned":
            raise self._build_runtime_admission_error(
                stage_name=stage_name,
                runtime_state=runtime_state,
                pressure_assessment=pressure_assessment,
            )
        return runtime_state

    def check_model_drift(
        self,
        *,
        stage_name: str,
        requested_model: str | None,
        when: str,
        request_local_override_expected: bool = False,
    ) -> dict[str, Any] | None:
        if not requested_model:
            return None
        try:
            current_model = self._client().get_current_model()
        except Exception:  # noqa: BLE001 - an unreadable live model skips the drift check
            return None
        if not current_model:
            return None
        active = self._image_performance().active
        if active is not None and isinstance(current_model, str):
            active.checkpoint[f"ambient_{when}"] = operator_model_title(current_model)
        if checkpoint_names_match(current_model, requested_model):
            return None
        if request_local_override_expected:
            log_with_ctx(
                logger,
                logging.INFO,
                f"[executor/model-context] {stage_name} stage ambient /options model differs while request-local override is active",
                ctx=LogContext(subsystem="pipeline", stage=stage_name),
                extra_fields={
                    "event": "stage_ambient_model_mismatch_request_local",
                    "outcome": "expected_request_local_override",
                    "requested_model": requested_model,
                    "live_model": current_model,
                    "when": when,
                },
            )
            return None
        warning = {
            "type": "model_drift",
            "stage": stage_name,
            "when": when,
            "requested_model": requested_model,
            "live_model": current_model,
        }
        log_with_ctx(
            logger,
            logging.WARNING,
            f"[executor/model-drift] {stage_name} stage live model drift detected",
            ctx=LogContext(subsystem="pipeline", stage=stage_name),
            extra_fields={
                "event": "stage_model_drift",
                "outcome": "warning",
                "requested_model": requested_model,
                "live_model": current_model,
                "when": when,
            },
        )
        return warning
