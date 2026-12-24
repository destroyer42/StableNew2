"""API client for Stable Diffusion WebUI"""

from __future__ import annotations

import json
import logging
import random
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import requests
from requests.adapters import HTTPAdapter

from src.api.dispatch_tracking import tracked_request
from src.api.forge_model_residency import observe_response
from src.api.healthcheck import (
    clear_readiness_failure_state,
    get_readiness_failure_state,
    wait_for_webui_ready,
)
from src.api.types import GenerateError, GenerateErrorCode, GenerateOutcome, GenerateResult
from src.api.webui_runtime_identity import WebUIRuntimeIdentity, probe_runtime_identity
from src.utils import LogContext, get_logger, log_with_ctx
from src.utils.api_failure_store_v2 import record_api_failure
from src.utils.config import ConfigManager
from src.utils.retry_policy_v2 import (
    ADETAILER_RETRY_POLICY,
    IMG2IMG_RETRY_POLICY,
    STAGE_RETRY_POLICY,
    TXT2IMG_RETRY_POLICY,
    UPSCALE_RETRY_POLICY,
    RetryPolicy,
)

logger = get_logger(__name__)


@dataclass
class ProgressInfo:
    """Progress information from WebUI /sdapi/v1/progress endpoint."""

    progress: float  # 0.0 to 1.0
    eta_relative: float  # Seconds remaining
    current_step: int | None
    total_steps: int | None
    current_image: str | None
    state: dict[str, Any]

    @classmethod
    def from_response(cls, data: dict[str, Any]) -> ProgressInfo:
        """Parse from WebUI response."""
        state = data.get("state", {})
        return cls(
            progress=float(data.get("progress", 0.0)),
            eta_relative=float(data.get("eta_relative", 0.0)),
            current_step=state.get("sampling_step"),
            total_steps=state.get("sampling_steps"),
            current_image=data.get("current_image"),
            state=state,
        )


@dataclass(frozen=True)
class WebUIDefaultsOutcome:
    """What a best-effort WebUI options write actually did.

    ``applied`` lists options the WebUI acknowledged; ``unsupported`` lists options it does not
    advertise and were therefore left unchanged. ``skipped_reason`` (no request sent) and
    ``error`` (a request failed, effective values unverified) are mutually exclusive.
    """

    applied: tuple[str, ...] = ()
    unsupported: tuple[str, ...] = ()
    skipped_reason: str | None = None
    error: str | None = None


POOL_CONNECTIONS = 20
POOL_MAXSIZE = 20
POOL_BLOCK = True
DEFAULT_CONNECT_TIMEOUT = 3.0
DEFAULT_READ_TIMEOUT = 60.0
OPTIONS_POST_MIN_INTERVAL = 6.0
UPSCALE_SINGLE_IMAGE_TIMEOUT = 300.0
RESOURCE_ENDPOINT_RETRY_COOLDOWN_SEC = 15.0
#: After a read-only request is refused (nothing is listening), further GETs fail at once for this long. A refused
#: loopback connection costs ~2 s per attempt on Windows, and the GUI makes many resource GETs while the managed
#: WebUI is still starting. Cleared on any success and when the backend is proven ready.
CONNECTION_REFUSED_CIRCUIT_SEC = 15.0
RESOURCE_STARTUP_GRACE_SEC = 30.0
DEFAULT_SCHEDULERS: tuple[str, ...] = (
    "Normal",
    "Karras",
    "Exponential",
    "SGM Uniform",
    "Simple",
    "DDIM Uniform",
    "Beta",
    "Linear",
    "Cosine",
)
_STARTUP_GRACE_ENDPOINTS = {
    "/sdapi/v1/sd-models",
    "/sdapi/v1/sd-vae",
    "/sdapi/v1/sd-modules",
    "/sdapi/v1/samplers",
    "/sdapi/v1/schedulers",
    "/sdapi/v1/upscalers",
    "/sdapi/v1/hypernetworks",
    "/sdapi/v1/scripts",
}

_NONRETRYABLE_HTTP_500_MARKERS = (
    "cuda error: out of memory",
    "cuda out of memory",
    "outofmemoryerror",
)

# Generation POSTs remain bounded, but legitimate high-resolution work can outlive
# a short response timeout.  The executor owns the earlier 60s/90s no-progress
# warning/interrupt path; an ambiguous response timeout must not create a replay.
DEFAULT_GENERATION_TIMEOUT = 600.0
PROGRESS_STALL_THRESHOLD_SEC = 60.0  # If no progress update for this long, consider stalled
STALL_INTERRUPT_THRESHOLD_SEC = 90.0  # After this long with no progress, interrupt WebUI generation


def normalize_scheduler_names(data: Any) -> list[str]:
    """Normalize supported WebUI scheduler response shapes."""
    if not isinstance(data, (list, tuple)):
        return []

    seen: set[str] = set()
    names: list[str] = []
    for entry in data:
        value: Any = entry
        if isinstance(entry, Mapping):
            value = entry.get("name")
            if not isinstance(value, str) or not value.strip():
                value = entry.get("label")
        if not isinstance(value, str):
            continue
        name = value.strip()
        if not name:
            continue
        if name.lower() in {
            "karras",
            "exponential",
            "normal",
            "simple",
            "beta",
            "linear",
            "cosine",
        }:
            name = name.capitalize()
        dedupe_key = name.casefold()
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        names.append(name)
    return names


def _log_scheduler_fallback(reason: BaseException | str) -> None:
    failure_type = type(reason).__name__ if isinstance(reason, BaseException) else "InvalidResponse"
    detail = str(reason)
    logger.warning(
        "WebUI resource refresh failed resource=schedulers failure_type=%s reason=%s fallback_used=yes",
        failure_type,
        detail,
    )


class WebUIUnavailableError(Exception):
    """Raised when the WebUI cannot be reached after retrying a POST."""

    def __init__(
        self,
        endpoint: str,
        method: str,
        *,
        stage: str | None = None,
        reason: str | None = None,
        original_exception: Exception | None = None,
    ) -> None:
        message = f"WebUI unavailable for {method.upper()} {endpoint}"
        if stage:
            message = f"{message} (stage={stage})"
        if reason:
            message = f"{message} (reason={reason})"
        super().__init__(message)
        self.endpoint = endpoint
        self.method = method
        self.stage = stage
        self.reason = reason
        self.original_exception = original_exception


class WebUIGenerationOutcomeUnknownError(Exception):
    """A generation POST may have executed but its response was lost."""

    def __init__(
        self,
        *,
        endpoint: str,
        stage: str | None,
        original_exception: Exception,
        attempt_count: int,
    ) -> None:
        super().__init__(
            "WebUI stopped responding after generation was submitted. The request may have "
            "executed, so StableNew did not automatically submit it again. Use Replay to "
            "generate a new child job if needed."
        )
        self.endpoint = endpoint
        self.stage = stage
        self.original_exception = original_exception
        self.attempt_count = attempt_count
        self.request_may_have_executed = True


class WebUIPayloadValidationError(ValueError):
    """Raised when a payload cannot be serialized or violates safety checks."""


def _format_as_data_url(image_base64: str) -> str:
    if image_base64.startswith("data:"):
        return image_base64
    return f"data:image/png;base64,{image_base64}"


def _log_stage_failure(stage: str, error: str | Exception) -> None:
    log_with_ctx(
        logger,
        logging.ERROR,
        f"{stage.capitalize()} stage failure: {error}",
        ctx=LogContext(subsystem="api", stage=stage),
        extra_fields={"error": str(error)},
    )


# The one production identity of "a POST that makes the WebUI run a generation job" (ADetailer rides
# img2img; upscale uses the extras endpoint). Both the ambiguous-transport classifier (never replay a
# possibly-executed request) and the definite-HTTP-response rule (never replay a refused job) use it.
_GENERATION_POST_ENDPOINTS = frozenset(
    {
        "/sdapi/v1/txt2img",
        "/sdapi/v1/img2img",
        "/sdapi/v1/extra-single-image",
        # The StableNew companion's localized ADetailer operation samples, so it is never replayed either.
        "/stablenew/v1/adetailer/localized",
    }
)
#: Payload marker of the localized-only ADetailer operation (``src/pipeline/adetailer_localized.SCHEMA``).
LOCALIZED_ADETAILER_SCHEMA = "stablenew.adetailer-localized.v1"
DEFINITE_HTTP_RESPONSE_FAIL_FAST = "definite_http_response"


def _is_generation_post(*, method: str, endpoint: str) -> bool:
    return method.upper() == "POST" and endpoint.rstrip("/") in _GENERATION_POST_ENDPOINTS


def _is_connection_refused(exc: BaseException) -> bool:
    """True when ``exc`` (or anything it wraps) is a refused connection: no process is listening on the port."""

    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ConnectionRefusedError):
            return True
        if isinstance(current, OSError) and (
            getattr(current, "winerror", None) == 10061 or current.errno in (10061, 111, 61)
        ):
            return True
        following = current.__cause__ or current.__context__ or getattr(current, "reason", None)
        if not isinstance(following, BaseException):
            following = next(
                (arg for arg in getattr(current, "args", ()) if isinstance(arg, BaseException)),
                None,
            )
        current = following
    return False


def _is_ambiguous_generation_transport_failure(
    *, method: str, endpoint: str, exc: Exception
) -> bool:
    """Return true only for generation transport failures that may follow dispatch."""

    if not _is_generation_post(method=method, endpoint=endpoint):
        return False
    if isinstance(exc, requests.ConnectTimeout):
        return False
    return isinstance(exc, (requests.ConnectionError, requests.Timeout))


def _extract_http_500_application_signature(response_snippet: str | None) -> str:
    if not isinstance(response_snippet, str) or not response_snippet.strip():
        return ""
    try:
        parsed = json.loads(response_snippet)
    except Exception:
        return response_snippet.lower()
    if not isinstance(parsed, dict):
        return response_snippet.lower()
    parts = [
        str(parsed.get("error") or "").strip(),
        str(parsed.get("errors") or "").strip(),
        str(parsed.get("detail") or "").strip(),
        str(parsed.get("body") or "").strip(),
    ]
    return " | ".join(part for part in parts if part).lower()


