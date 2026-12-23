"""Probe ComfyUI health and wait for system statistics and object metadata readiness."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

import requests

from src.api.http_transport import DispatchOutcomeUnknown
from src.controller.runtime_state import CancellationError, CancelToken

logger = logging.getLogger(__name__)

SYSTEM_STATS_PATH = "/system_stats"
OBJECT_INFO_PATH = "/object_info"
#: Per-request read timeout for ``/system_stats`` (a trivial answer) and for ``/object_info``.  ComfyUI builds
#: ``/object_info`` on every request and ``LoadImage``-style nodes stat every file of the input folder, so it
#: grows with the runtime's input folder: 0.12 s with an empty one, 2.1 s with the 3,025 files (3.3 GB) the live
#: StableNew runtime held on 2026-12-19, and past the old 5 s under disk load (COMFY-0482-READY).  A request that
#: times out is still computed by the server, so a short timeout never reaches an answer.
SYSTEM_STATS_REQUEST_TIMEOUT_SECONDS = 5.0
OBJECT_INFO_REQUEST_TIMEOUT_SECONDS = 60.0
#: When a slow start is waited for past its normal limit, the time left for ``/object_info`` from the moment the
#: server first answers: room for two full requests.
SERVER_UP_GRACE_SECONDS = 2 * OBJECT_INFO_REQUEST_TIMEOUT_SECONDS
#: How long a job goes on asking an owned ComfyUI that is working but does not answer ``/system_stats``.
BUSY_ANSWER_MAX_SECONDS = 60.0
_BUSY_RETRY_DELAY_SECONDS = 1.0


def read_system_stats(client: Any, manager: Any = None, cancel_token: Any = None) -> dict[str, Any]:
    """``/system_stats`` for a job; an owned ComfyUI that is only busy is asked again instead of failing the job.

    ComfyUI's HTTP thread can stall for seconds while it loads or unloads a model. An unanswered request is repeated
    only when the owned launch did real work while it waited (``manager.work_counters()``), and for at most
    ``BUSY_ANSWER_MAX_SECONDS``. A refused connection, a process that exited or did no work, and a ComfyUI StableNew
    does not own fail on the first unanswered request.
    """

    def counters() -> Any:
        read = getattr(manager, "work_counters", None)
        return read() if callable(read) else None

    def check_cancelled() -> None:
        if cancel_token is not None and cancel_token.is_cancelled():
            raise CancellationError("Cancelled while waiting for a busy ComfyUI")

    give_up_at = time.monotonic() + BUSY_ANSWER_MAX_SECONDS
    before = counters()
    logged = False
    while True:
        try:
            stats: dict[str, Any] = client.get_system_stats()
            return stats
        except DispatchOutcomeUnknown as exc:
            check_cancelled()
            after = counters()
            idle = before is None or after is None or after == before
            if idle or time.monotonic() >= give_up_at:
                raise
            before = after
            if not logged:
                logged = True
                logger.warning("ComfyUI is busy and did not answer; asking again (%s)", exc)
        # Image jobs may carry a token with ``is_cancelled`` only.
        getattr(cancel_token, "wait", time.sleep)(_BUSY_RETRY_DELAY_SECONDS)
        check_cancelled()


def endpoint_gone(base_url: str, *, timeout: float = 0.5) -> bool:
    """Whether nothing usable serves ``base_url``: connection refused, or an answer that is not ComfyUI's.

    A server that accepts the connection but does not answer in time is busy, not gone. ``/object_info`` is not read:
    it can take seconds on a healthy server.
    """

    try:
        response = requests.get(_build_url(base_url, SYSTEM_STATS_PATH), timeout=timeout)
        return response.status_code != 200 or not isinstance(response.json(), dict)
    except requests.exceptions.ReadTimeout:
        return False
    except (requests.RequestException, ValueError):
        return True


def probe_comfy_endpoint(base_url: str, *, timeout: float = 0.5) -> str:
    """Classify an endpoint without waiting for full ComfyUI startup readiness."""

    request_timeout = max(float(timeout), 0.01)
    system_stats_url = _build_url(base_url, SYSTEM_STATS_PATH)
    object_info_url = _build_url(base_url, OBJECT_INFO_PATH)
    try:
        system_response = requests.get(system_stats_url, timeout=request_timeout)
    except requests.RequestException:
        return "free"
    if system_response.status_code != 200:
        return "occupied"
    try:
        system_payload = system_response.json()
    except Exception:
        return "occupied"
    if not isinstance(system_payload, dict):
        return "occupied"
    try:
        object_response = requests.get(object_info_url, timeout=request_timeout)
    except requests.RequestException:
        return "occupied"
    if object_response.status_code != 200:
        return "occupied"
    try:
        object_payload = object_response.json()
    except Exception:
        return "occupied"
    return "healthy" if isinstance(object_payload, dict) else "occupied"


class ComfyHealthCheckTimeout(TimeoutError):
    """Raised when ComfyUI does not become ready in time."""


def _build_url(base_url: str, path: str) -> str:
    normalized = str(base_url or "").rstrip("/")
    if not normalized:
        return path
    return f"{normalized}{path}"


def _probe_json_endpoint(url: str, *, timeout: float) -> Exception | None:
    try:
        response = requests.get(url, timeout=timeout)
    except Exception as exc:
        return exc
    if response.status_code != 200:
        return RuntimeError(f"endpoint returned {response.status_code}")
    try:
        payload = response.json()
    except Exception as exc:
        return ValueError(f"invalid JSON: {exc}")
    if not isinstance(payload, dict):
        return RuntimeError(f"unexpected payload type {type(payload).__name__}")
    return None


def wait_for_comfy_ready(
    base_url: str,
    *,
    timeout: float = 30.0,
    poll_interval: float = 0.5,
    abort_if: Callable[[], str | None] | None = None,
    cancel_token: CancelToken | None = None,
    still_starting: Callable[[], bool] | None = None,
    max_timeout: float | None = None,
) -> bool:
    """Wait until ``/system_stats`` and ``/object_info`` answer.

    ``abort_if`` lets the caller that owns the process stop the wait as soon as waiting is pointless
    (the child exited): it returns a reason, or ``None`` to keep waiting.

    ``still_starting`` is asked on every round. While it says yes and the server has not answered yet, the wait goes on
    past ``timeout``, but never past ``max_timeout``. Once the server has answered, only ``SERVER_UP_GRACE_SECONDS``
    more are allowed, so a server that is up but never ready does not use the long limit."""

    started = time.monotonic()
    deadline = started + max(timeout, 0.0)
    hard_deadline = max(deadline, started + (max_timeout or 0.0))
    poll_delay = max(poll_interval, 0.01)
    request_timeout = min(max(timeout, 0.01), SYSTEM_STATS_REQUEST_TIMEOUT_SECONDS)
    object_info_timeout = min(max(timeout, 0.01), OBJECT_INFO_REQUEST_TIMEOUT_SECONDS)
    system_stats_url = _build_url(base_url, SYSTEM_STATS_PATH)
    object_info_url = _build_url(base_url, OBJECT_INFO_PATH)
    last_error: Exception | None = None
    last_failed_path: str | None = None
    probe_attempts = {SYSTEM_STATS_PATH: 0, OBJECT_INFO_PATH: 0}
    probe_successes = {SYSTEM_STATS_PATH: 0, OBJECT_INFO_PATH: 0}

    while True:
        starting = still_starting is not None and still_starting()
        now = time.monotonic()
        server_answered = probe_successes[SYSTEM_STATS_PATH] > 0
        if now >= deadline and not (starting and not server_answered and now < hard_deadline):
            break
        if cancel_token is not None:
            cancel_token.check_cancelled()
        if abort_if is not None:
            reason = abort_if()
            if reason:
                raise ComfyHealthCheckTimeout(f"ComfyUI will not become ready: {reason}")
        probe_attempts[SYSTEM_STATS_PATH] += 1
        system_error = _probe_json_endpoint(system_stats_url, timeout=request_timeout)
        if cancel_token is not None:
            cancel_token.check_cancelled()
        if system_error is None:
            if still_starting is not None and not server_answered:
                deadline = min(
                    max(deadline, time.monotonic() + SERVER_UP_GRACE_SECONDS), hard_deadline
                )
            probe_successes[SYSTEM_STATS_PATH] += 1
            probe_attempts[OBJECT_INFO_PATH] += 1
            object_info_error = _probe_json_endpoint(object_info_url, timeout=object_info_timeout)
            if cancel_token is not None:
                cancel_token.check_cancelled()
            if object_info_error is None:
                probe_successes[OBJECT_INFO_PATH] += 1
                return True
            last_error = object_info_error
            last_failed_path = OBJECT_INFO_PATH
        else:
            last_error = system_error
            last_failed_path = SYSTEM_STATS_PATH
        if cancel_token is not None:
            cancel_token.wait(poll_delay)
            cancel_token.check_cancelled()
        else:
            time.sleep(poll_delay)

    message = "ComfyUI did not become ready within allotted time"
    if last_error is not None:
        message = f"{message}: {last_error}"
    probe_summary = "; ".join(
        f"{path} attempts={probe_attempts[path]} successes={probe_successes[path]}"
        for path in (SYSTEM_STATS_PATH, OBJECT_INFO_PATH)
    )
    message = f"{message} [last_failed_path={last_failed_path}; {probe_summary}]"
    raise ComfyHealthCheckTimeout(message)


def validate_comfy_health(base_url: str, *, timeout: float = 5.0) -> dict[str, Any]:
    system_stats_url = _build_url(base_url, SYSTEM_STATS_PATH)
    object_info_url = _build_url(base_url, OBJECT_INFO_PATH)
    system_error = _probe_json_endpoint(system_stats_url, timeout=timeout)
    object_info_error = _probe_json_endpoint(object_info_url, timeout=timeout)
    return {
        "base_url": str(base_url or "").rstrip("/"),
        "healthy": system_error is None and object_info_error is None,
        "system_stats_ok": system_error is None,
        "object_info_ok": object_info_error is None,
        "errors": {
            "system_stats": None if system_error is None else str(system_error),
            "object_info": None if object_info_error is None else str(object_info_error),
        },
    }


__all__ = [
    "ComfyHealthCheckTimeout",
    "OBJECT_INFO_PATH",
    "SYSTEM_STATS_PATH",
    "endpoint_gone",
    "probe_comfy_endpoint",
    "read_system_stats",
    "validate_comfy_health",
    "wait_for_comfy_ready",
]
