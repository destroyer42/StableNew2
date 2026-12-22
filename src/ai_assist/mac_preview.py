"""One desktop-only synthetic Remote Preview request. There is no live Mac connector."""

from __future__ import annotations

import math
import re
import threading
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Any, Protocol

from src.ai_assist.argv import RunLimits, Sampling
from src.ai_assist.contracts import AiCancelToken, AssistRequest, SuggestionKind
from src.ai_assist.framing import build_json_schema
from src.ai_assist.remote_preview import RemoteSettings
from src.ai_assist.remote_transport import HOST, MAX_REQUEST_BYTES, PORT, TransportFailure
from src.ai_assist.remote_wire import (
    HEALTH_LIMIT,
    HEALTH_SECONDS,
    MAX_OUTPUT_BYTES,
    check_catalog,
    generation_body,
    read_object,
)
from src.ai_assist.worker_pins import DEFAULT_MODEL, RUNTIME_VERSION

_FIXTURE = "A blue paper boat floating on a quiet pond at sunrise."
_MAX_AGE = 5.0  # Conservative offline ceiling in seconds, measured on the Windows monotonic clock.


@dataclass(frozen=True, slots=True)
class MacProfile:
    """Operator approval. No discovery, inferred build or CT 110 approval inheritance."""

    peer_sha256: str
    tunnel_id: str
    listener_port: int
    build_sha256: str
    launch_sha256: str
    digest: str
    minimum_free_bytes: int
    revision: int
    worker: str = "mac"
    host: str = HOST
    platform: str = "darwin-arm64"
    version: str = RUNTIME_VERSION
    model: str = DEFAULT_MODEL

    def __post_init__(self) -> None:
        hashes = (self.peer_sha256, self.build_sha256, self.launch_sha256, self.digest)
        if (
            (self.worker, self.host, self.platform, self.version, self.model)
            != ("mac", HOST, "darwin-arm64", RUNTIME_VERSION, DEFAULT_MODEL)
            or not all(re.fullmatch(r"[0-9a-f]{64}", value) for value in hashes)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", self.tunnel_id)
            or type(self.listener_port) is not int
            or not 1024 <= self.listener_port <= 65535
            or self.listener_port == PORT
            or type(self.minimum_free_bytes) is not int
            or self.minimum_free_bytes <= 0
            or type(self.revision) is not int
            or self.revision <= 0
        ):
            raise ValueError("invalid Mac approval")

    @property
    def model_reference(self) -> str:
        return f"sha256-{self.digest}:local"


@dataclass(frozen=True, slots=True)
class MacOffer:
    profile: MacProfile
    selection: int
    settings: RemoteSettings
    request: AssistRequest = field(repr=False)

    @property
    def disclosure(self) -> str:
        p = self.profile
        return (
            f"Send this synthetic text once to Mac via {p.host}:{p.listener_port} "
            f"({p.tunnel_id}, SSH peer SHA256 {p.peer_sha256})?\n\n"
            f"{_FIXTURE}\n\n{p.model} · manifest SHA256 {p.digest}\n"
            f"Ollama {p.version} · {p.platform} · build SHA256 {p.build_sha256}\n"
            f"Approval {p.revision} · unqualified · review only. No fallback."
        )


@dataclass(frozen=True, slots=True)
class MacConsent:
    offer: MacOffer
    token: AiCancelToken


@dataclass(frozen=True, slots=True)
class ChannelBinding:
    """Attested by the trusted connector, never read from Ollama's response."""

    profile: MacProfile
    selection: int
    channel_id: str
    verified_at: float
    strict_host_check: bool
    loopback_only: bool


@dataclass(frozen=True, slots=True)
class DispatchProof:
    binding: ChannelBinding
    egress_checked_at: float
    egress_denied: bool
    ephemeral: bool
    idle_checked_at: float
    render_idle: bool
    inference_idle: bool
    reserved: bool
    usable_bytes: int


class MacChannel(Protocol):
    """A reserved authenticated forward. No redirects, reconnect, pull, retry or cloud resolution.

    All operations must honor token, deadlines and byte limits. Bind each exchange to the
    same forward and keep render exclusion until verified idle, even on client loss.
    The connector calls release on the connected POST channel immediately before writing.
    """

    def binding(self) -> ChannelBinding: ...

    def metadata(self, path: str, timeout: float, limit: int) -> tuple[int, bytes]: ...

    def generate(
        self, release: Callable[[DispatchProof], bytes], timeout: float, limit: int
    ) -> tuple[ChannelBinding, int, bytes]: ...


Connector = Callable[[MacProfile, int, AiCancelToken, float], AbstractContextManager[MacChannel]]


def _fixture(request_id: str) -> AssistRequest:
    return AssistRequest(request_id, SuggestionKind.PROMPT_REWRITE, positive_text=_FIXTURE)


def _fresh(checked: float, now: float) -> bool:
    return (
        type(checked) in (float, int) and math.isfinite(checked) and 0 <= now - checked <= _MAX_AGE
    )


def _mac_metadata(channel: MacChannel, path: str) -> dict[str, Any]:
    status, raw = channel.metadata(path, HEALTH_SECONDS, HEALTH_LIMIT)
    if status != 200 or len(raw) > HEALTH_LIMIT:
        raise TransportFailure("identity_mismatch")
    return read_object(raw)


