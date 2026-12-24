"""One authenticated channel to the Mac's picture helper: one send, or read-only questions about it.

Lifecycle writes go through ``SerialAttemptService`` only. The connector itself is ``mac_image_ssh``.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from src.queue.serial_attempt import (
    IMAGE_TARGET,
    AttemptAcknowledgement,
    AttemptReceipt,
    AttemptState,
)
from src.services.mac_image_consent import MacImageApproval
from src.services.mac_image_request import (
    MAX_PICTURE_BYTES,
    MacImageRefusal,
    MacImageRequest,
    MacPicture,
    read_acknowledgement,
    read_receipt,
)
from src.services.serial_attempt_service import SerialAttemptService
from src.video.serial_mac_forward import OBSERVATION_SECONDS, MacLinkHold, MacUnreachable
from src.video.serial_result_contract import sha256

#: One bounded picture over the owner's own network.
PICTURE_SECONDS = 60.0
_CHANNEL = re.compile(r"[A-Za-z0-9_-]{1,128}")
_TRANSPORT = (OSError, ValueError, TypeError, EOFError, LookupError)


@dataclass(frozen=True, slots=True)
class MacImageObservation:
    """Connector evidence for one channel. ``started_at`` is this PC's clock before the oldest check.

    ``None`` means "this helper does not report it", never "it is fine". The picture helper opens no tunnel
    and reports neither memory nor other AI programs; the owner reads that before every send. A value
    that is reported must pass.
    """

    started_at: float
    channel_id: str
    target_id: str
    peer_sha256: str
    strict_host_check: bool
    listener: tuple[str, int] | None
    destination: tuple[str, int]
    runtime_sha256: str
    device: str
    node_schema_sha256: str
    helper_sha256: str
    checkpoint_file: str
    checkpoint_sha256: str
    pressure: str | None
    available_bytes: int | None
    render_idle: bool
    inference_idle: bool | None

    def verify(
        self, approval: MacImageApproval, start: float, now: float, *, reading: bool = False
    ) -> None:
        """A send needs every check. A read starts no work, so it needs no idle Mac or free memory."""
        pins = approval.pins
        if (
            type(self.started_at) not in (float, int)
            or not start <= self.started_at <= now
            or not math.isfinite(now)
            or now - start >= OBSERVATION_SECONDS
        ):
            raise MacLinkHold("Missing or stale Mac observation")
        if (
            self.target_id != IMAGE_TARGET
            or self.strict_host_check is not True
            or self.peer_sha256 != pins.peer_sha256
            or not isinstance(self.channel_id, str)
            or not _CHANNEL.fullmatch(self.channel_id)
            or self.listener not in (None, ("127.0.0.1", pins.listener_port))
            or self.destination != ("127.0.0.1", pins.destination_port)
        ):
            raise MacLinkHold("Mac forward identity mismatch")
        if (
            self.helper_sha256 != pins.sampler_sha256
            or self.runtime_sha256 != pins.runtime_sha256
            or self.device != "mps"
            or self.node_schema_sha256 != pins.node_schema_sha256
        ):
            raise MacLinkHold("Unverified Mac picture helper, runtime or nodes")
        if reading:
            return  # the receipt proves the checkpoint that made the picture
        approval.checkpoint.verify(self.checkpoint_file, self.checkpoint_sha256)
        memory_reported = self.pressure is not None or self.available_bytes is not None
        if (
            memory_reported
            and (
                self.pressure != "normal"
                or type(self.available_bytes) is not int
                or self.available_bytes < pins.minimum_available_bytes
            )
            or self.render_idle is not True
            or self.inference_idle not in (None, True)
        ):
            raise MacLinkHold("Mac busy or unified memory headroom unproven")


class MacImageConnector(Protocol):
    """One connection for one send or one read pass. Its owner always closes it.

    It authenticates the peer, bounds every answer and never retries, redirects or reconnects.
    ``submit`` sends at most once and passes on our own ``prompt_id``.
    """

    def observe(self, *, deadline: float) -> MacImageObservation: ...

    def submit(
        self, channel_id: str, *, prompt_id: str, graph: bytes, deadline: float
    ) -> bytes: ...

    def lookup(self, channel_id: str, prompt_id: str, *, deadline: float) -> bytes | None:
        """The acknowledgement for a known id, ``None`` when the Mac says it does not know it. Read-only."""
        ...

    def receipt(self, channel_id: str, prompt_id: str, *, deadline: float) -> bytes: ...

    def picture(
        self, channel_id: str, prompt_id: str, name: str, *, limit: int, deadline: float
    ) -> bytes:
        """The one finished picture, read once. Stops with an error past ``limit`` bytes. Read-only."""
        ...

    def close(self) -> None: ...


class MacImageLink:
    """One request on one channel."""

    def __init__(
        self,
        service: SerialAttemptService,
        request: MacImageRequest,
        approval: MacImageApproval,
        connector: MacImageConnector,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        identity = request.identity
        if (
            type(approval) is not MacImageApproval
            or request.checkpoint != approval.checkpoint
            or identity.target_id != IMAGE_TARGET
            or sha256(request.graph) != identity.request_sha256
            or service.bind(identity.job_id, identity.attempt_id) != identity
        ):
            raise MacLinkHold("Expected the frozen, approved Mac picture request")
        self._service = service
        self._request = request
        self._approval = approval
        self._connector = connector
        self._clock = clock
        self._channel_id: str | None = None
        self.picture: MacPicture | None = None
        #: Why the last receipt was refused. The queue's read pass logs that error but does not pass it on.
        self.refusal: MacImageRefusal | None = None

    def _observe(self, start: float, *, reading: bool = False) -> str:
        try:
            proof = self._connector.observe(deadline=start + OBSERVATION_SECONDS)
        except (OSError, EOFError):
            raise MacUnreachable("Mac observation unavailable") from None
        except _TRANSPORT:
            raise MacLinkHold("Mac observation unavailable") from None
        if type(proof) is not MacImageObservation:
            raise MacLinkHold("Missing Mac observation")
        proof.verify(self._approval, start, self._clock(), reading=reading)
        if self._channel_id not in (None, proof.channel_id):
            raise MacLinkHold("Mac forward changed")
        self._channel_id = proof.channel_id
        return proof.channel_id

    def preflight(self) -> None:
        """Point-in-time check before any attempt exists. Reserves nothing."""
        self._observe(self._clock())

    def dispatch(self, *, stopping: Callable[[], bool]) -> None:
        """At most one send. The durable revision fence is won first; a second caller never sends."""
        identity = self._request.identity
        attempt = self._service.recovery(identity.job_id).attempt
        if attempt.identity != identity or attempt.state != AttemptState.PREPARED:
            raise MacLinkHold("Expected the prepared Mac attempt")
        # Everything that can refuse without a send runs before the mark. The Mac's checkpoint hash is
        # part of this last observation.
        start = self._clock()
        channel = self._observe(start)
        deadline = start + OBSERVATION_SECONDS
        if stopping() or self._clock() >= deadline:
            raise MacLinkHold("Dispatch fenced or stale")
        unknown = self._service.record_dispatch_intent(attempt)
        try:
            raw = self._connector.submit(
                channel,
                prompt_id=self._request.prompt_id,
                graph=self._request.graph,
                deadline=deadline,
            )
        except _TRANSPORT:
            raise MacLinkHold("Mac send outcome unknown") from None
        self._service.acknowledge(unknown, read_acknowledgement(self._request, raw))

    def find_lost_send(self) -> bool:
        """Ask for our own id once. ``False`` proves nothing about the send, so the job stays held."""
        attempt = self._service.recovery(self._request.identity.job_id).attempt
        if (
            attempt.identity != self._request.identity
            or attempt.state != AttemptState.DISPATCH_UNKNOWN
        ):
            raise MacLinkHold("Expected a Mac send without an answer")
        start = self._clock()
        channel = self._observe(start, reading=True)
        try:
            raw = self._connector.lookup(
                channel, self._request.prompt_id, deadline=start + OBSERVATION_SECONDS
            )
        except _TRANSPORT:
            raise MacLinkHold("Mac read unavailable") from None
        if raw is None:
            return False
        self._service.acknowledge(attempt, read_acknowledgement(self._request, raw))
        return True

    def _pinned(self, acknowledgement: AttemptAcknowledgement) -> AttemptReceipt | None:
        attempt = self._service.recovery(self._request.identity.job_id).attempt
        if (
            attempt.identity != self._request.identity
            or attempt.acknowledgement != acknowledgement
            or attempt.state not in (AttemptState.ACKNOWLEDGED, AttemptState.RECEIPT_READY)
        ):
            raise MacLinkHold("Expected the current durable Mac acknowledgement")
        return attempt.receipt

    def read_receipt(self, acknowledgement: AttemptAcknowledgement) -> AttemptReceipt | None:
        """``None`` while the Mac still renders. A receipt that differs from the stored one is refused."""
        self.refusal = None
        pinned = self._pinned(acknowledgement)
        start = self._clock()
        channel = self._observe(start, reading=True)
        try:
            raw = self._connector.receipt(
                channel, acknowledgement.prompt_id, deadline=start + OBSERVATION_SECONDS
            )
        except _TRANSPORT:
            raise MacLinkHold("Mac read unavailable") from None
        try:
            found = read_receipt(self._request, raw)
            receipt = None if found is None else found[0]
            if pinned is not None and receipt != pinned:
                raise MacImageRefusal("The Mac changed its receipt")
        except MacImageRefusal as exc:
            self.refusal = exc
            raise
        self.picture = None if found is None else found[1]
        return receipt

    def fetch_picture(self, receipt: AttemptReceipt) -> tuple[MacPicture, bytes]:
        """One bounded read of the picture that the stored receipt names. The caller checks the bytes."""
        if self.picture is None and self.read_receipt(receipt.acknowledgement) != receipt:
            raise MacImageRefusal("The Mac changed its receipt")
        picture = self.picture
        if picture is None or picture.acknowledgement != receipt.acknowledgement:
            raise MacImageRefusal("The receipt names no picture")
        start = self._clock()
        channel = self._observe(start, reading=True)
        try:
            body = self._connector.picture(
                channel,
                receipt.acknowledgement.prompt_id,
                picture.name,
                limit=MAX_PICTURE_BYTES,
                deadline=start + PICTURE_SECONDS,
            )
        except _TRANSPORT:
            raise MacLinkHold("Mac read unavailable") from None
        if type(body) is not bytes or len(body) > MAX_PICTURE_BYTES:
            raise MacImageRefusal("The Mac's picture is too large")
        return picture, body
