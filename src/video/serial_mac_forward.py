"""Trusted connector boundary for the disabled Mac pilot. No SSH or socket implementation."""

from __future__ import annotations

import math
import re
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from src.queue.serial_attempt import AttemptConflict
from src.video.serial_attempt_binding import FIXTURE_WORKFLOW
from src.video.video_adapter_contract import ModelAsset, reviewed_models

OBSERVATION_SECONDS = 5.0


class MacLinkHold(AttemptConflict):
    """No usable observation. Retain Windows ownership and never infer remote failure."""


class MacUnreachable(MacLinkHold):
    """No channel to the Mac: refused, dropped or too slow. It says nothing about what was sent; the stored
    attempt does. A Mac that answers but is not ready, or is not the approved one, is not this."""


def _digest(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


@dataclass(frozen=True, slots=True)
class MacApproval:
    """Independent operator pins. No defaults, discovery or values learned from the peer."""

    peer_sha256: str
    listener_port: int
    destination_port: int
    runtime_sha256: str
    node_schema_sha256: str
    sampler_sha256: str
    minimum_available_bytes: int

    def __post_init__(self) -> None:
        digests = (
            self.peer_sha256,
            self.runtime_sha256,
            self.node_schema_sha256,
            self.sampler_sha256,
        )
        if (
            not all(_digest(value) for value in digests)
            or any(
                type(p) is not int or not 1 <= p <= 65535
                for p in (self.listener_port, self.destination_port)
            )
            or type(self.minimum_available_bytes) is not int
            or self.minimum_available_bytes <= 0
        ):
            raise ValueError("Incomplete Mac pilot approval")


@dataclass(frozen=True, slots=True)
class MacObservation:
    """Trusted connector evidence for one channel, never a self-description in a response.

    started_at is the Windows monotonic lower bound for the OLDEST observation,
    including strict peer verification, runtime build/launch, actual loader files,
    required object_info ports/choices and the Mac sampler. No cross-host clocks.
    """

    started_at: float
    channel_id: str
    target_id: str
    peer_sha256: str
    strict_host_check: bool
    listener: tuple[str, int]
    destination: tuple[str, int]
    runtime_sha256: str
    device: str
    models: tuple[ModelAsset, ...]
    node_schema_sha256: str
    sampler_sha256: str
    pressure: str
    available_bytes: int
    render_idle: bool
    inference_idle: bool

    def verify(
        self, approval: MacApproval, start: float, now: float, *, reading: bool = False
    ) -> None:
        """Dispatch needs every check. A read of a finished render starts no work on the Mac, so it
        keeps identity, runtime, node, model and sampler pins but needs no idle Mac or free memory."""
        if (
            type(self.started_at) not in (float, int)
            or not start <= self.started_at <= now
            or not math.isfinite(now)
            or now - start >= OBSERVATION_SECONDS
        ):
            raise MacLinkHold("Missing or stale Mac observation")
        if (
            self.target_id != "mac_pilot"
            or self.strict_host_check is not True
            or self.peer_sha256 != approval.peer_sha256
            or not isinstance(self.channel_id, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", self.channel_id)
            or self.listener != ("127.0.0.1", approval.listener_port)
            or self.destination != ("127.0.0.1", approval.destination_port)
            or type(self.listener[1]) is not int
            or type(self.destination[1]) is not int
        ):
            raise MacLinkHold("Mac forward identity mismatch")
        if (
            self.runtime_sha256 != approval.runtime_sha256
            or self.device != "mps"
            or self.node_schema_sha256 != approval.node_schema_sha256
            or self.models != reviewed_models(FIXTURE_WORKFLOW)
        ):
            raise MacLinkHold("Unverified Mac runtime, nodes or model files")
        if self.sampler_sha256 != approval.sampler_sha256:
            raise MacLinkHold("Unverified Mac memory sampler")
        if reading:
            return
        if (
            self.pressure != "normal"
            or type(self.available_bytes) is not int
            or self.available_bytes < approval.minimum_available_bytes
            or self.render_idle is not True
            or self.inference_idle is not True
        ):
            raise MacLinkHold("Mac busy or unified memory headroom unproven")


class ResponseBody(Protocol):
    """Single complete identity-encoded success response. Truncation must raise."""

    def readinto(self, buffer: memoryview, *, deadline: float) -> int: ...


class MacForward(Protocol):
    """Already authenticated, exclusive, operator-managed loopback forward.

    The trusted connector must verify the actual channel, enforce deadlines
    (including open, read and close), cap evidence at source, refuse redirects,
    proxies, retries, reconnection and any change of peer or channel. No commands,
    arbitrary URLs or filesystem paths. Receipt is a bounded projection of the
    exact history entry, never raw Comfy history. Frame lookup is output-only.
    """

    def observe(self, *, deadline: float) -> MacObservation: ...

    def open_read(
        self, channel_id: str, prompt_id: str, *, frame: str | None, limit: int, deadline: float
    ) -> AbstractContextManager[ResponseBody]: ...


class MacDispatchForward(MacForward, Protocol):
    """Trusted one-shot transport. Bind the response to this channel and request.

    Require a bounded, complete acknowledgement before deadline, with the
    actual prompt ID and matching digests. Never retry, redirect or reconnect.
    No local paths, user metadata, command or endpoint parameters.
    """

    def submit(
        self, channel_id: str, *, graph: bytes, prepared: bytes, deadline: float
    ) -> bytes: ...


class MacConnector(MacDispatchForward, Protocol):
    """One connection for one dispatch or one read pass. Its owner always closes it."""

    def close(self) -> None: ...
