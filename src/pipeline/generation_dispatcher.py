# Subsystem: Pipeline
# Role: WebUI generation dispatch and its progress poll thread

"""One blocking WebUI generation request and the thread that watches it (CODE-HEALTH slice 8).

Moved out of ``Pipeline`` unchanged. ``GenerationDispatcher`` owns the poll worker, its three Events and the stall and
cancel state of the request in flight, both cleared when that request ends, so nothing carries over to the next one.
Everything else comes in as ``DispatchPorts``, read at call time and partly from the poll thread. The executor binds
them to its own module names and ``Pipeline`` methods, so a patch of ``src.pipeline.executor.<name>`` reaches here.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from src.api.client import WebUIPayloadValidationError
from src.api.types import GenerateError, GenerateErrorCode
from src.pipeline.runtime_admission import PipelineStageError
from src.utils import LogContext, log_with_ctx
from src.utils.error_envelope_v2 import serialize_envelope, wrap_exception

# The moved records keep their logger name: log filters and tests select them by it.
logger = logging.getLogger("src.pipeline.executor")

EXTERNAL_WEBUI_STALL_ACTION_REQUIRED = "EXTERNAL_WEBUI_STALL_ACTION_REQUIRED"
_EXTERNAL_STALL_ACTION = "Restart or stop the external A1111 instance, then restore readiness."


@dataclass(frozen=True)
class StallLimits:
    """Seconds without meaningful progress before each step of the stall policy."""

    warning_sec: float
    interrupt_sec: float
    interrupt_by_stage: Mapping[str, float]
    response_sec: float
    interrupt_grace_sec: float


@dataclass(frozen=True)
class DispatchPorts:
    """What the dispatcher needs from the executor and the host. Each is called when the value is needed."""

    # Host
    client: Callable[[], Any]
    process_manager: Callable[[], Any]
    webui_tail: Callable[[], dict[str, Any] | None]
    diagnostics_service: Callable[[], Any]
    monotonic: Callable[[], float]
    stall_limits: Callable[[], StallLimits]
    # The run in progress
    job_id: Callable[[], str | None]
    stage_chain: Callable[[], list[str]]
    stage_index: Callable[[], int]
    stage_started_at: Callable[[], datetime | None]
    actual_seed: Callable[[], int | None]
    note_actual_seed: Callable[[int], None]
    note_generation_progress: Callable[[float], None]
    image_performance: Callable[[], Any]
    status_callback: Callable[[], Any]
    emit_status: Callable[[dict[str, Any]], None]
    # Executor steps around the request
    validate_payload: Callable[[str, dict[str, Any]], dict[str, Any]]
    ensure_not_cancelled: Callable[[Any, str], None]
    ensure_ready: Callable[[], None]
    check_health: Callable[[str], None]
    mark_not_ready: Callable[[], None]
    should_recover: Callable[..., tuple[bool, str | None]]
    recover: Callable[..., bool]
    # The ``Pipeline`` seams the dispatch goes back through, so a replaced one is honoured
    generate_images: Callable[[str, dict[str, Any]], dict[str, Any] | None]
    poll_loop: Callable[[], Callable[..., None]]


class GenerationDispatcher:
    """Sends one generation request at a time for one ``Pipeline`` and polls its progress."""

    def __init__(self, ports: DispatchPorts) -> None:
        self._ports = ports
        # Per-request signal shared only by the blocking generation call and its
        # progress poller. It is not a queue or process-lifecycle authority.
        self._active_managed_stall_escalation: threading.Event | None = None
        self._dispatch_cancel_token: Any | None = None

    def generate_images(self, stage: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        """Call the shared generate_images API for the requested stage."""
        return self._generate_with_recovery(stage, payload, recovery_attempted=False)

    def _generate_with_recovery(
        self,
        stage: str,
        payload: dict[str, Any],
        *,
        recovery_attempted: bool,
    ) -> dict[str, Any] | None:
        """Call the shared generate_images API for the requested stage with bounded recovery."""

        ports = self._ports
        # Defensive gate: ensure WebUI is truly ready before first generation call
        ports.ensure_ready()

        # PR-HARDEN-003: Lightweight per-stage health check
        ports.check_health(stage)

        try:
            payload = ports.validate_payload(stage, payload)
        except WebUIPayloadValidationError as exc:
            validation_error = GenerateError(
                code=GenerateErrorCode.PAYLOAD_VALIDATION,
                message=str(exc),
                stage=stage,
                details={"stage": stage, "error": str(exc)},
            )
            raise PipelineStageError(validation_error) from exc

        # Log sanitized payload for debugging HTTP 500 errors
        logger.info(
            "Sending %s request to WebUI | payload keys: %s | prompt length: %d | negative length: %d | size: %dx%d | steps: %d | cfg: %.1f",
            stage,
            list(payload.keys()),
            len(payload.get("prompt", "")),
            len(payload.get("negative_prompt", "")),
            payload.get("width", 0),
            payload.get("height", 0),
            payload.get("steps", 0),
            payload.get("cfg_scale", 0.0),
        )

        # Last point before the POST: a cancel during the readiness and health checks would otherwise have its
        # interrupt cleared by WebUI and the whole generation run.
        ports.ensure_not_cancelled(self._dispatch_cancel_token, f"{stage} request")
        with ports.image_performance().backend_request():
            outcome = ports.client().generate_images(stage=stage, payload=payload)
        if not outcome.ok or outcome.result is None:
            error = outcome.error or GenerateError(
                code=GenerateErrorCode.UNKNOWN,
                message="Generation failed without details",
                stage=stage,
            )
            diag_details = (error.details or {}).get("diagnostics")
            runtime_recovery_attempted = False
            runtime_recovery_succeeded = False
            outcome_unknown = (
                error.code == GenerateErrorCode.OUTCOME_UNKNOWN
                or (error.details or {}).get("request_may_have_executed") is True
            )
            if outcome_unknown:
                # Publish the ambiguity before the queue coordinator decides recovery.
                # A prior in-flight stall escalation counts against that incident's budget.
                ports.mark_not_ready()
                managed_stall_escalation = self._active_managed_stall_escalation
                recovery_already_in_progress = bool(
                    managed_stall_escalation and managed_stall_escalation.is_set()
                )
                runtime_recovery_attempted = recovery_already_in_progress
                should_recover = False
                recovery_reason: str | None = "generation_outcome_unknown"
                logger.warning(
                    "Generation outcome is unknown for stage=%s; recovery_already_in_progress=%s; "
                    "the POST will not be replayed",
                    stage,
                    recovery_already_in_progress,
                )
            else:
                should_recover, recovery_reason = ports.should_recover(
                    stage=stage,
                    error=error,
                    diagnostics=diag_details if isinstance(diag_details, dict) else None,
                )
            if should_recover and not recovery_attempted:
                recovered = ports.recover(
                    stage=stage,
                    reason=recovery_reason or "request_connection_failure",
                )
                if recovered:
                    logger.warning(
                        "Executor recovered WebUI for stage=%s reason=%s; retrying request once",
                        stage,
                        recovery_reason,
                    )
                    return self._generate_with_recovery(
                        stage,
                        payload,
                        recovery_attempted=True,
                    )
            logger.error(
                "generate_images failed for %s (%s): %s",
                stage,
                error.code,
                error.message,
            )
            stage_error = PipelineStageError(error)
            request_summary = diag_details.get("request_summary") if diag_details else None
            envelope_context: dict[str, Any] = {
                "error_code": error.code.value,
                "recovery_attempted": (
                    recovery_attempted or should_recover or runtime_recovery_attempted
                ),
                "recovery_reason": recovery_reason,
                "recovery_succeeded": runtime_recovery_succeeded,
                "recovery_attempt_count": (
                    1 if (recovery_attempted or should_recover or runtime_recovery_attempted) else 0
                ),
            }
            if diag_details:
                envelope_context["diagnostics"] = diag_details
                if request_summary:
                    envelope_context.update(
                        {
                            "webui_endpoint": request_summary.get("endpoint"),
                            "webui_stage": request_summary.get("stage"),
                            "webui_method": request_summary.get("method"),
                            "webui_status": request_summary.get("status"),
                            "webui_session_id": request_summary.get("session_id"),
                        }
                    )
                    response_snippet = request_summary.get("response_snippet")
                    if response_snippet:
                        envelope_context["webui_response_snippet"] = response_snippet
                envelope_context["webui_unavailable"] = diag_details.get("webui_unavailable")
            tail_data = ports.webui_tail()
            if tail_data:
                envelope_context.update(
                    {
                        "webui_stdout_tail": tail_data.get("stdout_tail"),
                        "webui_stderr_tail": tail_data.get("stderr_tail"),
                        "webui_pid": tail_data.get("pid"),
                        "webui_running": tail_data.get("running"),
                    }
                )
            if diag_details and diag_details.get("crash_suspected"):
                extra_context: dict[str, Any] = {"diagnostics": diag_details}
                if request_summary:
                    extra_context["request_summary"] = request_summary
                try:
                    ports.diagnostics_service().build_async(
                        reason="webui_crash_suspected",
                        extra_context=extra_context,
                        webui_tail=tail_data,
                    )
                    logger.info("Triggered WebUI crash diagnostics bundle")
                except Exception:  # noqa: BLE001 - the bundle is extra evidence; the stage error still goes out
                    logger.debug("Failed to schedule WebUI diagnostics bundle", exc_info=True)
            envelope = wrap_exception(
                stage_error,
                subsystem="executor",
                stage=stage,
                context=envelope_context,
            )
            log_with_ctx(
                logger,
                logging.ERROR,
                f"generate_images failed for {stage} ({error.code}): {error.message}",
                ctx=LogContext(subsystem="executor"),
                extra_fields={"error_envelope": serialize_envelope(envelope)},
            )
            raise stage_error
        # Convert GenerateResult to dict for compatibility with existing code
        result = outcome.result
        return {
            "images": result.images,
            "info": result.info,
            "stage": result.stage,
            "timings": result.timings,
        }

    def poll_progress_loop(
        self,
        stop_event: threading.Event,
        poll_interval: float,
        progress_callback: Any | None,
        stage_label: str,
        stall_detected_event: threading.Event | None = None,
        cancel_token: Any | None = None,
        managed_stall_escalation_event: threading.Event | None = None,
    ) -> None:
        """
        Background thread that polls WebUI for progress.

        Emits a warning after PROGRESS_STALL_THRESHOLD_SEC without meaningful
        progress, then sends at most one interrupt at the stage hard threshold
        measured from that same last-meaningful-progress timestamp.

        ADetailer's nominal completed sampling signal enters extension-active
        work, not response completion. Only a new generation marker returns it
        to sampling checks; the original POST's transport timeout remains its bound.
        """
        ports = self._ports
        highest_progress = 0.0
        last_progress_time = ports.monotonic()
        last_current_step: int | None = None
        last_active_generation_marker: str | None = None
        last_stall_log_time: float = 0.0
        interrupt_sent: bool = False
        stall_interrupt_time: float | None = None
        escalation_attempted: bool = False
        latest_progress: float = 0.0
        latest_current_step: int | None = None
        latest_total_steps: int | None = None
        completion_response_threshold = ports.stall_limits().response_sec
        progress_phase = "sampling"

        def escalate_if_due(now: float) -> None:
            nonlocal escalation_attempted
            if (
                stall_interrupt_time is None
                or escalation_attempted
                or (now - stall_interrupt_time) < ports.stall_limits().interrupt_grace_sec
            ):
                return

            escalation_attempted = True
            seconds_since_progress = max(0.0, now - last_progress_time)
            grace_elapsed = max(0.0, now - stall_interrupt_time)
            manager = ports.process_manager()
            owns_running_process = bool(
                manager is not None
                and getattr(manager, "owns_process", False)
                and manager.is_running()
            )
            if owns_running_process:
                if managed_stall_escalation_event is not None:
                    managed_stall_escalation_event.set()
                logger.error(
                    "Managed WebUI generation remained wedged after interrupt grace; "
                    "restarting tracked process stage=%s job_id=%s grace=%.1fs",
                    stage_label,
                    ports.job_id(),
                    grace_elapsed,
                )
                with ports.image_performance().operation(
                    "managed_runtime_recovery",
                    "managed_generation_stall",
                ) as evidence:
                    recovered = manager.restart_webui(wait_ready=True, max_attempts=1)
                    evidence["outcome"] = "completed" if recovered else "failed"
                return

            status_data = {
                "event": EXTERNAL_WEBUI_STALL_ACTION_REQUIRED,
                "job_id": ports.job_id(),
                "current_stage": stage_label,
                "stage_detail": "external_webui_stall_action_required",
                "stage_index": ports.stage_index(),
                "total_stages": len(ports.stage_chain()) if ports.stage_chain() else 1,
                "progress": latest_progress,
                "eta_seconds": None,
                "started_at": ports.stage_started_at(),
                "actual_seed": ports.actual_seed(),
                "current_step": latest_current_step or 0,
                "total_steps": latest_total_steps or 0,
                "seconds_since_meaningful_progress": seconds_since_progress,
                "interrupt_sent": True,
                "interrupt_timestamp": stall_interrupt_time,
                "grace_elapsed": grace_elapsed,
                "recovery_mode": "external_manual",
                "action": _EXTERNAL_STALL_ACTION,
            }
            logger.error(
                "%s stage=%s job_id=%s progress=%.3f step=%s/%s "
                "seconds_since_meaningful_progress=%.1f grace_elapsed=%.1f",
                EXTERNAL_WEBUI_STALL_ACTION_REQUIRED,
                stage_label,
                ports.job_id(),
                latest_progress,
                latest_current_step,
                latest_total_steps,
                seconds_since_progress,
                grace_elapsed,
            )
            ports.emit_status(status_data)

        poll_failure_logged = False

        while not stop_event.is_set():
            try:
                cancel_requested = bool(
                    cancel_token
                    and getattr(cancel_token, "is_cancelled", None)
                    and cancel_token.is_cancelled()
                )
                if cancel_requested:
                    if not interrupt_sent:
                        ports.client().interrupt()
                        interrupt_sent = True
                    stop_event.wait(poll_interval)
                    continue
                info = ports.client().get_progress(skip_current_image=True)

                if info is None:
                    # Idle does not prove ADetailer's extension chain has returned.
                    # Reset stall tracking so a fresh generation starting from 0%
                    # is not pre-judged as stalled by stale counters.
                    if last_active_generation_marker is not None or interrupt_sent:
                        logger.debug(
                            "Poll loop: WebUI idle signal received for %s — resetting stall state",
                            stage_label,
                        )
                    if (
                        stall_interrupt_time is None
                        and progress_phase != "adetailer_extension_active"
                    ):
                        last_current_step = None
                        last_active_generation_marker = None
                        interrupt_sent = False
                        highest_progress = 0.0
                        progress_phase = "sampling"
                        last_stall_log_time = 0.0
                        last_progress_time = ports.monotonic()
                    else:
                        # Idle progress after an interrupt does not prove the
                        # original blocking POST has returned. Preserve this
                        # exact request's grace clock until the caller sets the
                        # stop event on request completion. In extension-active state
                        # this is a no-op unless a real interrupt already occurred.
                        escalate_if_due(ports.monotonic())
                else:
                    observed_progress = max(
                        0.0, min(1.0, float(getattr(info, "progress", 0.0) or 0.0))
                    )
                    raw_current_step: Any = getattr(info, "current_step", None)
                    raw_total_steps: Any = getattr(info, "total_steps", None)
                    try:
                        current_step = int(raw_current_step)
                        total_steps = int(raw_total_steps)
                    except (TypeError, ValueError):
                        current_step = None
                        total_steps = None
                    if (
                        current_step is None
                        or total_steps is None
                        or total_steps <= 0
                        or current_step < 0
                        or current_step > total_steps
                    ):
                        current_step = None
                        total_steps = None

                    state = getattr(info, "state", None)
                    active_generation_marker = None
                    if isinstance(state, Mapping):
                        # WebUI's timestamp is minted for each new generation;
                        # job is retained as a compatibility fallback.
                        marker = state.get("job_timestamp") or state.get("job")
                        if marker:
                            active_generation_marker = str(marker).strip() or None
                    newer_active_generation = bool(
                        active_generation_marker
                        and active_generation_marker != last_active_generation_marker
                    )
                    if active_generation_marker:
                        last_active_generation_marker = active_generation_marker
                    if newer_active_generation:
                        highest_progress = 0.0
                        last_current_step = None
                        progress_phase = "sampling"
                        logger.info(
                            "[executor/progress-marker] stage=%s job_id=%s marker=%r "
                            "timestamp_utc=%s progress=%.3f step=%s/%s",
                            stage_label,
                            ports.job_id(),
                            active_generation_marker,
                            datetime.utcnow().isoformat() + "Z",
                            observed_progress,
                            current_step,
                            total_steps,
                        )

                    progress_advanced = observed_progress > highest_progress
                    step_advanced = bool(
                        current_step is not None
                        and (last_current_step is None or current_step > last_current_step)
                    )
                    meaningful_progress = (
                        newer_active_generation or progress_advanced or step_advanced
                    )
                    current_progress = max(highest_progress, observed_progress)
                    eta_relative = getattr(info, "eta_relative", None)
                    eta_seconds = (
                        float(eta_relative)
                        if eta_relative is not None and eta_relative > 0
                        else None
                    )
                    if meaningful_progress:
                        highest_progress = max(highest_progress, observed_progress)
                        current_progress = highest_progress
                        last_progress_time = ports.monotonic()
                        last_stall_log_time = 0.0
                        interrupt_sent = False
                        stall_interrupt_time = None
                        escalation_attempted = False
                        if current_step is not None:
                            last_current_step = max(
                                last_current_step
                                if last_current_step is not None
                                else current_step,
                                current_step,
                            )
                        latest_progress = current_progress
                        latest_current_step = current_step
                        latest_total_steps = total_steps

                        ports.note_generation_progress(highest_progress)

                        # Extract actual seed if available
                        if hasattr(info, "seed") and info.seed is not None:
                            ports.note_actual_seed(info.seed)

                        if progress_callback:
                            # Convert 0-1 to percentage
                            percent = highest_progress * 100.0
                            eta = eta_seconds
                            progress_callback(percent, eta, current_step, total_steps)

                    # Keep runtime activity alive on every healthy progress poll,
                    # not only when the percent advances.
                    if ports.status_callback() and ports.job_id():
                        stage_start = ports.stage_started_at()
                        if isinstance(stage_start, datetime):
                            elapsed = max(
                                (datetime.utcnow() - stage_start).total_seconds(),
                                0.0,
                            )
                        else:
                            elapsed = 0.0

                        # If no ETA from WebUI, estimate from observed progress.
                        if eta_seconds is None and current_progress > 0.01:
                            total_estimated = elapsed / current_progress
                            eta_seconds = max(total_estimated - elapsed, 0.0)

                        status_data = {
                            "job_id": ports.job_id(),
                            "current_stage": stage_label,
                            "stage_detail": None,
                            "stage_index": ports.stage_index(),
                            "total_stages": len(ports.stage_chain()) if ports.stage_chain() else 1,
                            "progress": current_progress,
                            "eta_seconds": eta_seconds,
                            "started_at": ports.stage_started_at(),
                            "actual_seed": ports.actual_seed(),
                            "current_step": getattr(info, "current_step", 0),
                            "total_steps": getattr(info, "total_steps", 0),
                        }
                        ports.emit_status(status_data)

                    # A runner heartbeat proves the poll path is alive.  Only
                    # meaningful WebUI generation progress advances this clock.
                    elapsed_since_progress = ports.monotonic() - last_progress_time
                    completed_steps = bool(
                        current_step is not None
                        and total_steps is not None
                        and current_step >= total_steps
                    )
                    if progress_phase == "sampling" and (
                        completed_steps or highest_progress >= 0.99
                    ):
                        progress_phase = (
                            "adetailer_extension_active"
                            if stage_label == "adetailer"
                            else "response_completion"
                        )
                        logger.info(
                            "[executor/progress-phase] stage=%s job_id=%s phase=%s "
                            "timestamp_utc=%s monotonic=%.6f",
                            stage_label,
                            ports.job_id(),
                            progress_phase,
                            datetime.utcnow().isoformat() + "Z",
                            ports.monotonic(),
                        )
                    ordinary_generation_active = (
                        highest_progress > 0 and progress_phase == "sampling"
                    )
                    effective_hard_threshold = ports.stall_limits().interrupt_by_stage.get(
                        stage_label, ports.stall_limits().interrupt_sec
                    )
                    warning_due = (
                        ordinary_generation_active
                        and elapsed_since_progress >= ports.stall_limits().warning_sec
                    )
                    hard_interrupt_due = (
                        ordinary_generation_active
                        and elapsed_since_progress >= effective_hard_threshold
                    )
                    completion_stalled = (
                        elapsed_since_progress >= completion_response_threshold
                        and (progress_phase == "response_completion")
                    )
                    if warning_due or hard_interrupt_due or completion_stalled:
                        now = ports.monotonic()
                        interrupt_threshold = (
                            0.0 if completion_stalled else effective_hard_threshold
                        )

                        # Throttle log to once per 30s instead of every poll interval
                        if now - last_stall_log_time >= 30.0:
                            if completion_stalled:
                                logger.warning(
                                    "WebUI completion stall: stage=%s job_id=%s progress=%.1f%% "
                                    "step=%s/%s age=%.1fs warning_threshold=%.1fs hard=%.1fs "
                                    "interrupt_sent=%s",
                                    stage_label,
                                    ports.job_id(),
                                    highest_progress * 100,
                                    current_step,
                                    total_steps,
                                    elapsed_since_progress,
                                    completion_response_threshold,
                                    interrupt_threshold,
                                    interrupt_sent,
                                )
                            else:
                                logger.warning(
                                    "WebUI generation stall: stage=%s job_id=%s progress=%.1f%% "
                                    "step=%s/%s age=%.1fs reason=%s warning_due=%s "
                                    "warning_threshold=%.1fs hard=%.1fs interrupt_sent=%s",
                                    stage_label,
                                    ports.job_id(),
                                    highest_progress * 100,
                                    current_step,
                                    total_steps,
                                    elapsed_since_progress,
                                    (
                                        "stage-hard-threshold"
                                        if hard_interrupt_due and not warning_due
                                        else "warning-threshold"
                                    ),
                                    warning_due,
                                    ports.stall_limits().warning_sec,
                                    interrupt_threshold,
                                    interrupt_sent,
                                )
                            last_stall_log_time = now

                        if stall_detected_event:
                            stall_detected_event.set()

                        # The hard threshold is measured from last meaningful
                        # generation progress, never from warning detection.
                        if elapsed_since_progress >= interrupt_threshold and not interrupt_sent:
                            if completion_stalled:
                                logger.error(
                                    "PR-HARDEN-004: Completion stall for %s exceeded %.0fs — sending interrupt to WebUI",
                                    stage_label,
                                    completion_response_threshold,
                                )
                            else:
                                logger.error(
                                    "PR-HARDEN-004: Stall for %s exceeded %.0fs — sending interrupt to WebUI",
                                    stage_label,
                                    interrupt_threshold,
                                )
                            ports.client().interrupt()
                            interrupt_sent = True
                            stall_interrupt_time = ports.monotonic()

                    if stall_interrupt_time is not None:
                        escalate_if_due(ports.monotonic())

            except Exception:  # noqa: BLE001 - one bad poll must not end the watch over a running request
                if not poll_failure_logged:
                    poll_failure_logged = True
                    logger.warning(
                        "Progress polling failed for job %s; cancel and stall handling may not act while this lasts",
                        ports.job_id(),
                        exc_info=True,
                    )

            # Wait for next poll or stop signal
            stop_event.wait(poll_interval)

    def generate_images_with_progress(
        self,
        stage: str,
        payload: dict[str, Any],
        *,
        poll_interval: float = 0.5,
        progress_callback: Any | None = None,
        stage_label: str | None = None,
        cancel_token: Any | None = None,
    ) -> dict[str, Any] | None:
        """
        Call generation endpoint with concurrent progress polling.

        PR-HARDEN-004: Always starts progress polling for stall detection,
        even when no progress_callback is provided.
        """

        ports = self._ports
        if stage_label is None:
            stage_label = stage
        # A cancel that arrived while the stage was preparing (model load, module switch) dispatches nothing.
        ports.ensure_not_cancelled(cancel_token, f"{stage_label} dispatch")

        stop_event = threading.Event()
        stall_detected_event = threading.Event()
        managed_stall_escalation_event = threading.Event()
        poll_future: Future[None] | None = None
        poll_executor: ThreadPoolExecutor | None = None

        try:
            # PR-HARDEN-004: ALWAYS start polling for stall detection
            poll_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="progress_poll")
            poll_future = poll_executor.submit(
                ports.poll_loop(),
                stop_event,
                poll_interval,
                progress_callback,  # May be None - that's fine
                stage_label,
                stall_detected_event,
                cancel_token,
                managed_stall_escalation_event,
            )

            # Make the actual generation request (blocking)
            self._active_managed_stall_escalation = managed_stall_escalation_event
            self._dispatch_cancel_token = cancel_token
            try:
                response = ports.generate_images(stage, payload)
                logger.info(
                    "[executor/response] stage=%s job_id=%s timestamp_utc=%s monotonic=%.6f "
                    "watchdog_stall=%s",
                    stage_label,
                    ports.job_id(),
                    datetime.utcnow().isoformat() + "Z",
                    ports.monotonic(),
                    stall_detected_event.is_set(),
                )
            except Exception as exc:
                if managed_stall_escalation_event.is_set():
                    if (
                        isinstance(exc, PipelineStageError)
                        and exc.error.code == GenerateErrorCode.OUTCOME_UNKNOWN
                    ):
                        raise
                    raise PipelineStageError(
                        GenerateError(
                            code=GenerateErrorCode.OUTCOME_UNKNOWN,
                            message=(
                                "WebUI was restarted after a generation stall. The request may "
                                "have executed, so StableNew did not automatically submit it again."
                            ),
                            stage=stage,
                            details={
                                "recovery_classification": "managed_generation_stall",
                                "request_may_have_executed": True,
                            },
                        )
                    ) from exc
                raise
            if managed_stall_escalation_event.is_set():
                raise PipelineStageError(
                    GenerateError(
                        code=GenerateErrorCode.OUTCOME_UNKNOWN,
                        message=(
                            "WebUI was restarted after a generation stall. The request may have "
                            "executed, so StableNew did not automatically submit it again."
                        ),
                        stage=stage,
                        details={
                            "recovery_classification": "managed_generation_stall",
                            "request_may_have_executed": True,
                        },
                    )
                )
            ports.ensure_not_cancelled(cancel_token, f"{stage_label} generation")

            # Check if stall was detected during generation
            if stall_detected_event.is_set():
                logger.warning(
                    "PR-HARDEN-004: Generation for %s completed but stall was detected during execution",
                    stage_label,
                )

            return response

        finally:
            # Stop polling
            stop_event.set()
            if poll_future:
                try:
                    poll_future.result(timeout=1.0)
                except Exception:  # noqa: BLE001 - a slow or failed poll thread never costs the picture
                    logger.warning(
                        "Progress poll thread for job %s did not finish cleanly",
                        ports.job_id(),
                        exc_info=True,
                    )
            if poll_executor is not None:
                poll_executor.shutdown(wait=True, cancel_futures=True)
            if self._active_managed_stall_escalation is managed_stall_escalation_event:
                self._active_managed_stall_escalation = None
            self._dispatch_cancel_token = None
