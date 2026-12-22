"""Remote Ollama readiness and one request per explicit AI Assist action."""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

from src.ai_assist.argv import RunLimits, Sampling
from src.ai_assist.contracts import (
    AiCancelToken,
    AssistOutcome,
    AssistRequest,
    OutcomeCode,
    SuggestionKind,
)
from src.ai_assist.framing import FramingError, build_json_schema
from src.ai_assist.image_review import build_response_schema
from src.ai_assist.mac_preview import Connector, MacConsent, MacPilot, MacProfile
from src.ai_assist.remote_preview import (
    REVIEW_VISION_MODELS,
    VISION_MODELS,
    DuplicateRemoteKeyError,
    RemoteApproval,
    RemoteSettings,
    read_remote_settings,
    reject_duplicate_json_keys,
    select_remote_model,
)
from src.ai_assist.remote_transport import (
    MAX_REQUEST_BYTES,
    Transport,
    TransportFailure,
    loopback_request,
)
from src.ai_assist.remote_wire import (
    HEALTH_LIMIT,
    HEALTH_SECONDS,
    MAX_OUTPUT_BYTES,
    check_catalog,
    generation_body,
    read_object,
)
from src.ai_assist.runtime import RuntimeResult
from src.ai_assist.worker_pins import version_in_range
from src.utils.thread_registry import get_thread_registry

logger = logging.getLogger(__name__)

#: An ask asks a slow worker once more, this patiently, before it gives up. The check sends no prompt, so repeating it
#: never replays a generation (D25); the monitor, which checks again in seconds, does not wait.
ASK_HEALTH_SECONDS = 10.0
READY_TTL = 8.0
RECOVERY_INTERVAL = 3.0


class RemoteState(StrEnum):
    DISABLED = "remote_disabled"
    RECOVERING = "remote_recovering"
    READY = "remote_ready"
    RESTORED = "remote_restored"
    UNAVAILABLE = "remote_unavailable"
    UNTRUSTED = "remote_untrusted"
    ERROR = "remote_error"
    RUNNING = "remote_running"
    LOCAL_FALLBACK = "local_fallback"


@dataclass(frozen=True, slots=True)
class _Health:
    identity: RemoteApproval
    state: RemoteState
    checked_at: float
    revision: tuple[int, int]


def _wire_problem(output: str, schema: dict[str, Any]) -> str:
    """Enforce the envelope sent to Ollama before the shared semantic validator."""
    try:
        document = json.loads(output, object_pairs_hook=reject_duplicate_json_keys)
    except DuplicateRemoteKeyError:
        return "remote_duplicate_response_key"
    except (RecursionError, ValueError):
        # The canonical validator classifies malformed JSON and plain-text refusals.
        return ""
    if not isinstance(document, dict):
        return ""
    fields = schema["properties"]
    if document.get("status") != fields["status"]["const"]:
        return ""  # a refusal or an unknown status is the canonical validator's to classify
    if not set(schema["required"]) <= document.keys() <= fields.keys():
        return "remote_response_fields"
    if any(
        fields[key].get("type") == "string" and not isinstance(value, str)
        for key, value in document.items()
    ):
        return "remote_response_field_type"
    return ""


def _complete_json(text: str) -> bool:
    try:
        json.loads(text)
    except (RecursionError, ValueError):
        return False
    return True


