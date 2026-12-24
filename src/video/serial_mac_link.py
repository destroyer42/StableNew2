"""Bounded authenticated synthetic submission, receipt and frame adapters."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from copy import deepcopy
from typing import Any

from src.queue.serial_attempt import (
    AttemptAcknowledgement,
    AttemptIdentity,
    AttemptReceipt,
    AttemptState,
    ReceiptOutcome,
)
from src.services.serial_attempt_service import SerialAttemptService
from src.video.serial_attempt_binding import fixture_output_prefix
from src.video.serial_mac_forward import (
    OBSERVATION_SECONDS,
    MacApproval,
    MacDispatchForward,
    MacForward,
    MacLinkHold,
    MacObservation,
    MacUnreachable,
)
from src.video.serial_result_contract import (
    MAX_FRAME_BYTES,
    MAX_MANIFEST_BYTES,
    MAX_TOTAL_FRAME_BYTES,
    PilotResultContract,
    canonical_bytes,
    frame_receipt_digest,
    sha256,
    validate_frame_receipt,
)


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise MacLinkHold("Duplicate receipt field")
    return result


def _receipt(
    ack: AttemptAcknowledgement, raw: bytes
) -> tuple[AttemptReceipt | None, dict[str, Any] | None]:
    """Only a terminal observation on the authenticated channel can supply a receipt."""
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    identity = ack.identity
    if (
        type(data) is not dict
        or set(data) != {"prompt_id", "request_sha256", "prepared_input_sha256", "status", "frames"}
        or data["prompt_id"] != ack.prompt_id
        or data["request_sha256"] != identity.request_sha256
        or data["prepared_input_sha256"] != identity.prepared_input_sha256
    ):
        raise MacLinkHold("Mismatched Mac receipt")
    evidence = data["frames"]
    if data["status"] == "pending" and evidence is None:
        return None, None
    if data["status"] == "failed" and evidence is None:
        return AttemptReceipt(ack, ReceiptOutcome.FAILED, sha256(canonical_bytes(data))), None
    if data["status"] != "succeeded" or not isinstance(evidence, dict):
        raise MacLinkHold("Unknown Mac outcome")
    node = evidence["node"]
    if (
        type(node) is not dict
        or set(node) != {"images"}
        or type(node["images"]) is not list
        or len(node["images"]) != 17
        or any(
            type(item) is not dict or set(item) != {"type", "filename", "subfolder"}
            for item in node["images"]
        )
    ):
        raise MacLinkHold("Unexpected Mac output descriptors")
    prefix = fixture_output_prefix(identity.job_id, identity.attempt_id)
    receipt = AttemptReceipt(ack, ReceiptOutcome.SUCCEEDED, frame_receipt_digest(ack, evidence))
    validate_frame_receipt(PilotResultContract(ack, prefix), receipt, evidence)
    return receipt, evidence


class SerialMacLink:
    """One explicitly bound synthetic attempt. No reusable readiness or lifecycle writes."""

    def __init__(
        self,
        service: SerialAttemptService,
        identity: AttemptIdentity,
        approval: MacApproval,
        forward: MacForward,
        *,
        enabled: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if enabled is not True or type(approval) is not MacApproval:
            raise MacLinkHold("Mac link disabled or missing approval")
        if (
            identity.target_id != "mac_pilot"
            or service.bind(identity.job_id, identity.attempt_id) != identity
        ):
            raise MacLinkHold("Expected the frozen synthetic Mac request")
        self._service = service
        self._identity = identity
        self._approval = approval
        self._forward = forward
        self._clock = clock
        self._channel_id: str | None = None
        self._receipt: AttemptReceipt | None = None
        self._evidence: dict[str, Any] | None = None
        self._remaining = MAX_TOTAL_FRAME_BYTES

    def _observe(self, start: float, *, reading: bool = False) -> MacObservation:
        proof = self._forward.observe(deadline=start + OBSERVATION_SECONDS)
        if type(proof) is not MacObservation:
            raise MacLinkHold("Missing Mac observation")
        proof.verify(self._approval, start, self._clock(), reading=reading)
        if self._channel_id is not None and self._channel_id != proof.channel_id:
            raise MacLinkHold("Mac forward changed")
        self._channel_id = proof.channel_id
        return proof

    def preflight(self) -> None:
        """Point-in-time check only. Cannot authorize dispatch or reserve a host."""
        identity = self._identity
        if self._service.bind(identity.job_id, identity.attempt_id) != identity:
            raise MacLinkHold("Synthetic request changed")
        try:
            self._observe(self._clock())
        except (OSError, EOFError):
            raise MacUnreachable("Mac observation unavailable") from None
        except (ValueError, TypeError):
            raise MacLinkHold("Mac observation unavailable") from None

    def dispatch(
        self,
        forward: MacDispatchForward,
        graph: bytes,
        prepared: bytes,
        *,
        stopping: Callable[[], bool],
    ) -> AttemptAcknowledgement:
        """Win the durable revision fence here. A second caller can never issue a second POST."""
        identity = self._identity
        if (
            forward is not self._forward
            or sha256(graph) != identity.request_sha256
            or sha256(prepared) != identity.prepared_input_sha256
        ):
            raise MacLinkHold("Synthetic dispatch mismatch")
        attempt = self._service.recovery(identity.job_id).attempt
        if attempt.identity != identity or attempt.state != AttemptState.PREPARED:
            raise MacLinkHold("Expected the prepared Mac attempt")
        self.preflight()
        # Everything that can refuse without a POST runs before the durable intent, so a
        # fence, a lost observation or a stale proof leaves the attempt PREPARED, never UNKNOWN.
        start = self._clock()
        try:
            proof = self._observe(start)
        except (OSError, ValueError, TypeError, EOFError):
            raise MacLinkHold("Mac observation unavailable") from None
        deadline = start + OBSERVATION_SECONDS
        if stopping() or self._clock() >= deadline:
            raise MacLinkHold("Dispatch fenced or stale")
        unknown = self._service.record_dispatch_intent(attempt)
        # After the intent only the transport can fail; its outcome is UNKNOWN by design.
        raw = forward.submit(proof.channel_id, graph=graph, prepared=prepared, deadline=deadline)
        # The channel must still be authenticated. A submitted render can now be busy.
        if type(raw) is not bytes or not 0 < len(raw) <= 1024 or self._clock() >= deadline:
            raise MacLinkHold("Missing or late Mac acknowledgement")
        try:
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
            if (
                type(data) is not dict
                or set(data) != {"prompt_id", "request_sha256", "prepared_input_sha256"}
                or data["request_sha256"] != identity.request_sha256
                or data["prepared_input_sha256"] != identity.prepared_input_sha256
            ):
                raise MacLinkHold("Unexpected Mac acknowledgement")
            ack = AttemptAcknowledgement(identity, data["prompt_id"])
        except (ValueError, TypeError, RecursionError):
            raise MacLinkHold("Invalid Mac acknowledgement") from None
        self._service.acknowledge(unknown, ack)
        return ack

    def _authorize(self, ack: AttemptAcknowledgement) -> AttemptReceipt | None:
        if ack.identity != self._identity:
            raise MacLinkHold("Wrong Mac attempt")
        attempt = self._service.recovery(self._identity.job_id).attempt
        if (
            attempt.acknowledgement != ack
            or attempt.state not in (AttemptState.ACKNOWLEDGED, AttemptState.RECEIPT_READY)
            or (attempt.receipt and self._receipt and self._receipt != attempt.receipt)
        ):
            raise MacLinkHold("Expected the current durable Mac acknowledgement and receipt")
        return attempt.receipt

    def _read(self, ack: AttemptAcknowledgement, frame: str | None, limit: int) -> bytes:
        start = self._clock()
        deadline = start + OBSERVATION_SECONDS
        try:
            proof = self._observe(start, reading=True)
            buffer = bytearray(limit + 1)
            used = 0
            with self._forward.open_read(
                proof.channel_id, ack.prompt_id, frame=frame, limit=limit, deadline=deadline
            ) as stream:
                while True:
                    if self._clock() >= deadline:
                        raise MacLinkHold("Mac response timed out")
                    view = memoryview(buffer)[used : used + 65536]
                    count = stream.readinto(view, deadline=deadline)
                    if (
                        type(count) is not int
                        or not 0 <= count <= len(view)
                        or used + count > limit
                    ):
                        raise MacLinkHold("Mac response exceeded bound")
                    if count == 0:
                        break
                    used += count
            self._observe(start, reading=True)
            if not used:
                raise MacLinkHold("Empty Mac response")
            return bytes(memoryview(buffer)[:used])
        except (OSError, ValueError, TypeError, EOFError):
            raise MacLinkHold("Mac read unavailable") from None

    def read_receipt(self, acknowledgement: AttemptAcknowledgement) -> AttemptReceipt | None:
        self._authorize(acknowledgement)
        raw = self._read(acknowledgement, None, MAX_MANIFEST_BYTES // 2)
        try:
            receipt, evidence = _receipt(acknowledgement, raw)
        except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
            raise MacLinkHold("Invalid Mac receipt") from None
        pinned = self._authorize(acknowledgement) or self._receipt
        if pinned is not None and receipt != pinned:
            raise MacLinkHold("Mac receipt changed")
        self._receipt, self._evidence = receipt, evidence
        return receipt

    def frame_evidence(self) -> dict[str, Any]:
        if self._evidence is None:
            raise MacLinkHold("No verified frame evidence")
        return deepcopy(self._evidence)

    def read_frame(
        self, acknowledgement: AttemptAcknowledgement, name: str, *, max_bytes: int
    ) -> bytes:
        self._authorize(acknowledgement)
        if (
            self._evidence is None
            or type(name) is not str
            or name not in self._evidence["sha256"]
            or type(max_bytes) is not int
            or max_bytes <= 0
            or self._remaining <= 0
        ):
            raise MacLinkHold("Expected an allowlisted, bounded Mac frame")
        body = self._read(acknowledgement, name, min(max_bytes, MAX_FRAME_BYTES, self._remaining))
        self._remaining -= len(body)
        self._authorize(acknowledgement)
        if sha256(body) != self._evidence["sha256"][name]:
            raise MacLinkHold("Mac frame digest mismatch")
        return body