class SDWebUIClient:
    """Client for interacting with Stable Diffusion WebUI API"""

    _option_keys: set[str] | None

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:7860",
        timeout: int | float = DEFAULT_GENERATION_TIMEOUT,  # PR-HARDEN-001: Reduced from 300s
        max_retries: int = 3,
        backoff_factor: float = 1.0,
        max_backoff: float = 30.0,
        jitter: float = 0.5,
        retry_callback: Callable[[str, int, int, str], None] | None = None,
        options_write_enabled: bool | None = None,
    ):
        """
        Initialize the SD WebUI API client.

        Args:
            base_url: Base URL of the SD WebUI API
            timeout: Request timeout in seconds
            max_retries: Maximum number of attempts for API requests
            backoff_factor: Base delay (in seconds) used for exponential backoff
            max_backoff: Maximum delay between retry attempts
            jitter: Maximum random jitter added to the backoff delay
        """
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max(1, max_retries)
        self.backoff_factor = max(0.0, backoff_factor)
        self.max_backoff = max(0.0, max_backoff)
        self.jitter = max(0.0, jitter)
        self._option_keys = None
        self.samplers: list[dict[str, Any]] = []
        self.upscalers: list[dict[str, Any]] = []
        self._retry_callback = retry_callback
        self._session = self._build_http_session()
        self._options_lock = threading.Lock()
        # "Never posted" is -inf, not 0.0: time.monotonic() is host uptime, so a 0.0 default would
        # throttle the very first /options write on a host that booted less than the interval ago.
        self._last_options_post_ts = float("-inf")
        self._options_min_interval_seconds = OPTIONS_POST_MIN_INTERVAL
        self._options_readiness_provider: Callable[[], bool] | None = None
        self._last_options_write_failure: str | None = None
        resolved_flag = (
            bool(options_write_enabled)
            if options_write_enabled is not None
            else bool(ConfigManager().get_setting("webui_options_write_enabled", False))
        )
        self._options_write_enabled = resolved_flag
        logger.debug(
            "WebUI options writes %s",
            "enabled" if self._options_write_enabled else "disabled (SafeMode)",
        )
        self._session_id = id(self._session)
        self._last_http_500_summary: dict[str, Any] | None = None
        self._resource_endpoint_cooldowns: dict[str, float] = {}
        self._connection_refused_until = 0.0
        self._startup_probe_grace_until = 0.0
        self._startup_probe_grace_logged: set[str] = set()

    def _build_http_session(self) -> requests.Session:
        session = requests.Session()
        adapter = HTTPAdapter(
            pool_connections=POOL_CONNECTIONS,
            pool_maxsize=POOL_MAXSIZE,
            pool_block=POOL_BLOCK,
        )
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        return session

    def _reset_http_session(self) -> None:
        old_session = getattr(self, "_session", None)
        self._session = self._build_http_session()
        self._session_id = id(self._session)
        if old_session is not None:
            try:
                old_session.close()
            except Exception as exc:
                logger.debug("Failed to close stale WebUI HTTP session: %s", exc)

    def close(self) -> None:
        """Close the shared HTTP session if still open."""

        try:
            self._session.close()
        except Exception as exc:
            logger.debug("Failed to close WebUI HTTP session: %s", exc)

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def check_connection(self, timeout: float | None = None) -> bool:
        """
        Lightweight health check for the WebUI API using the configured base URL.

        This wraps validate_webui_health so callers can probe connectivity using the
        same client instance without instantiating additional helpers.
        """
        effective_timeout = timeout if timeout is not None else min(self.timeout, 5.0)
        try:
            return wait_for_webui_ready(
                self.base_url, timeout=effective_timeout, poll_interval=0.25
            )
        except Exception:
            pass
        try:
            health = validate_webui_health(self.base_url, timeout=effective_timeout)
            if isinstance(health, dict):
                return bool(health.get("accessible"))
            return bool(health)
        except TypeError:
            # Older validate_webui_health implementations may not accept timeout.
            health = validate_webui_health(self.base_url)
            if isinstance(health, dict):
                return bool(health.get("accessible"))
            return bool(health)
        except Exception:
            return False

    def clear_runtime_failure_state(self) -> None:
        """Clear cached readiness and resource-endpoint failure state."""

        self._resource_endpoint_cooldowns.clear()
        self._connection_refused_until = 0.0
        clear_readiness_failure_state(self.base_url)

    def set_startup_probe_grace(self, duration_s: float = RESOURCE_STARTUP_GRACE_SEC) -> None:
        """Suppress noisy resource probes during expected WebUI startup."""

        duration = max(float(duration_s or 0.0), 0.0)
        if duration > 0.0:
            self._startup_probe_grace_until = max(
                self._startup_probe_grace_until,
                time.monotonic() + duration,
            )
        else:
            self._startup_probe_grace_until = 0.0
        self._startup_probe_grace_logged.clear()

    def clear_startup_probe_grace(self) -> None:
        self._startup_probe_grace_until = 0.0
        self._startup_probe_grace_logged.clear()

    def get_runtime_failure_state(self) -> dict[str, Any]:
        """Return current failure/backoff state for diagnostics and admission logic."""

        now = time.monotonic()
        cooldowns = {
            endpoint: round(until - now, 2)
            for endpoint, until in self._resource_endpoint_cooldowns.items()
            if until > now
        }
        return {
            "base_url": self.base_url,
            "resource_endpoint_cooldowns": cooldowns,
            "readiness": get_readiness_failure_state(self.base_url),
        }

    def get_progress_snapshot(self) -> dict[str, Any] | None:
        """Return raw progress payload even when idle, or None on error."""

        try:
            url = f"{self.base_url}/sdapi/v1/progress"
            response = self._session.get(
                url,
                params={"skip_current_image": "true"},
                timeout=(DEFAULT_CONNECT_TIMEOUT, 5.0),
            )
            if response.status_code != 200:
                return None
            data = response.json()
            if isinstance(data, dict):
                return data
        except Exception as exc:
            logger.debug("Progress snapshot failed: %s", exc)
        return None

    def _sleep(self, duration: float) -> None:
        """Sleep helper that can be overridden in tests."""

        time.sleep(duration)

    def apply_retry_policy(self, policy: RetryPolicy) -> None:
        """Configure base retry parameters from a policy."""

        self.max_retries = max(1, policy.max_attempts)
        self.backoff_factor = max(0.0, policy.base_delay_sec)
        self.max_backoff = max(0.0, policy.max_delay_sec)
        self.jitter = max(0.0, policy.jitter_frac)

    def _calculate_backoff(
        self,
        attempt: int,
        *,
        backoff_factor: float | None = None,
        max_backoff: float | None = None,
        jitter: float | None = None,
    ) -> float:
        """Calculate the backoff delay for a retry attempt."""

        base = self.backoff_factor if backoff_factor is None else max(0.0, backoff_factor)
        max_delay = self.max_backoff if max_backoff is None else max(0.0, max_backoff)
        jitter_frac = self.jitter if jitter is None else max(0.0, jitter)
        if base <= 0:
            return 0.0

        delay = base * (2**attempt)
        if max_delay > 0:
            delay = min(delay, max_delay)

        if jitter_frac > 0 and delay > 0:
            delay += random.uniform(0, jitter_frac)

        return delay

    def _resolve_timeout(self, timeout: float | tuple[float, float] | None) -> tuple[float, float]:
        """Return a (connect, read) timeout tuple."""

        candidate = self.timeout if timeout is None else timeout
        if isinstance(candidate, tuple):
            return candidate
        read_timeout = float(candidate)
        if read_timeout <= 0:
            read_timeout = DEFAULT_READ_TIMEOUT
        connect_timeout = (
            min(read_timeout, DEFAULT_CONNECT_TIMEOUT)
            if read_timeout > 0
            else DEFAULT_CONNECT_TIMEOUT
        )
        connect_timeout = max(connect_timeout, 0.1)
        return (connect_timeout, read_timeout)

    def _build_request_summary(
        self,
        *,
        endpoint: str,
        method: str,
        stage: str | None,
        status: int | None = None,
        response_snippet: str | None = None,
    ) -> dict[str, Any]:
        summary: dict[str, Any] = {
            "endpoint": endpoint,
            "stage": stage,
            "method": method.upper(),
            "session_id": self._session_id,
        }
        if status is not None:
            summary["status"] = status
        if response_snippet:
            summary["response_snippet"] = response_snippet
        return summary

    def _attach_diagnostics_context(
        self,
        exc: Exception,
        *,
        summary: dict[str, Any],
        webui_unavailable: bool,
        crash_suspected: bool,
        previous_http_error: dict[str, Any] | None = None,
        error_message: str | None = None,
    ) -> None:
        context: dict[str, Any] = {
            "request_summary": summary,
            "webui_unavailable": webui_unavailable,
            "crash_suspected": crash_suspected,
        }
        if previous_http_error:
            context["previous_http_error"] = previous_http_error
        if error_message:
            context["error_message"] = error_message
        exc.diagnostics_context = context

    def _classify_fail_fast_http_500(
        self,
        *,
        status_code: int | None,
        response_snippet: str | None,
    ) -> str | None:
        if status_code != 500:
            return None
        signature = _extract_http_500_application_signature(response_snippet)
        if any(marker in signature for marker in _NONRETRYABLE_HTTP_500_MARKERS):
            return "cuda_oom"
        return None

    def _perform_request(
        self,
        method: str,
        endpoint: str,
        *,
        timeout: float | None = None,
        max_retries: int | None = None,
        backoff_factor: float | None = None,
        stage: str | None = None,
        policy: RetryPolicy | None = None,
        ctx: LogContext | None = None,
        **kwargs: Any,
    ) -> requests.Response | None:
        """Perform an HTTP request with retry/backoff handling."""

        stage_key = (stage or "").lower() or None
        selected_policy = policy or (STAGE_RETRY_POLICY.get(stage_key) if stage_key else None)
        retries = (
            max_retries
            if max_retries is not None
            else (selected_policy.max_attempts if selected_policy else self.max_retries)
        )
        retries = max(1, retries)
        timeout_value = self._resolve_timeout(timeout)
        base_delay = (
            backoff_factor
            if backoff_factor is not None
            else (selected_policy.base_delay_sec if selected_policy else self.backoff_factor)
        )
        max_delay = selected_policy.max_delay_sec if selected_policy else self.max_backoff
        jitter_frac = selected_policy.jitter_frac if selected_policy else self.jitter
        url = f"{self.base_url}{endpoint}"
        last_exception: Exception | None = None
        attempts_made = 0
        is_get = method.upper() == "GET"
        if is_get:
            circuit_remaining = self._connection_refused_until - time.monotonic()
            if circuit_remaining > 0:
                logger.debug(
                    "GET %s skipped: connection refused moments ago (%.1fs left)",
                    url,
                    circuit_remaining,
                )
                raise requests.ConnectionError(
                    f"{url}: connection was refused moments ago; not retrying for {circuit_remaining:.1f}s"
                )

        context = ctx or LogContext(subsystem="api")
        if stage_key and not context.stage:
            context.stage = stage_key

        payload_capture = kwargs.get("json") or kwargs.get("data")
        if isinstance(payload_capture, dict):
            payload_capture = dict(payload_capture)

        json_payload = kwargs.get("json")
        payload_size_mb = 0.0
        if json_payload is not None:
            try:
                payload_json_str = json.dumps(json_payload, ensure_ascii=False)
                payload_size_mb = len(payload_json_str) / (1024 * 1024)
                # Log large payloads (over 10MB) as these may cause timeouts
                if payload_size_mb > 10.0:
                    log_with_ctx(
                        logger,
                        logging.WARNING,
                        f"Large payload detected for {method.upper()} {endpoint}: {payload_size_mb:.1f}MB",
                        ctx=context,
                        extra_fields={"payload_size_mb": payload_size_mb, "stage": stage_key},
                    )
                else:
                    logger.debug(
                        f"Payload size for {method.upper()} {endpoint}: {payload_size_mb:.1f}MB"
                    )
            except (TypeError, ValueError) as json_exc:
                raise WebUIPayloadValidationError(
                    f"Failed to serialize payload for {method.upper()} {endpoint}: {json_exc}"
                ) from json_exc

        def _log_api_failure(
            *, error_text: str, status: int | None = None, response_text: str | None = None
        ) -> None:
            record_api_failure(
                stage=stage_key,
                endpoint=endpoint,
                method=method,
                payload=payload_capture,
                status_code=status,
                response_text=response_text,
                error_message=error_text,
            )

        for attempt in range(retries):
            response: requests.Response | None = None
            try:
                attempts_made = attempt + 1
                response = self._session.request(
                    method.upper(),
                    url,
                    timeout=timeout_value,
                    **kwargs,
                )
                self._connection_refused_until = 0.0
                try:
                    response.raise_for_status()
                except requests.HTTPError as http_exc:
                    status_code = getattr(response, "status_code", None)
                    resp_text = getattr(response, "text", None)
                    truncated_text = (
                        resp_text[:4000] + ("..." if len(resp_text) > 4000 else "")
                        if resp_text
                        else None
                    )
                    summary = self._build_request_summary(
                        endpoint=endpoint,
                        method=method,
                        stage=stage_key,
                        status=status_code,
                        response_snippet=truncated_text,
                    )
                    self._attach_diagnostics_context(
                        http_exc,
                        summary=summary,
                        webui_unavailable=False,
                        crash_suspected=False,
                    )
                    fail_fast_reason = self._classify_fail_fast_http_500(
                        status_code=status_code,
                        response_snippet=truncated_text,
                    )
                    if fail_fast_reason is None and _is_generation_post(
                        method=method, endpoint=endpoint
                    ):
                        # The server answered: the job was dispatched and refused. Replaying it is
                        # not "retrying a lost request"; the caller decides what a failure means.
                        fail_fast_reason = DEFINITE_HTTP_RESPONSE_FAIL_FAST
                    if fail_fast_reason is not None:
                        http_exc.fail_fast_reason = fail_fast_reason
                    if (
                        status_code == 500
                        and method.upper() == "POST"
                        and endpoint.endswith("/txt2img")
                    ):
                        self._last_http_500_summary = dict(summary)
                    log_with_ctx(
                        logger,
                        logging.WARNING,
                        f"HTTPError {method.upper()} {url} status={status_code}: {http_exc}",
                        ctx=context,
                        extra_fields={
                            "response_text": truncated_text,
                            "timeout": timeout_value,
                            "session_id": self._session_id,
                        },
                    )
                    _log_api_failure(
                        error_text=str(http_exc),
                        status=status_code,
                        response_text=truncated_text,
                    )
                    raise
                self._last_http_500_summary = None
                return response
            except Exception as exc:  # noqa: BLE001 - broad to ensure retries
                if response is not None:
                    response.close()
                last_exception = exc
                failed_session_id = self._session_id
                existing_context = getattr(exc, "diagnostics_context", None)
                if existing_context and existing_context.get("request_summary"):
                    summary = existing_context["request_summary"]
                else:
                    status_code = getattr(response, "status_code", None) if response else None
                    response_snippet = None
                    if not isinstance(exc, requests.HTTPError):
                        response_snippet = str(exc)
                    summary = self._build_request_summary(
                        endpoint=endpoint,
                        method=method,
                        stage=stage_key,
                        status=status_code,
                        response_snippet=response_snippet,
                    )
                webui_unavailable = isinstance(exc, requests.ConnectionError)
                crash_suspected = webui_unavailable and bool(self._last_http_500_summary)
                if existing_context is None:
                    previous_summary = (
                        dict(self._last_http_500_summary) if crash_suspected else None
                    )
                    self._attach_diagnostics_context(
                        exc,
                        summary=summary,
                        webui_unavailable=webui_unavailable,
                        crash_suspected=crash_suspected,
                        previous_http_error=previous_summary,
                        error_message=str(exc),
                    )
                if crash_suspected:
                    self._last_http_500_summary = None
                attempt_index = attempt + 1
                will_retry = attempt < retries - 1
                refused = is_get and _is_connection_refused(exc)
                if refused:  # nothing is listening: retrying a read-only GET only burns time
                    self._connection_refused_until = (
                        time.monotonic() + CONNECTION_REFUSED_CIRCUIT_SEC
                    )
                    will_retry = False
                if _is_ambiguous_generation_transport_failure(
                    method=method,
                    endpoint=endpoint,
                    exc=exc,
                ):
                    self._reset_http_session()
                    outcome_unknown = WebUIGenerationOutcomeUnknownError(
                        endpoint=endpoint,
                        stage=stage_key,
                        original_exception=exc,
                        attempt_count=attempt_index,
                    )
                    self._attach_diagnostics_context(
                        outcome_unknown,
                        summary=summary,
                        webui_unavailable=False,
                        crash_suspected=False,
                        error_message=str(exc),
                    )
                    log_with_ctx(
                        logger,
                        logging.WARNING,
                        "Generation response lost after dispatch; refusing automatic POST replay",
                        ctx=context,
                        extra_fields={
                            "stage": stage_key,
                            "endpoint": endpoint,
                            "attempt": attempt_index,
                            "max_attempts": retries,
                            "original_error": type(exc).__name__,
                            "session_id": failed_session_id,
                            "replacement_session_id": self._session_id,
                        },
                    )
                    _log_api_failure(error_text=str(exc))
                    raise outcome_unknown from exc
                session_recycled = False
                fail_fast_reason = getattr(exc, "fail_fast_reason", None)
                if will_retry and isinstance(exc, (requests.ConnectionError, requests.Timeout)):
                    self._reset_http_session()
                    session_recycled = True
                log_with_ctx(
                    logger,
                    logging.WARNING,
                    f"Request {method.upper()} {url} attempt {attempt_index}/{retries} failed",
                    ctx=context,
                    extra_fields={
                        "error": str(exc),
                        "stage": stage_key,
                        "attempt": attempt_index,
                        "max_attempts": retries,
                        "timeout": timeout_value,
                        "session_id": failed_session_id,
                        "reuse_session": not session_recycled,
                        "replacement_session_id": self._session_id if session_recycled else None,
                        "fail_fast_reason": fail_fast_reason,
                    },
                )
                _log_api_failure(
                    error_text=str(exc),
                    response_text=str(getattr(exc, "response", "") or getattr(exc, "text", None)),
                )
                if fail_fast_reason is not None:
                    log_with_ctx(
                        logger,
                        logging.WARNING,
                        (
                            f"Request {method.upper()} {url} received a definite HTTP error "
                            f"response ({fail_fast_reason}); skipping retries"
                        ),
                        ctx=context,
                        extra_fields={
                            "stage": stage_key,
                            "attempt": attempt_index,
                            "max_attempts": retries,
                            "session_id": failed_session_id,
                        },
                    )
                    break
                if refused:
                    break
                if self._retry_callback:
                    try:
                        self._retry_callback(
                            stage=stage_key or stage or "api",
                            attempt_index=attempt_index,
                            max_attempts=retries,
                            reason=type(exc).__name__,
                        )
                    except Exception:
                        logger.debug("Retry callback failed", exc_info=True)
                if attempt >= retries - 1:
                    break

                delay = self._calculate_backoff(
                    attempt,
                    backoff_factor=base_delay,
                    max_backoff=max_delay,
                    jitter=jitter_frac,
                )
                if delay > 0:
                    self._sleep(delay)

        if last_exception is not None:
            log_with_ctx(
                logger,
                logging.ERROR,
                f"Request {method.upper()} {url} failed after {attempts_made or retries} attempts",
                ctx=context,
                extra_fields={
                    "error": str(last_exception),
                    "stage": stage_key,
                    "attempts": attempts_made or retries,
                },
            )
            if (
                stage_key
                and method.upper() == "POST"
                and isinstance(last_exception, (requests.ConnectionError, requests.Timeout))
            ):
                raise WebUIUnavailableError(
                    endpoint=url,
                    method=method.upper(),
                    stage=stage_key,
                    reason=str(last_exception),
                    original_exception=last_exception,
                )
            raise last_exception

        return None

    @contextmanager
    def _request_context(
        self,
        method: str,
        endpoint: str,
        *,
        timeout: float | None = None,
        max_retries: int | None = None,
        backoff_factor: float | None = None,
        stage: str | None = None,
        policy: RetryPolicy | None = None,
        ctx: LogContext | None = None,
        **kwargs: Any,
    ):
        """Context manager that closes responses after use."""
        response = tracked_request(self, method, endpoint)(
            timeout=timeout,
            max_retries=max_retries,
            backoff_factor=backoff_factor,
            stage=stage,
            policy=policy,
            ctx=ctx,
            **kwargs,
        )
        try:
            yield observe_response(response, endpoint, kwargs.get("json"))
        finally:
            if response is not None:
                response.close()

    def set_options_readiness_provider(self, provider: Callable[[], bool] | None) -> None:
        """Set a callable used to gate /options POST requests."""

        self._options_readiness_provider = provider

    @property
    def options_write_enabled(self) -> bool:
        """Expose whether SafeMode is allowing /options writes."""

        return self._options_write_enabled

    def set_options_write_enabled(self, enabled: bool) -> None:
        """Toggle whether /options POSTs are permitted."""

        self._options_write_enabled = bool(enabled)
        logger.info(
            "WebUI options writes %s",
            "enabled" if self._options_write_enabled else "disabled (SafeMode)",
        )

    @property
    def last_options_write_failure(self) -> str | None:
        """Return the reason the most recent options write was rejected."""

        return self._last_options_write_failure

    def _options_write_allowed(self) -> bool:
        return self._options_write_enabled

    def _options_readiness_ok(self) -> bool:
        provider = self._options_readiness_provider
        if provider is None:
            return True
        try:
            ready = bool(provider())
        except Exception as exc:
            logger.warning("Options readiness provider raised: %s", exc)
            return False
        if not ready:
            logger.debug("Skipping /options POST; readiness provider reports WebUI not ready")
        return ready

    def _options_throttle_allows(self) -> bool:
        now = time.monotonic()
        with self._options_lock:
            delta = now - self._last_options_post_ts
            if delta < self._options_min_interval_seconds:
                logger.debug("Skipping /options POST; throttled (%.2fs since last post)", delta)
                return False
            self._last_options_post_ts = now
        return True

    def _options_can_send(self) -> tuple[bool, str | None]:
        if not self._options_write_allowed():
            return False, "safe_mode"
        if not self._options_readiness_ok():
            return False, "readiness"
        if not self._options_throttle_allows():
            return False, "throttle"
        return True, None

    def _await_options_write_allowed(self) -> tuple[bool, str | None]:
        """Reserve one write, waiting only after a local throttle denial."""
        interval = float(self._options_min_interval_seconds)
        deadline = time.monotonic() + max(15.0, 2 * interval)
        poll_interval = min(0.5, max(0.01, interval / 4))
        can_send, reason = self._options_can_send()
        while reason == "throttle":
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False, "throttle_timeout"
            time.sleep(min(poll_interval, remaining))
            if time.monotonic() >= deadline:
                return False, "throttle_timeout"
            can_send, reason = self._options_can_send()
        return can_send, reason

    def _checkpoint_write_permission(self) -> tuple[bool, str | None]:
        return self._options_can_send()

    def _resource_endpoint_on_cooldown(self, endpoint: str) -> bool:
        until = self._resource_endpoint_cooldowns.get(endpoint, 0.0)
        now = time.monotonic()
        if until > now:
            logger.debug(
                "Skipping %s fetch; endpoint cooldown active for %.1fs",
                endpoint,
                until - now,
            )
            return True
        if until:
            self._resource_endpoint_cooldowns.pop(endpoint, None)
        return False

    def _resource_endpoint_startup_grace_active(self, endpoint: str) -> bool:
        if endpoint not in _STARTUP_GRACE_ENDPOINTS:
            return False
        now = time.monotonic()
        if self._startup_probe_grace_until <= now:
            return False
        if endpoint not in self._startup_probe_grace_logged:
            logger.info(
                "Deferring %s fetch during WebUI startup grace for %.1fs",
                endpoint,
                self._startup_probe_grace_until - now,
            )
            self._startup_probe_grace_logged.add(endpoint)
        return True

    def _mark_resource_endpoint_failed(self, endpoint: str) -> None:
        self._resource_endpoint_cooldowns[endpoint] = (
            time.monotonic() + RESOURCE_ENDPOINT_RETRY_COOLDOWN_SEC
        )

    def _clear_resource_endpoint_failure(self, endpoint: str) -> None:
        self._resource_endpoint_cooldowns.pop(endpoint, None)

    def _option_supports(self, key: str) -> bool:
        """Return True if the API advertises the given /options key."""

        keys = self._ensure_option_keys()
        return key in keys

    def _ensure_option_keys(self, *, refresh: bool = False) -> set[str]:
        """Fetch and cache the option keys from the API.

        An unreadable or unparseable listing returns an empty set and is not cached, so a
        transient failure is retried later instead of making every option look unsupported for
        the life of the client. ``refresh`` re-reads the listing: a restarted WebUI may advertise
        different options.
        """

        if self._option_keys is not None and not refresh:
            return self._option_keys

        with self._request_context("get", "/sdapi/v1/options", timeout=10) as response:
            if response is None:
                return set()

            try:
                data = response.json()
            except ValueError as exc:
                logger.warning(f"Failed to parse options metadata: {exc}")
                return set()

        self._option_keys = {str(k) for k in data.keys()}
        return self._option_keys

    def ensure_safe_upscale_defaults(
        self,
        max_img_mp: float = 8.0,
        max_tile: int = 768,
        max_overlap: int = 128,
    ) -> None:
        """
        Clamp WebUI's upscale defaults to safer ceilings.

        The method only moves values downward (toward safer limits) and skips
        the POST entirely when everything is already within range.
        """

        with self._request_context("get", "/sdapi/v1/options", timeout=10) as response:
            if response is None:
                return

            try:
                data = response.json()
            except ValueError as exc:
                logger.debug("ensure_safe_upscale_defaults: failed to parse options: %s", exc)
                return

        payload: dict[str, float | int] = {}
        changes: dict[str, tuple[float | int, float | int]] = {}

        if "img_max_size_mp" in data:
            try:
                current_mp = float(data.get("img_max_size_mp", max_img_mp))
            except (TypeError, ValueError):
                current_mp = max_img_mp
            if current_mp > max_img_mp:
                payload["img_max_size_mp"] = max_img_mp
                changes["img_max_size_mp"] = (current_mp, max_img_mp)

        for key in ("ESRGAN_tile", "DAT_tile"):
            if key not in data:
                continue
            try:
                current_tile = int(data.get(key, max_tile))
            except (TypeError, ValueError):
                current_tile = max_tile
            if current_tile > max_tile:
                payload[key] = max_tile
                changes[key] = (current_tile, max_tile)

        for key in ("ESRGAN_tile_overlap", "DAT_tile_overlap"):
            if key not in data:
                continue
            try:
                current_overlap = int(data.get(key, max_overlap))
            except (TypeError, ValueError):
                continue
            if current_overlap > max_overlap:
                payload[key] = max_overlap
                changes[key] = (current_overlap, max_overlap)

        if not payload:
            return

        can_send, reason = self._options_can_send()
        if not can_send:
            logger.debug("Skipping safe WebUI upscale defaults; reason=%s", reason)
            return

        with self._request_context(
            "post",
            "/sdapi/v1/options",
            json=payload,
            timeout=15,
        ) as response:
            if response is None:
                return

        summary = ", ".join(f"{name}={after}" for name, (_before, after) in changes.items())
        logger.info("Applied safe WebUI upscale defaults: %s", summary)

    def apply_upscale_performance_defaults(self) -> WebUIDefaultsOutcome:
        """
        Apply conservative tiling and resolution defaults to the WebUI options.

        These are SAFE defaults that prevent memory explosion during upscaling.
        Smaller tiles = less VRAM per chunk = more stable upscaling.

        Only options the WebUI advertises in ``/sdapi/v1/options`` are written. Forge refuses a
        write that names an option it lacks (``DAT_tile``) with HTTP 500, so one unknown key would
        leave every default unconfirmed. Options it does not advertise are left unchanged and
        reported in the returned outcome; when the listing cannot be read nothing is written.

        Best-effort: failures are logged and reported in the outcome but do not raise.
        """

        desired = {
            "img_max_size_mp": 8.0,  # 8 megapixels max (2828x2828) - safe for most GPUs
            "ESRGAN_tile": 768,  # 768px tiles = 589k pixels per tile (SAFE)
            "ESRGAN_tile_overlap": 64,  # Moderate overlap for quality
            "DAT_tile": 768,  # 768px tiles = 589k pixels per tile (SAFE)
            "DAT_tile_overlap": 64,  # Moderate overlap for quality
            "upscaling_max_images_in_cache": 4,  # Reduced cache to free memory
        }

        can_send, reason = self._options_can_send()
        if not can_send:
            logger.debug("Skipping upscale defaults; reason=%s", reason)
            return WebUIDefaultsOutcome(skipped_reason=reason or "unknown")

        try:
            advertised = self._ensure_option_keys(refresh=True)
        except Exception as exc:  # noqa: BLE001 - log and continue
            logger.warning(
                "Could not read WebUI options; upscale defaults were not written: %s", exc
            )
            return WebUIDefaultsOutcome(error=f"options_unreadable: {exc}")
        if not advertised:
            logger.warning("WebUI options listing was empty; upscale defaults were not written")
            return WebUIDefaultsOutcome(skipped_reason="options_unreadable")

        payload = {key: value for key, value in desired.items() if key in advertised}
        unsupported = tuple(key for key in desired if key not in advertised)
        if not payload:
            logger.warning(
                "WebUI advertises none of the upscale default options (%s); nothing written",
                ", ".join(unsupported),
            )
            return WebUIDefaultsOutcome(
                unsupported=unsupported, skipped_reason="no_supported_options"
            )

        try:
            with self._request_context(
                "post",
                "/sdapi/v1/options",
                json=payload,
                timeout=30,
            ) as response:
                if response is None:
                    raise RuntimeError("No response from /sdapi/v1/options")
        except Exception as exc:  # noqa: BLE001 - log and continue
            logger.warning(
                "Failed to apply WebUI upscale defaults (effective values unverified): %s", exc
            )
            return WebUIDefaultsOutcome(
                unsupported=unsupported, error=str(exc) or type(exc).__name__
            )

        logger.info(
            "Applied WebUI upscale defaults: %s%s",
            ", ".join(f"{key}={value}" for key, value in payload.items()),
            f" (not advertised by this WebUI, left unchanged: {', '.join(unsupported)})"
            if unsupported
            else "",
        )
        return WebUIDefaultsOutcome(applied=tuple(payload), unsupported=unsupported)

    def free_vram(
        self,
        unload_model: bool = False,
        force_gc: bool = True,
        refresh_checkpoints: bool = False,
        *,
        operation_evidence: dict[str, dict[str, Any]] | None = None,
    ) -> bool:
        """
        Free VRAM by unloading cached data.

        Useful between batch jobs to prevent memory exhaustion.

        Args:
            unload_model: If True, also unload the SD model (slower but frees more memory)
            force_gc: If True, also run Python garbage collection in the StableNew process
            refresh_checkpoints: If True, call WebUI's refresh-checkpoints endpoint.
                This is an aggressive maintenance operation and should not run on every job.
            operation_evidence: Optional observations that distinguish an endpoint response from local GC.

        Returns:
            True if successful, False otherwise
        """
        freed = False

        try:
            # First try the unload-checkpoint endpoint if available (A1111 1.6+)
            if unload_model:
                started = time.monotonic()
                acknowledged = False
                try:
                    with self._request_context(
                        "post",
                        "/sdapi/v1/unload-checkpoint",
                        timeout=30,
                    ) as response:
                        if response is not None:
                            logger.info("Unloaded SD model to free VRAM")
                            acknowledged = True
                            freed = True
                finally:
                    if operation_evidence is not None:
                        operation_evidence["unload_checkpoint"] = {
                            "outcome": "acknowledged" if acknowledged else "failed",
                            "duration_ms": round(max(0.0, time.monotonic() - started) * 1000, 3),
                        }

            if refresh_checkpoints:
                # refresh-checkpoints can hang under memory pressure; keep it opt-in and bounded.
                with self._request_context(
                    "post",
                    "/sdapi/v1/refresh-checkpoints",
                    timeout=5.0,
                    max_retries=1,
                ) as response:
                    if response is not None:
                        logger.info("Refreshed checkpoints to free VRAM caches")
                        freed = True

            # Optional: Force Python garbage collection
            if force_gc:
                started = time.monotonic()
                collected_ok = False
                try:
                    import gc

                    collected = gc.collect()
                    collected_ok = True
                    freed = True
                    if collected > 100:  # Only log if significant
                        logger.debug("Python GC freed %d objects", collected)
                except Exception:
                    pass
                finally:
                    if operation_evidence is not None:
                        operation_evidence["python_gc"] = {
                            "outcome": "completed" if collected_ok else "failed",
                            "duration_ms": round(max(0.0, time.monotonic() - started) * 1000, 3),
                        }

            return freed

        except Exception as exc:
            logger.debug("free_vram failed (non-fatal): %s", exc)
            return False

    def check_api_ready(self, max_retries: int = 5, retry_delay: float = 2.0) -> bool:
        """
        Check if the API is ready to accept requests.

        Args:
            max_retries: Maximum number of retry attempts
            retry_delay: Base delay in seconds for exponential backoff

        Returns:
            True if API is ready, False otherwise
        """
        try:
            with self._request_context(
                "get",
                "/sdapi/v1/sd-models",
                timeout=10,
                max_retries=max_retries,
                backoff_factor=retry_delay,
            ) as response:
                if response is None:
                    logger.error("SD WebUI API is not ready after max retries")
                    return False

                logger.info("SD WebUI API is ready")
                return True
        except requests.RequestException as exc:
            logger.warning("SD WebUI API readiness check failed: %s", exc)
            return False

    def txt2img(
        self, payload: dict[str, Any], *, raise_on_error: bool = False
    ) -> dict[str, Any] | None:
        """
        Generate image from text prompt.

        Args:
            payload: Request payload with generation parameters

        Returns:
            Response data including base64 encoded images
        """
        log_with_ctx(
            logger,
            logging.DEBUG,
            "[api/request] txt2img payload received",
            ctx=LogContext(subsystem="api", stage="txt2img"),
            extra_fields={
                "event": "txt2img_payload_received",
                "batch_size": payload.get("batch_size"),
                "n_iter": payload.get("n_iter"),
            },
        )
        try:
            with self._request_context(
                "post",
                "/sdapi/v1/txt2img",
                json=payload,
                stage="txt2img",
                policy=TXT2IMG_RETRY_POLICY,
            ) as response:
                if response is None:
                    return None

                try:
                    data = response.json()
                    # Log response size for diagnostics
                    response_size_mb = len(response.content) / (1024 * 1024)
                    if response_size_mb > 10.0:
                        logger.warning(f"Large txt2img response: {response_size_mb:.1f}MB")
                    else:
                        logger.debug(f"txt2img response size: {response_size_mb:.1f}MB")
                except ValueError as exc:
                    logger.error(f"txt2img response parsing failed: {exc}")
                    return None
        except Exception as exc:
            if raise_on_error:
                raise
            _log_stage_failure("txt2img", exc)
            return None

        # Log parameters returned by the API for correlation
        try:
            params = data.get("parameters")
            if not params:
                # Some servers return a JSON string in 'info'
                info = data.get("info")
                if isinstance(info, str) and info:
                    try:
                        params = json.loads(info)
                    except Exception:
                        params = None
            if isinstance(params, dict):
                logger.info(
                    "txt2img response params => steps=%s, sampler=%s, scheduler=%s, cfg=%s, size=%sx%s",
                    params.get("steps"),
                    params.get("sampler_name"),
                    params.get("scheduler") or params.get("scheduling"),
                    params.get("cfg_scale"),
                    params.get("width"),
                    params.get("height"),
                )
            else:
                logger.debug("txt2img response has no parameters field")
        except Exception:
            logger.debug("Failed to log txt2img response parameters", exc_info=True)

        logger.info(
            "txt2img completed successfully, generated %s images",
            len(data.get("images", [])),
        )
        return data

    def img2img(
        self,
        payload: dict[str, Any],
        *,
        policy: RetryPolicy | None = None,
        raise_on_error: bool = False,
    ) -> dict[str, Any] | None:
        """
        Refine image using img2img.

        Args:
            payload: Request payload with generation parameters and init image
            policy: Optional retry policy override (defaults to IMG2IMG_RETRY_POLICY)

        Returns:
            Response data including base64 encoded images
        """
        effective_policy = policy if policy is not None else IMG2IMG_RETRY_POLICY
        try:
            with self._request_context(
                "post",
                "/sdapi/v1/img2img",
                json=payload,
                stage="img2img",
                policy=effective_policy,
            ) as response:
                if response is None:
                    return None

                try:
                    data = response.json()
                    # Log response size for diagnostics
                    response_size_mb = len(response.content) / (1024 * 1024)
                    if response_size_mb > 10.0:
                        logger.warning(f"Large img2img response: {response_size_mb:.1f}MB")
                    else:
                        logger.debug(f"img2img response size: {response_size_mb:.1f}MB")
                except ValueError as exc:
                    logger.error(f"img2img response parsing failed: {exc}")
                    return None
        except Exception as exc:
            if raise_on_error:
                raise
            _log_stage_failure("img2img", exc)
            return None

        # Log parameters returned by the API for correlation
        try:
            params = data.get("parameters")
            if not params:
                info = data.get("info")
                if isinstance(info, str) and info:
                    try:
                        params = json.loads(info)
                    except Exception:
                        params = None
            if isinstance(params, dict):
                logger.info(
                    "img2img response params => steps=%s, denoise=%s, sampler=%s, scheduler=%s, size=%sx%s",
                    params.get("steps"),
                    params.get("denoising_strength"),
                    params.get("sampler_name"),
                    params.get("scheduler") or params.get("scheduling"),
                    params.get("width"),
                    params.get("height"),
                )
            else:
                logger.debug("img2img response has no parameters field")
        except Exception:
            logger.debug("Failed to log img2img response parameters", exc_info=True)

        logger.info("img2img completed successfully")
        return data

    def adetailer_localized(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        """Localized face/hand refinement through the StableNew companion extension (never a whole-image img2img).

        One POST with the fail-fast ADetailer policy; errors always propagate, so a runtime without the companion
        fails the stage instead of falling back. The companion's evidence (masks, source identity, versions) is
        returned under ``info["stablenew_localized"]`` and the refined image, when one exists, as ``images[0]``.
        """

        with self._request_context(
            "post",
            "/stablenew/v1/adetailer/localized",
            json=payload,
            stage="adetailer",
            policy=ADETAILER_RETRY_POLICY,
        ) as response:
            if response is None:
                return None
            data = response.json()
        if not isinstance(data, dict):
            return None
        image = data.pop("image", None)
        return {
            "images": [image] if image else [],
            "info": {
                "seed": data.get("seed"),
                "subseed": data.get("subseed"),
                "stablenew_localized": data,
            },
        }

    def interrogate(self, image_base64: str, *, model: str = "clip") -> str | None:
        """
        Generate a caption for an image using the WebUI interrogate endpoint.

        Args:
            image_base64: Base64 image data
            model: Interrogate backend, usually ``clip`` or ``deepdanbooru``

        Returns:
            Caption text, or None on failure
        """
        payload = {
            "image": _format_as_data_url(image_base64),
            "model": model or "clip",
        }
        try:
            with self._request_context(
                "post",
                "/sdapi/v1/interrogate",
                json=payload,
                stage="interrogate",
                timeout=30,
            ) as response:
                if response is None:
                    return None

                try:
                    data = response.json()
                except ValueError as exc:
                    logger.error("interrogate response parsing failed: %s", exc)
                    return None
        except Exception as exc:
            _log_stage_failure("interrogate", exc)
            return None

        caption = ""
        if isinstance(data, dict):
            caption = str(data.get("caption") or "").strip()
        if not caption:
            logger.warning("interrogate returned no caption")
            return None

        logger.info("interrogate completed successfully")
        return caption

    def upscale(
        self, payload: dict[str, Any], *, raise_on_error: bool = False
    ) -> dict[str, Any] | None:
        """
        Upscale image using extra-single-image endpoint.

        Args:
            payload: Request payload with image and upscaling parameters

        Returns:
            Response data including base64 encoded upscaled image
        """
        try:
            with self._request_context(
                "post",
                "/sdapi/v1/extra-single-image",
                json=payload,
                stage="upscale",
                policy=UPSCALE_RETRY_POLICY,
            ) as response:
                if response is None:
                    return None

                try:
                    data = response.json()
                except ValueError as exc:
                    logger.error(f"Upscale response parsing failed: {exc}")
                    return None
        except Exception as exc:
            if raise_on_error:
                raise
            _log_stage_failure("upscale", exc)
            return None

        logger.info("Upscaling completed successfully")
        return data

    #: Whether the extras endpoint applies the face restore visibilities (Forge accepts and ignores them).
    extras_face_restore_supported = True

    @contextmanager
    def scoped_upscaler_tile(self, tile_size: int) -> Iterator[str | None]:
        """Run the body with this upscaler tile size, then put the engine's own back.

        The extras endpoint takes no tile size, so the engine's option is written around the request. Yields ``None``
        when it applies, else why it does not; the body runs either way.
        """

        try:
            options = self.get_options()
        except (RuntimeError, ValueError, requests.RequestException) as exc:
            yield f"the engine's options could not be read ({exc})"
            return
        before = {key: options[key] for key in ("ESRGAN_tile", "DAT_tile") if key in options}
        if not before:
            yield "this engine has no tile size option"
            return
        if all(value == tile_size for value in before.values()):
            yield None
            return
        refused = self._write_tile_options(dict.fromkeys(before, tile_size))
        try:
            yield refused
        finally:
            # Also after a failed write: it may have reached the engine.
            if problem := self._write_tile_options(before):
                logger.warning(
                    "Could not put the engine's tile size back to %s: %s", before, problem
                )

    def _write_tile_options(self, values: dict[str, Any]) -> str | None:
        can_send, reason = self._await_options_write_allowed()
        if not can_send:
            return f"the engine's options may not be written now ({reason})"
        try:
            with self._request_context(
                "post", "/sdapi/v1/options", json=values, timeout=15
            ) as response:
                return None if response is not None else "the engine did not take the tile size"
        except (RuntimeError, requests.RequestException) as exc:
            return f"the engine did not take the tile size ({exc})"

    def upscale_images(
        self,
        images_base64: list[str],
        upscaler: str,
        upscaling_resize: float,
        gfpgan_visibility: float = 0.0,
        codeformer_visibility: float = 0.0,
        codeformer_weight: float = 0.5,
        timeout: float | None = None,
    ) -> list[str]:
        """Upscale several pictures in one request, in order. Raises unless every picture came back."""

        if unavailable := self._unavailable_upscaler_reason(upscaler):
            raise WebUIPayloadValidationError(unavailable)
        payload = {
            "resize_mode": 0,
            "upscaling_resize": upscaling_resize,
            "upscaler_1": upscaler,
            "imageList": [
                {"data": _format_as_data_url(image), "name": f"{index}.png"}
                for index, image in enumerate(images_base64)
            ],
            "gfpgan_visibility": gfpgan_visibility,
            "codeformer_visibility": codeformer_visibility,
            "codeformer_weight": codeformer_weight,
        }
        with self._request_context(
            "post",
            "/sdapi/v1/extra-batch-images",
            json=payload,
            stage="upscale",
            policy=UPSCALE_RETRY_POLICY,
            timeout=timeout or UPSCALE_SINGLE_IMAGE_TIMEOUT * len(images_base64),
        ) as response:
            data = response.json() if response is not None else {}
        images = data.get("images") if isinstance(data, dict) else None
        if not isinstance(images, list) or len(images) != len(images_base64):
            raise ValueError("the engine did not return one picture for each input")
        return images

    def upscale_image(
        self,
        image_base64: str,
        upscaler: str,
        upscaling_resize: float,
        gfpgan_visibility: float = 0.0,
        codeformer_visibility: float = 0.0,
        codeformer_weight: float = 0.5,
        timeout: float | None = None,
        *,
        raise_on_error: bool = False,
    ) -> dict[str, Any] | None:
        """
        Upscale image using extra upscalers with optional face restoration.

        Args:
            image_base64: Base64 encoded image
            upscaler: Name of the upscaler to use
            upscaling_resize: Scale factor
            gfpgan_visibility: GFPGAN strength (0.0-1.0)
            codeformer_visibility: CodeFormer strength (0.0-1.0)
            codeformer_weight: CodeFormer fidelity (0.0-1.0)

        Returns:
            Response data with upscaled image
        """
        normalized_image = _format_as_data_url(image_base64)
        if not normalized_image:
            _log_stage_failure("upscale", "Missing image payload for upscale")
            return None
        if raise_on_error and (unavailable := self._unavailable_upscaler_reason(upscaler)):
            # Forge answers an unknown upscaler with a bare HTTP 500; say which names are installed before sending.
            raise WebUIPayloadValidationError(unavailable)

        payload = {
            "resize_mode": 0,
            "upscaling_resize": upscaling_resize,
            "upscaler_1": upscaler,
            "image": normalized_image,
            "gfpgan_visibility": gfpgan_visibility,
            "codeformer_visibility": codeformer_visibility,
            "codeformer_weight": codeformer_weight,
        }
        ctx = LogContext(subsystem="api", stage="upscale")
        log_with_ctx(
            logger,
            logging.DEBUG,
            "Upscale payload built",
            ctx=ctx,
            extra_fields={
                "endpoint": "/sdapi/v1/extra-single-image",
                "image_len": len(payload["image"]),
                "upscaler": upscaler,
                "scale": upscaling_resize,
            },
        )
        try:
            with self._request_context(
                "post",
                "/sdapi/v1/extra-single-image",
                json=payload,
                stage="upscale",
                policy=UPSCALE_RETRY_POLICY,
                timeout=timeout or UPSCALE_SINGLE_IMAGE_TIMEOUT,
            ) as response:
                if response is None:
                    _log_stage_failure("upscale", "No response from extra-single-image")
                    return None

                try:
                    data = response.json()
                except ValueError as exc:
                    _log_stage_failure("upscale", exc)
                    return None
        except Exception as exc:
            if raise_on_error:
                raise
            _log_stage_failure("upscale", exc)
            return None

        # Log face restoration usage
        face_restoration_used = []
        if gfpgan_visibility > 0:
            face_restoration_used.append(f"GFPGAN({gfpgan_visibility})")
        if codeformer_visibility > 0:
            face_restoration_used.append(f"CodeFormer({codeformer_visibility})")

        restoration_info = f" + {', '.join(face_restoration_used)}" if face_restoration_used else ""
        logger.info(f"Upscale completed successfully with {upscaler}{restoration_info}")
        return data

    def _normalize_response_to_result(
        self, stage: str, response: dict[str, Any] | None, timings: dict[str, float] | None
    ) -> GenerateResult | None:
        if response is None:
            return None
        info = response.get("info")
        if isinstance(info, str):
            try:
                info = json.loads(info)
            except Exception:
                info = {}
        if not isinstance(info, dict):
            info = {}
        images = response.get("images")
        if not isinstance(images, list):
            images = []
        return GenerateResult(images=images, info=info, stage=stage, timings=timings)

    def _generate_error_outcome(
        self,
        stage: str,
        message: str,
        code: GenerateErrorCode,
        details: dict[str, Any] | None = None,
    ) -> GenerateOutcome:
        return GenerateOutcome(
            error=GenerateError(code=code, message=message, stage=stage, details=details),
        )

    def _describe_http_error(
        self,
        exc: requests.HTTPError,
        diagnostics: dict[str, Any] | None,
    ) -> str:
        summary = diagnostics.get("request_summary") if isinstance(diagnostics, dict) else None
        response_snippet = summary.get("response_snippet") if isinstance(summary, dict) else None
        if isinstance(response_snippet, str) and response_snippet:
            try:
                parsed = json.loads(response_snippet)
            except Exception:
                parsed = None
            if isinstance(parsed, dict):
                error_name = str(parsed.get("error") or "").strip()
                # Forge puts the reason in ``message`` and leaves ``detail`` empty (``AssertionError`` alone said nothing
                # about a missing Qwen3 text encoder), so ``message`` is the last place to look.
                error_detail = str(
                    parsed.get("errors")
                    or parsed.get("detail")
                    or parsed.get("body")
                    or parsed.get("message")
                    or ""
                ).strip()
                if error_name and error_detail:
                    return f"{error_name}: {error_detail}"
                if error_name:
                    return error_name
                if error_detail:
                    return error_detail
        return str(exc)

    def generate_images(
        self,
        *,
        stage: str,
        payload: dict[str, Any],
        timings: dict[str, float] | None = None,
    ) -> GenerateOutcome:
        stage_normalized = (stage or "txt2img").lower()
        try:
            if stage_normalized == "txt2img":
                response = self.txt2img(payload, raise_on_error=True)
            elif stage_normalized == "img2img":
                response = self.img2img(payload, raise_on_error=True)
            elif (
                stage_normalized == "adetailer"
                and payload.get("schema") == LOCALIZED_ADETAILER_SCHEMA
            ):
                # localized_only: the companion operation. It is still the "adetailer" stage for retry, triage and
                # health purposes; only the endpoint differs, and there is no fallback to the img2img route below.
                response = self.adetailer_localized(payload)
            elif stage_normalized == "adetailer":
                # ADetailer uses the img2img endpoint but with a fail-fast retry policy:
                # GPU OOM loops never recover without a restart, so retrying is wasteful.
                response = self.img2img(
                    payload,
                    policy=ADETAILER_RETRY_POLICY,
                    raise_on_error=True,
                )
            elif stage_normalized in {"upscale", "upscale_image"}:
                response = self.upscale(payload, raise_on_error=True)
            else:
                raise ValueError(f"Unsupported stage: {stage}")

            result = self._normalize_response_to_result(stage_normalized, response, timings)
            if result is None:
                return self._generate_error_outcome(
                    stage_normalized, "WebUI returned no data", GenerateErrorCode.UNKNOWN
                )
            return GenerateOutcome(result=result)
        except WebUIGenerationOutcomeUnknownError as exc:
            diag = getattr(exc, "diagnostics_context", None)
            details = {
                "diagnostics": diag,
                "recovery_classification": "generation_outcome_unknown",
                "endpoint": exc.endpoint,
                "attempt_count": exc.attempt_count,
                "request_may_have_executed": exc.request_may_have_executed,
                "original_exception": type(exc.original_exception).__name__,
            }
            return self._generate_error_outcome(
                stage_normalized,
                str(exc),
                GenerateErrorCode.OUTCOME_UNKNOWN,
                details=details,
            )
        except WebUIUnavailableError as exc:
            diag = None
            original = getattr(exc, "original_exception", None)
            if original is not None:
                diag = getattr(original, "diagnostics_context", None)
            if diag is None:
                diag = getattr(exc, "diagnostics_context", None)
            details = {"diagnostics": diag} if diag else None
            return self._generate_error_outcome(
                stage_normalized,
                str(exc),
                GenerateErrorCode.CONNECTION,
                details=details,
            )
        except requests.HTTPError as exc:
            diag = getattr(exc, "diagnostics_context", None)
            details = {"diagnostics": diag} if diag else None
            return self._generate_error_outcome(
                stage_normalized,
                self._describe_http_error(exc, diag if isinstance(diag, dict) else None),
                GenerateErrorCode.UNKNOWN,
                details=details,
            )
        except requests.RequestException as exc:
            diag = getattr(exc, "diagnostics_context", None)
            details = {"diagnostics": diag} if diag else None
            return self._generate_error_outcome(
                stage_normalized,
                str(exc),
                GenerateErrorCode.CONNECTION,
                details=details,
            )
        except Exception as exc:
            diag = getattr(exc, "diagnostics_context", None)
            details = {"diagnostics": diag} if diag else None
            return self._generate_error_outcome(
                stage_normalized,
                str(exc),
                GenerateErrorCode.UNKNOWN,
                details=details,
            )

    def get_progress(self, *, skip_current_image: bool = True) -> ProgressInfo | None:
        """
        Get current generation progress from WebUI.

        Args:
            skip_current_image: If True, don't include preview image in response

        Returns:
            ProgressInfo if generation in progress, None if idle or error
        """
        try:
            url = f"{self.base_url}/sdapi/v1/progress"
            params = {"skip_current_image": str(skip_current_image).lower()}

            response = self._session.get(
                url,
                params=params,
                timeout=(DEFAULT_CONNECT_TIMEOUT, 5.0),  # Short read timeout
            )

            if response.status_code != 200:
                return None

            data = response.json()

            # Check if actually generating (progress > 0 or job running)
            state = data.get("state", {})
            if not state.get("job") and data.get("progress", 0) == 0:
                return None  # Idle

            return ProgressInfo.from_response(data)

        except Exception as exc:
            logger.debug("Progress poll failed: %s", exc)
            return None

    def interrupt(self) -> bool:
        """
        Send an interrupt request to WebUI to cancel the current generation.

        Posts to /sdapi/v1/interrupt which causes WebUI to abort the active
        generation and return a response to any pending img2img/txt2img call.

        Returns:
            True if the interrupt was accepted (HTTP 200), False otherwise.
        """
        try:
            url = f"{self.base_url}/sdapi/v1/interrupt"
            response = self._session.post(url, timeout=(DEFAULT_CONNECT_TIMEOUT, 5.0))
            if response.status_code == 200:
                logger.info("Generation interrupted via /sdapi/v1/interrupt")
                return True
            logger.warning("Interrupt request returned HTTP %s", response.status_code)
            return False
        except Exception as exc:
            logger.warning("Failed to send interrupt to WebUI: %s", exc)
            return False

    def reset_stale_progress_state(
        self,
        *,
        timeout_s: float = 10.0,
        poll_interval_s: float = 0.5,
    ) -> bool:
        """Try to clear a stale active-job state without restarting WebUI."""

        if not self.interrupt():
            return False

        deadline = time.monotonic() + max(float(timeout_s), 0.0)
        poll_interval = max(float(poll_interval_s), 0.1)
        while time.monotonic() <= deadline:
            snapshot = self.get_progress_snapshot()
            if not isinstance(snapshot, dict):
                self._sleep(poll_interval)
                continue
            state = snapshot.get("state") or {}
            current_job = str(state.get("job") or "").strip()
            try:
                progress = float(snapshot.get("progress", 0.0) or 0.0)
            except (TypeError, ValueError):
                progress = 0.0
            if progress <= 0.0 and not current_job:
                logger.info("Cleared stale WebUI progress state via interrupt")
                return True
            self._sleep(poll_interval)

        logger.warning("Interrupt did not clear stale WebUI progress state within %.1fs", timeout_s)
        return False

    def get_models(self) -> list[dict[str, Any]]:
        """
        Get list of available SD models.

        Returns:
            List of model information
        """
        endpoint = "/sdapi/v1/sd-models"
        if self._resource_endpoint_startup_grace_active(endpoint):
            return []
        if self._resource_endpoint_on_cooldown(endpoint):
            return []

        with self._request_context("get", endpoint, timeout=10) as response:
            if response is None:
                self._mark_resource_endpoint_failed(endpoint)
                return []

            try:
                data = response.json()
            except ValueError as exc:
                logger.error(f"Failed to parse models response: {exc}")
                self._mark_resource_endpoint_failed(endpoint)
                return []

        self._clear_resource_endpoint_failure(endpoint)
        logger.debug("Retrieved %s models", len(data))
        return data

    def get_vae_models(self) -> list[dict[str, Any]]:
        """
        Get list of available VAE models.

        Returns:
            List of VAE model information
        """
        endpoint = "/sdapi/v1/sd-vae"
        if self._resource_endpoint_startup_grace_active(endpoint):
            return []
        if self._resource_endpoint_on_cooldown(endpoint):
            return []

        with self._request_context("get", endpoint, timeout=10) as response:
            if response is None:
                self._mark_resource_endpoint_failed(endpoint)
                return []

            try:
                data = response.json()
            except ValueError as exc:
                logger.error(f"Failed to parse VAE models response: {exc}")
                self._mark_resource_endpoint_failed(endpoint)
                return []

        self._clear_resource_endpoint_failure(endpoint)
        logger.debug("Retrieved %s VAE models", len(data))
        return data

    def get_samplers(self) -> list[dict[str, Any]]:
        """
        Get list of available samplers.

        Returns:
            List of sampler information
        """
        if self._resource_endpoint_startup_grace_active("/sdapi/v1/samplers"):
            return []
        with self._request_context("get", "/sdapi/v1/samplers", timeout=10) as response:
            if response is None:
                return []

            try:
                data = response.json()
            except ValueError as exc:
                logger.error(f"Failed to parse samplers response: {exc}")
                return []

        logger.debug("Retrieved %s samplers", len(data))
        self.samplers = data
        return data

    def _unavailable_upscaler_reason(self, upscaler: str) -> str | None:
        """Why the extras upscale cannot use ``upscaler``, or ``None`` (also when the endpoint's list is unreadable).

        The product default is "4xUltrasharp_4xUltrasharpV10"; "R-ESRGAN 4x+" is A1111's name and the managed Forge lists
        it only when a file named ``R-ESRGAN 4x+.pth`` is in models/ESRGAN (the managed Forge names upscalers by filename;
        LIM-ZUP listed Lanczos, Nearest, 4xUltrasharp_4xUltrasharpV10, ESRGAN_4x). Nothing is substituted.
        """

        try:
            listed = self.get_upscalers()
        except Exception:  # noqa: BLE001 - an unreadable list is "unknown", never a block
            return None
        if not isinstance(listed, list):
            return None
        names = [
            str(item.get("name") or item.get("model_name") or "").strip()
            for item in listed
            if isinstance(item, Mapping)
        ]
        names = [name for name in names if name]
        wanted = str(upscaler or "").strip()
        if not names or not wanted or wanted.lower() in {name.lower() for name in names}:
            return None
        return (
            f"The upscaler '{wanted}' is not installed on this Forge, so nothing was sent. "
            f"Choose one of: {', '.join(names)}."
        )

    def get_upscalers(self) -> list[dict[str, Any]]:
        """
        Get list of available upscalers.

        Returns:
            List of upscaler information
        """
        if self._resource_endpoint_startup_grace_active("/sdapi/v1/upscalers"):
            return []
        with self._request_context("get", "/sdapi/v1/upscalers", timeout=10) as response:
            if response is None:
                return []

            try:
                data = response.json()
            except ValueError as exc:
                logger.error(f"Failed to parse upscalers response: {exc}")
                return []

        logger.debug("Retrieved %s upscalers", len(data))
        self.upscalers = data
        return data

    def get_hypernetworks(self) -> list[dict[str, Any]]:
        """
        Get list of available hypernetworks.

        Returns:
            List of hypernetwork metadata dictionaries
        """

        if self._resource_endpoint_startup_grace_active("/sdapi/v1/hypernetworks"):
            return []
        with self._request_context("get", "/sdapi/v1/hypernetworks", timeout=10) as response:
            if response is None:
                logger.warning("Failed to retrieve hypernetworks from API")
                return []

            try:
                data = response.json()
            except ValueError as exc:
                logger.error(f"Failed to parse hypernetworks response: {exc}")
                return []

        logger.debug("Retrieved %s hypernetworks", len(data))
        return data

    def get_schedulers(self) -> list[str]:
        """
        Get list of available schedulers.

        Returns:
            List of scheduler names
        """
        if self._resource_endpoint_startup_grace_active("/sdapi/v1/schedulers"):
            return list(DEFAULT_SCHEDULERS)
        with self._request_context("get", "/sdapi/v1/schedulers", timeout=10) as response:
            if response is None:
                logger.warning("Failed to get schedulers from API; using defaults")
                _log_scheduler_fallback("no response")
                return list(DEFAULT_SCHEDULERS)

            try:
                data = response.json()
            except ValueError as exc:
                logger.warning(f"Failed to parse schedulers response: {exc}; using defaults")
                _log_scheduler_fallback(exc)
                return list(DEFAULT_SCHEDULERS)

        schedulers = normalize_scheduler_names(data)
        if not schedulers:
            logger.warning("Failed to normalize schedulers response; using defaults")
            _log_scheduler_fallback("no valid scheduler names in successful response")
            return list(DEFAULT_SCHEDULERS)
        logger.debug("Retrieved %s schedulers", len(schedulers))
        return schedulers

    def get_scripts(self) -> dict[str, Any]:
        """Return the WebUI scripts catalog, or an empty payload on failure."""

        if self._resource_endpoint_startup_grace_active("/sdapi/v1/scripts"):
            return {}
        try:
            with self._request_context("get", "/sdapi/v1/scripts", timeout=10) as response:
                if response is None:
                    logger.warning("Failed to get scripts from API")
                    return {}

                try:
                    data = response.json()
                except ValueError as exc:
                    logger.warning("Failed to parse scripts response: %s", exc)
                    return {}
        except Exception as exc:
            logger.warning("Failed to get scripts from API: %s", exc)
            return {}

        if isinstance(data, dict):
            return data
        logger.warning("Unexpected scripts payload type: %s", type(data).__name__)
        return {}

    def get_adetailer_models(self) -> list[str]:
        """
        Get list of available ADetailer models.

        Returns:
            List of ADetailer model names (detection models including yolo and mediapipe)
        """
        # Try to get from scripts API
        data = self.get_scripts()
        if not data:
            logger.warning("Failed to get scripts from API; using ADetailer defaults")
            return self._get_default_adetailer_models()
        try:
            txt2img_scripts = data.get("txt2img", [])
            for script in txt2img_scripts:
                if isinstance(script, dict) and "adetailer" in script.get("name", "").lower():
                    args = script.get("args", [])
                    if not args:
                        continue
                    for i, arg in enumerate(args):
                        if isinstance(arg, dict):
                            if "choices" in arg:
                                choices = arg.get("choices", [])
                                if choices and len(choices) > 3:
                                    logger.debug(
                                        "Retrieved %s ADetailer models from scripts API (arg %s)",
                                        len(choices),
                                        i,
                                    )
                                    return choices
                            label = arg.get("label", "").lower()
                            if "model" in label and "choices" in arg:
                                choices = arg.get("choices", [])
                                if choices:
                                    logger.debug(
                                        "Retrieved %s ADetailer models from scripts API (via label)",
                                        len(choices),
                                    )
                                    return choices
        except Exception as exc:
            logger.warning(f"Failed to parse ADetailer models from scripts: {exc}")

        # Fallback defaults
        defaults = self._get_default_adetailer_models()
        logger.debug("Using default ADetailer models: %s", len(defaults))
        return defaults

    @staticmethod
    def _get_default_adetailer_models() -> list[str]:
        """Get comprehensive default list of common ADetailer detection models."""
        return [
            "face_yolov8n.pt",
            "face_yolov8s.pt",
            "hand_yolov8n.pt",
            "hand_yolov8s.pt",
            "person_yolov8n-seg.pt",
            "person_yolov8s-seg.pt",
            "mediapipe_face_full",
            "mediapipe_face_short",
            "mediapipe_face_mesh",
            "mediapipe_face_mesh_eyes_only",
        ]

    def get_adetailer_detectors(self) -> list[str]:
        """
        Get list of available ADetailer detectors.

        Note: In ADetailer, 'detectors' are the same as 'models' - they're all detection models.
        The GUI may show them separately for UX, but the API uses the same list.

        Returns:
            List of ADetailer detector/model names (same as get_adetailer_models)
        """
        # ADetailer doesn't have a separate detector list - it's the same as models
        # Both dropdowns should show the same detection models
        return self.get_adetailer_models()

    def set_model(self, model_name: str) -> bool:
        """
        Set the current SD model.

        Args:
            model_name: Name of the model to set

        Returns:
            True if successful
        """
        payload = {"sd_model_checkpoint": model_name}
        self._last_options_write_failure = None
        can_send, reason = self._checkpoint_write_permission()
        if not can_send:
            self._last_options_write_failure = reason or "unknown"
            if reason == "safe_mode":
                logger.warning(
                    "Skipping set_model because options writes are disabled (SafeMode); target=%s",
                    model_name,
                )
            else:
                logger.warning("Skipping set_model; reason=%s; target=%s", reason, model_name)
            return False
        try:
            with self._request_context(
                "post",
                "/sdapi/v1/options",
                json=payload,
                timeout=75,  # Model switching can take time
            ) as response:
                if response is None:
                    self._last_options_write_failure = "http"
                    logger.warning("set_model received no HTTP response; target=%s", model_name)
                    return False
        except Exception:
            self._last_options_write_failure = "http"
            raise

        logger.info(f"Set model to: {model_name}")
        return True

    def set_vae(self, vae_name: str) -> bool:
        """
        Set the current VAE model.

        Args:
            vae_name: Name of the VAE to set

        Returns:
            True if successful
        """
        payload = {"sd_vae": vae_name}
        can_send, reason = self._options_can_send()
        if not can_send:
            if reason == "safe_mode":
                logger.warning(
                    "Skipping set_vae because options writes are disabled (SafeMode); target=%s",
                    vae_name,
                )
            else:
                logger.debug("Skipping set_vae; reason=%s", reason)
            return False
        with self._request_context(
            "post",
            "/sdapi/v1/options",
            json=payload,
            timeout=10,
        ) as response:
            if response is None:
                return False

        logger.info(f"Set VAE to: {vae_name}")
        return True

    def set_hypernetwork(self, name: str | None, strength: float | None = None) -> bool:
        """
        Set the active hypernetwork (or clear it) and optional strength.

        Args:
            name: Hypernetwork name. Use None/"None" to disable.
            strength: Optional blend strength (0.0-2.0). When omitted, WebUI default is used.

        Returns:
            True if successful
        """

        hyper_name = "None" if not name or str(name).strip().lower() in {"", "none"} else str(name)
        payload: dict[str, Any] = {"sd_hypernetwork": hyper_name}

        if strength is not None:
            if self._option_supports("sd_hypernetwork_strength"):
                clamped = max(0.0, min(2.0, float(strength)))
                payload["sd_hypernetwork_strength"] = clamped
            else:
                logger.info(
                    "Hypernetwork strength option not supported by API; skipping strength set"
                )

        can_send, reason = self._options_can_send()
        if not can_send:
            if reason == "safe_mode":
                logger.warning(
                    "Skipping set_hypernetwork because options writes are disabled (SafeMode); target=%s",
                    hyper_name,
                )
            else:
                logger.debug("Skipping set_hypernetwork; reason=%s", reason)
            return False

        with self._request_context(
            "post",
            "/sdapi/v1/options",
            json=payload,
            timeout=10,
        ) as response:
            if response is None:
                return False

        if hyper_name == "None":
            logger.info("Cleared active hypernetwork")
        else:
            logger.info(
                "Set hypernetwork to %s (strength=%s)",
                hyper_name,
                payload.get("sd_hypernetwork_strength", "default"),
            )
        return True

    def get_models_old(self) -> list[dict[str, Any]]:
        """
        Get list of available models.

        Returns:
            List of available models
        """
        with self._request_context("get", "/sdapi/v1/sd-models", timeout=10) as response:
            if response is None:
                return []

            try:
                data = response.json()
            except ValueError as exc:
                logger.error("get_models_old failed to parse response: %s", exc)
                return []

        return data

    def get_options(self) -> dict[str, Any]:
        """
        Retrieve the current WebUI global options.
        """
        endpoint = "/sdapi/v1/options"
        if self._resource_endpoint_on_cooldown(endpoint):
            raise RuntimeError("WebUI options endpoint temporarily in cooldown")

        with self._request_context("get", endpoint, timeout=10) as response:
            if response is None:
                self._mark_resource_endpoint_failed(endpoint)
                raise RuntimeError("Failed to retrieve WebUI options")

            try:
                data = response.json()
            except ValueError as exc:  # noqa: PERF203 - explicit exception handling
                logger.error("Failed to parse WebUI options response: %s", exc)
                self._mark_resource_endpoint_failed(endpoint)
                raise
        self._clear_resource_endpoint_failure(endpoint)
        return data

    def update_options(self, updates: dict[str, Any]) -> dict[str, Any]:
        """
        Partially update WebUI options.

        Args:
            updates: Mapping of option name -> value.
        """

        can_send, reason = self._options_can_send()
        if not can_send:
            if reason == "safe_mode":
                logger.warning(
                    "Skipping WebUI options update because options writes are disabled (SafeMode)"
                )
            else:
                logger.debug("Skipped WebUI options update; reason=%s", reason)
            return None

        with self._request_context(
            "post",
            "/sdapi/v1/options",
            json=updates,
            timeout=15,
        ) as response:
            if response is None:
                raise RuntimeError("Failed to update WebUI options")

            try:
                return response.json()
            except ValueError as exc:
                logger.error("Failed to parse WebUI options update response: %s", exc)
                raise

    def get_current_model(self) -> str | None:
        """
        Get the currently loaded model.

        Returns:
            Current model name
        """
        endpoint = "/sdapi/v1/options"
        if self._resource_endpoint_on_cooldown(endpoint):
            return None

        with self._request_context("get", endpoint, timeout=10) as response:
            if response is None:
                logger.warning("get_current_model: response is None")
                self._mark_resource_endpoint_failed(endpoint)
                return None

            try:
                data = response.json()
                self._clear_resource_endpoint_failure(endpoint)
                model = data.get("sd_model_checkpoint")
                logger.debug("[api/model] current model=%s", model)
                return model
            except ValueError as exc:
                logger.error(f"Failed to parse current model response: {exc}")
                self._mark_resource_endpoint_failed(endpoint)
                return None

    def get_current_vae(self) -> str | None:
        """
        Get the currently loaded VAE.

        Returns:
            Current VAE name or None if using default/Automatic
        """
        endpoint = "/sdapi/v1/options"
        if self._resource_endpoint_on_cooldown(endpoint):
            return None

        with self._request_context("get", endpoint, timeout=10) as response:
            if response is None:
                logger.warning("get_current_vae: response is None")
                self._mark_resource_endpoint_failed(endpoint)
                return None

            try:
                data = response.json()
                self._clear_resource_endpoint_failure(endpoint)
                vae = data.get("sd_vae")
                # WebUI returns "Automatic" or "None" when no VAE is explicitly set
                if vae in ("Automatic", "None", None, ""):
                    logger.debug("[api/vae] current vae=Automatic")
                    return "Automatic"
                logger.debug("[api/vae] current vae=%s", vae)
                return vae
            except ValueError as exc:
                logger.error(f"Failed to parse current VAE response: {exc}")
                self._mark_resource_endpoint_failed(endpoint)
                return None

    def probe_runtime_identity(self) -> WebUIRuntimeIdentity:
        """Classify the connected WebUI-family endpoint with read-only GETs (PR-IMG-FORGE-100).

        Uses the bare session (no retry/backoff and no API-failure recording): an expected 404 from
        the other WebUI family must stay quiet, and this must never write options or generate.
        """

        def _fetch(path: str) -> Any:
            try:
                response = self._session.get(f"{self.base_url}{path}", timeout=5.0)
            except Exception:  # noqa: BLE001 - unreachable means unclassified
                return None
            try:
                if getattr(response, "status_code", None) != 200:
                    return None
                return response.json()
            except Exception:  # noqa: BLE001
                return None
            finally:
                try:
                    response.close()
                except Exception:  # noqa: BLE001
                    pass

        return probe_runtime_identity(_fetch)


def validate_webui_health(*args, **kwargs):
    from src.utils import webui_discovery as _wd

    return _wd.validate_webui_health(*args, **kwargs)


# ---------------------------------------------------------------------------
# Backwards-compatibility alias for older tests/imports
# ---------------------------------------------------------------------------
ApiClient = SDWebUIClient