class MacPilot:
    """No reusable Mac readiness cache. Only the current offer can publish or release content."""

    def __init__(
        self,
        settings: Callable[[], RemoteSettings],
        *,
        connect: Connector | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._connect = connect
        self._clock = clock
        self._lock = threading.Lock()
        self._profile: MacProfile | None = None
        self._selection = 0
        self._offer: MacOffer | None = None
        self._current: MacConsent | None = None
        self._running: MacConsent | None = None
        self._unused: MacConsent | None = None
        self._idle_after = -math.inf

    def approve(self, profile: MacProfile | None) -> None:
        """Trusted composition only. Replacement, including same pins, fences pending work."""
        with self._lock:
            self._profile = profile
            self._invalidate()

    def deselect(self) -> None:
        with self._lock:
            self._invalidate()

    def _invalidate(self) -> None:
        self._selection += 1
        self._offer = self._current = self._unused = None

    def offer(self) -> MacOffer | None:
        with self._lock:
            self._invalidate()
            settings = self._settings()
            if not settings.preferred or settings.damaged or self._profile is None:
                return None
            self._offer = MacOffer(
                self._profile, self._selection, settings, _fixture(f"mac-pilot-{uuid.uuid4().hex}")
            )
            return self._offer

    def admit(
        self, offer: MacOffer, request: AssistRequest, confirmed: bool, token: AiCancelToken
    ) -> MacConsent | None:
        with self._lock:
            if self._offer is not offer:
                return None
            self._offer = None
            if (
                confirmed is not True
                or request is not offer.request
                or request != _fixture(request.request_id)
                or request.is_current is not None
                or self._settings() != offer.settings
            ):
                return None
            self._current = self._unused = MacConsent(offer, token)
            return self._current

    def _require_current(self, consent: MacConsent) -> None:
        if consent.token.cancelled:
            raise TransportFailure("cancelled")
        if self._current is not consent or self._settings() != consent.offer.settings:
            raise TransportFailure("identity_mismatch")

    def check(self, consent: MacConsent, *, final: bool = False) -> None:
        with self._lock:
            self._require_current(consent)
            if final:
                self._invalidate()

    def cancel(self, request_id: str) -> bool:
        with self._lock:
            if self._current is None or self._current.offer.request.request_id != request_id:
                return False
            self._current.token.cancel()
            return True

    @property
    def running(self) -> MacOffer | None:
        with self._lock:
            return self._running.offer if self._running is not None else None

    def _verify(self, binding: ChannelBinding, offer: MacOffer, channel_id: str) -> None:
        if (
            binding.profile != offer.profile
            or type(binding.selection) is not int
            or binding.selection != offer.selection
            or not isinstance(channel_id, str)
            or not channel_id.strip()
            or binding.channel_id != channel_id
            or binding.strict_host_check is not True
            or binding.loopback_only is not True
            or not _fresh(binding.verified_at, self._clock())
        ):
            raise TransportFailure("identity_mismatch")

    def _require_capacity(self, proof: DispatchProof, profile: MacProfile) -> None:
        now = self._clock()
        if (
            proof.egress_denied is not True
            or proof.ephemeral is not True
            or not _fresh(proof.egress_checked_at, now)
            or proof.render_idle is not True
            or proof.inference_idle is not True
            or proof.reserved is not True
            or not _fresh(proof.idle_checked_at, now)
            or proof.idle_checked_at <= self._idle_after
            or type(proof.usable_bytes) is not int
            or proof.usable_bytes < profile.minimum_free_bytes
        ):
            raise TransportFailure("mac_held")

    def exchange(
        self,
        consent: MacConsent,
        limits: RunLimits,
        sampling: Sampling,
    ) -> tuple[int, bytes]:
        with self._lock:
            self._require_current(consent)
            if self._unused is not consent:
                raise TransportFailure("identity_mismatch")
            self._unused = None
        offer = consent.offer
        pin = offer.profile
        # Only the registered fixture is serializable here. There is no caller-supplied
        # text, schema, path, attachment, metadata callback or prebuilt wire body.
        fixture = _fixture(offer.request.request_id)
        body = generation_body(
            pin.model_reference, fixture, build_json_schema(fixture), limits, sampling
        )
        if self._connect is None or len(body) > MAX_REQUEST_BYTES:
            raise TransportFailure("mac_held")
        timeout = limits.timeout_seconds
        limit = min(limits.max_stdout_bytes, MAX_OUTPUT_BYTES)
        released = False
        open_for_send = False

        def release(proof: DispatchProof) -> bytes:
            nonlocal released
            with self._lock:
                self._require_current(consent)
                if not open_for_send or released:
                    raise TransportFailure("identity_mismatch")
                self._verify(binding, offer, channel_id)
                self._verify(proof.binding, offer, channel_id)
                self._require_capacity(proof, offer.profile)
                released = True
                self._running = consent
                return body

        try:
            with self._connect(offer.profile, offer.selection, consent.token, timeout) as channel:
                binding = channel.binding()
                channel_id = binding.channel_id
                self._verify(binding, offer, channel_id)
                check_catalog(
                    pin.model,
                    pin.digest,
                    lambda version: version == pin.version,  # the Mac build is pinned exactly
                    lambda path: _mac_metadata(channel, path),
                )
                self.check(consent)
                open_for_send = True
                try:
                    response, status, raw = channel.generate(release, timeout, limit)
                finally:
                    with self._lock:
                        open_for_send = False
                self.check(consent)
                self._verify(response, offer, channel_id)
                if not released or len(raw) > limit:
                    raise TransportFailure("invalid_response")
                return status, raw
        finally:
            with self._lock:
                if released:
                    # A disconnect or cancellation cannot establish that the Mac is idle.
                    self._idle_after = self._clock()
                    self._running = None
        raise TransportFailure("mac_held")