class RemoteAssist:
    def __init__(
        self,
        root: Path,
        *,
        transport: Transport = loopback_request,
        mac_connector: Connector | None = None,
    ) -> None:
        self._root = root
        self._transport = transport
        self.mac = MacPilot(self.settings, connect=mac_connector)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._monitor_token = AiCancelToken()
        self._monitor: threading.Thread | None = None
        self._health: _Health | None = None
        self._probe_number = 0
        self._active: tuple[RemoteState, tuple[int, int]] | None = None

    def settings(self) -> RemoteSettings:
        return read_remote_settings(self._root)

    def select_model(self, approval: RemoteApproval) -> None:
        select_remote_model(self._root, approval)

    def state(self) -> RemoteState:
        settings = self.settings()
        if not settings.preferred:
            return RemoteState.DISABLED
        if settings.approval is None:
            return RemoteState.UNTRUSTED
        with self._lock:
            if self._active is not None and self._active[1] == settings.revision:
                return self._active[0]
            health = self._health
            if (
                health is None
                or health.identity != settings.approval
                or health.revision != settings.revision
            ):
                return RemoteState.RECOVERING
            if health.state in (RemoteState.READY, RemoteState.RESTORED):
                if time.monotonic() - health.checked_at > READY_TTL:
                    return RemoteState.RECOVERING
            return health.state

    def start_monitor(self) -> None:
        if self.settings().approval is None:
            return
        with self._lock:
            if self._stop.is_set() or (self._monitor is not None and self._monitor.is_alive()):
                return
            self._monitor = get_thread_registry().spawn(
                target=self._monitor_work,
                name="AiAssist-RemoteHealth",
                purpose="Remote AI readiness",
            )

    def validate_delivery(self, outcome: AssistOutcome, *, final: bool = True) -> AssistOutcome:
        """The GUI may deliver a worker result after an administrative approval change."""
        if outcome.mac_consent is not None:
            try:
                self.mac.check(outcome.mac_consent, final=final)
            except TransportFailure as exc:
                cancelled = str(exc) == "cancelled"
                return replace(
                    outcome,
                    code=OutcomeCode.CANCELLED if cancelled else OutcomeCode.INTEGRITY_FAILED,
                    reason="request_cancelled" if cancelled else "remote_identity_mismatch",
                    suggestion=None,
                    runtime_detail=None,
                    mac_consent=None,
                )
            return replace(outcome, mac_consent=None) if final else outcome
        if not outcome.ok or outcome.details.get("provider") != "remote":
            return outcome
        settings = self.settings()
        if outcome.details.get("one_off"):
            allowed = settings.approvals if settings.preferred else ()
        else:
            allowed = (settings.approval,) if settings.approval is not None else ()
        # The record carries the version the worker reported, which may be another patch than the approved one.
        build_id = outcome.details.get("runtime_build_id")
        reported = (
            build_id.removeprefix("ollama-")
            if isinstance(build_id, str) and build_id.startswith("ollama-")
            else None
        )
        if outcome.remote_revision == settings.revision and any(
            outcome.details.get("model_sha256") == identity.digest
            and outcome.details.get("model_name") == identity.model
            and version_in_range(reported)
            for identity in allowed
        ):
            return outcome
        return replace(
            outcome,
            code=OutcomeCode.INTEGRITY_FAILED,
            reason="remote_identity_mismatch",
            suggestion=None,
        )

    def begin_shutdown(self) -> None:
        with self._lock:
            self._stop.set()
            self._monitor_token.cancel()

    def join(self, timeout: float) -> bool:
        with self._lock:
            monitor = self._monitor
        if monitor is not None and monitor.is_alive():
            if monitor is threading.current_thread():
                return False
            monitor.join(timeout)
            return not monitor.is_alive()
        return True

    def set_active(self, provider: RemoteState | None, revision: tuple[int, int] = (0, 0)) -> None:
        with self._lock:
            self._active = (provider, revision) if provider else None

    def _monitor_work(self) -> None:
        while not self._stop.is_set():
            settings = self.settings()
            identity = settings.approval
            with self._lock:
                previous = self._health
            if identity is not None and (
                previous is None
                or previous.identity != identity
                or previous.revision != settings.revision
                or time.monotonic() - previous.checked_at
                >= (
                    READY_TTL / 2
                    if previous.state in (RemoteState.READY, RemoteState.RESTORED)
                    else RECOVERY_INTERVAL
                )
            ):
                try:
                    self._probe(identity, self._monitor_token, revision=settings.revision)
                except TransportFailure:
                    pass
            self._stop.wait(RECOVERY_INTERVAL)

    def permits(
        self,
        identity: RemoteApproval,
        one_off: bool = False,
        revision: tuple[int, int] | None = None,
    ) -> bool:
        """Whether ``identity`` may still be used: the selected approval, or for a one-off any current approval."""

        settings = self.settings()
        if revision is not None and settings.revision != revision:
            return False
        if one_off:
            return settings.preferred and identity in settings.approvals
        return settings.approval == identity

    def _probe(
        self,
        identity: RemoteApproval,
        token: AiCancelToken,
        one_off: bool = False,
        *,
        patient: bool = False,
        revision: tuple[int, int] | None = None,
    ) -> tuple[int, str]:
        if revision is None:
            revision = self.settings().revision
        with self._lock:
            if (
                not one_off
            ):  # a one-off probe publishes nothing, so it must not outdate one that does
                self._probe_number += 1
            number = self._probe_number
        try:
            reported = check_catalog(
                identity.model,
                identity.digest,
                version_in_range,
                lambda path: self._metadata(path, token, patient),
            )
            self._require_approval(identity, token, one_off, revision)
        except TransportFailure as exc:
            reason = str(exc)
            if reason == "cancelled":
                raise
            if reason in {"identity_mismatch", "invalid_json", "invalid_http"}:
                state = RemoteState.UNTRUSTED
            elif reason == "disconnected":
                state = RemoteState.UNAVAILABLE
            else:
                state = RemoteState.ERROR
            if not token.cancelled and not one_off:
                self._publish_health(number, identity, revision, state)
            raise
        except Exception:  # noqa: BLE001 - unexpected probe failures must stay content-free
            logger.warning("Remote AI readiness probe failed unexpectedly")
            if not one_off:
                self._publish_health(number, identity, revision, RemoteState.ERROR)
            raise TransportFailure("health_probe_failed") from None
        else:
            # A one-off model's health says nothing about the selected one.
            if not one_off:
                self._publish_health(number, identity, revision, RemoteState.READY)
            return number, reported

    def _publish_health(
        self, number: int, identity: RemoteApproval, revision: tuple[int, int], state: RemoteState
    ) -> None:
        with self._lock:
            if (
                self._stop.is_set()
                or self._probe_number != number
                or self.settings().revision != revision
            ):
                return
            previous = self._health
            if (
                state is RemoteState.READY
                and previous is not None
                and previous.identity == identity
                and previous.revision == revision
                and previous.state is RemoteState.UNAVAILABLE
            ):
                state = RemoteState.RESTORED
            self._health = _Health(identity, state, time.monotonic(), revision)

    def _metadata(self, path: str, token: AiCancelToken, patient: bool = False) -> dict[str, Any]:
        try:
            status, raw = self._transport(path, None, token, HEALTH_SECONDS, HEALTH_LIMIT)
        except TransportFailure as exc:
            if not patient or str(exc) != "timeout":
                raise
            try:
                status, raw = self._transport(path, None, token, ASK_HEALTH_SECONDS, HEALTH_LIMIT)
            except TransportFailure as again:
                # Named apart from a generation that ran too long: the worker never had the request.
                raise TransportFailure(
                    "health_timeout" if str(again) == "timeout" else str(again)
                ) from None
        if status in (401, 403, 404):
            raise TransportFailure("identity_mismatch")
        if status != 200:
            raise TransportFailure("health_http_error")
        return read_object(raw)

    def _require_approval(
        self,
        identity: RemoteApproval,
        token: AiCancelToken,
        one_off: bool,
        revision: tuple[int, int],
    ) -> None:
        if token.cancelled or self._stop.is_set():
            raise TransportFailure("cancelled")
        if not self.permits(identity, one_off, revision):
            raise TransportFailure("identity_mismatch")

    def run(
        self,
        identity: RemoteApproval | MacConsent,
        request: AssistRequest,
        token: AiCancelToken,
        limits: RunLimits,
        sampling: Sampling,
        *,
        revision: tuple[int, int] | None = None,
        retry_reason: str = "",
        one_off: bool = False,
        background: bool = False,
        keep_alive: int = 0,
    ) -> RuntimeResult:
        """``background`` is an automatic look: it never shows as the owner's running request. ``keep_alive`` is how many
        seconds an image review's model stays in the worker's VRAM after the answer."""

        started = time.monotonic()
        pin: MacProfile | RemoteApproval
        if isinstance(identity, MacConsent):
            if (
                request is not identity.offer.request
                or token is not identity.token
                or background
                or one_off
                or retry_reason
                or keep_alive
            ):
                return RuntimeResult(OutcomeCode.INVALID_REQUEST, "mac_fixture_required")
            pin = identity.offer.profile
        else:
            pin = identity
            if revision is None:
                revision = self.settings().revision
        review = request.kind is SuggestionKind.IMAGE_REVIEW
        if request.image_jpeg and pin.model not in (
            REVIEW_VISION_MODELS if review else VISION_MODELS
        ):
            return RuntimeResult(OutcomeCode.UNAVAILABLE, "image_model_unsupported")
        probe_number = None
        reported = ""
        try:
            # An image review has its own closed response/2 answer and no authored text (``image_review.py``).
            schema = build_response_schema() if review else build_json_schema(request)
            if isinstance(identity, MacConsent):
                status, raw = self.mac.exchange(identity, limits, sampling)
            else:
                assert revision is not None
                body = generation_body(
                    pin.model_reference,
                    request,
                    schema,
                    limits,
                    sampling,
                    retry_reason=retry_reason,
                    keep_alive=keep_alive,
                )
                if len(body) > MAX_REQUEST_BYTES:
                    return RuntimeResult(OutcomeCode.INVALID_REQUEST, "remote_request_too_large")
                self._require_approval(identity, token, one_off, revision)
                # The short-lived readiness cache is for display and monitoring. Revalidate identity before sending data.
                probe_number, reported = self._probe(
                    identity, token, one_off, patient=True, revision=revision
                )
                self._require_approval(identity, token, one_off, revision)
                if not background:
                    self.set_active(RemoteState.RUNNING, revision)
                status, raw = self._transport(
                    "/api/generate",
                    body,
                    token,
                    limits.timeout_seconds,
                    min(limits.max_stdout_bytes, MAX_OUTPUT_BYTES),
                )
                self._require_approval(identity, token, one_off, revision)
            if status in (401, 403, 404) or 300 <= status < 400:
                raise TransportFailure("identity_mismatch")
            if status != 200:
                raise TransportFailure("generation_http_error")
            response = read_object(raw)
            if response.get("model") != pin.model_reference:
                raise TransportFailure("identity_mismatch")
            output = response.get("response")
            if response.get("done") is not True or not isinstance(output, str):
                raise TransportFailure("invalid_response")
            raw_output = output.encode("utf-8")
            # The image answer is checked in full by ``parse_image_review``; its schema has no flat envelope.
            problem = "" if review else _wire_problem(output, schema)
            if response.get("done_reason") == "length" and not _complete_json(output):
                problem = "remote_truncated"
            if problem:
                # The model's own output, so the service may retry it; it is never a suggestion.
                return RuntimeResult(
                    OutcomeCode.MALFORMED,
                    problem,
                    stdout=raw_output,
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                    runtime_version=reported,
                )
        except UnicodeError:
            return RuntimeResult(OutcomeCode.MALFORMED, "remote_invalid_response")
        except (FramingError, ValueError):
            return RuntimeResult(OutcomeCode.INVALID_REQUEST, "invalid_frame")
        except TransportFailure as exc:
            reason = str(exc)
            if isinstance(identity, MacConsent):
                # Connector exceptions are untrusted. Never forward arbitrary text into diagnostics.
                if reason not in {
                    "cancelled",
                    "timeout",
                    "identity_mismatch",
                    "mac_held",
                    "invalid_json",
                    "invalid_response",
                    "disconnected",
                    "response_lost",
                    "response_too_large",
                }:
                    reason = "mac_held"
            elif (
                not one_off
                and probe_number is not None
                and revision is not None
                and reason in {"disconnected", "response_lost", "identity_mismatch"}
            ):
                self._publish_health(
                    probe_number,
                    identity,
                    revision,
                    RemoteState.UNTRUSTED
                    if reason == "identity_mismatch"
                    else RemoteState.UNAVAILABLE,
                )
            code = {
                "cancelled": OutcomeCode.CANCELLED,
                "timeout": OutcomeCode.TIMEOUT,
                "identity_mismatch": OutcomeCode.INTEGRITY_FAILED,
                "invalid_json": OutcomeCode.MALFORMED,
                "invalid_response": OutcomeCode.MALFORMED,
                "response_too_large": OutcomeCode.MALFORMED,
            }.get(reason, OutcomeCode.UNAVAILABLE)
            return RuntimeResult(
                code,
                f"remote_{reason}",
                elapsed_ms=int((time.monotonic() - started) * 1000),
                runtime_version=reported,
            )
        return RuntimeResult(
            None,
            stdout=raw_output,
            elapsed_ms=int((time.monotonic() - started) * 1000),
            runtime_version=reported,
        )
