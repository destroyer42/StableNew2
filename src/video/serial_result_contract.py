"""Frozen, offline-only 5B pilot collection contracts. No transport or activation."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from fractions import Fraction
from typing import Any, Protocol

from src.queue.serial_attempt import AttemptAcknowledgement, AttemptReceipt, ReceiptOutcome
from src.video.artifact_conformance import PngFrames, validate_comfy_artifact

MAX_FRAME_BYTES = 8 * 1024 * 1024
MAX_TOTAL_FRAME_BYTES = 64 * 1024 * 1024
MAX_VIDEO_BYTES = 64 * 1024 * 1024
MAX_MANIFEST_BYTES = 256 * 1024


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def sha256(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


@dataclass(frozen=True)
class PilotResultContract:
    """Trusted caller freezes these from the admitted request, before collection.

    This tranche supports the matched 17-frame 480x832, 24fps PNG pilot only.
    It does not prove that a supplied acknowledgement describes that request.
    """

    acknowledgement: AttemptAcknowledgement
    output_prefix: str
    width: int = 480
    height: int = 832
    frame_count: int = 17
    fps: int = 24
    output_node_id: str = "11"

    def __post_init__(self) -> None:
        if not isinstance(self.acknowledgement, AttemptAcknowledgement):
            raise ValueError("Expected the frozen acknowledgement")
        numbers = (self.width, self.height, self.frame_count, self.fps)
        if any(type(value) is not int for value in numbers) or numbers != (480, 832, 17, 24):
            raise ValueError("Only the exact matched 5B pilot output is supported")
        if self.output_node_id != "11":
            raise ValueError("Expected the registered 5B SaveImage node")
        if (
            not isinstance(self.output_prefix, str)
            or len(self.output_prefix) > 240
            or not re.fullmatch(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", self.output_prefix)
        ):
            raise ValueError("Expected a frozen relative SaveImage prefix")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ReadOnlyFrameSource(Protocol):
    """Future authenticated adapter binds target/prompt and caps allocation/time.

    Only these validated output-relative names may be read. The adapter must
    enforce max_bytes before allocating a response and impose its own deadline.
    The collector independently rejects an oversized returned body.
    """

    def read_frame(
        self, acknowledgement: AttemptAcknowledgement, name: str, *, max_bytes: int
    ) -> bytes: ...


def frame_receipt_digest(acknowledgement: AttemptAcknowledgement, evidence: dict[str, Any]) -> str:
    """Bind the terminal success receipt to the exact selected node and frame hashes.

    This is integrity/identity binding, never target authentication. Transport
    adapters must obtain authenticated evidence before constructing the receipt.
    """
    return sha256(canonical_bytes({"acknowledgement": asdict(acknowledgement), "frames": evidence}))


def validate_frame_receipt(
    contract: PilotResultContract, receipt: AttemptReceipt, evidence: dict[str, Any]
) -> PngFrames:
    # Bound and snapshot JSON before inspecting any untrusted collections.
    if len(canonical_bytes(evidence)) > MAX_MANIFEST_BYTES // 2:
        raise ValueError("Frame receipt exceeds metadata bound")
    if (
        receipt.acknowledgement != contract.acknowledgement
        or receipt.outcome != ReceiptOutcome.SUCCEEDED
    ):
        raise ValueError("Expected a matching successful receipt")
    if receipt.receipt_sha256 != frame_receipt_digest(contract.acknowledgement, evidence):
        raise ValueError("Frame receipt digest mismatch")
    if (
        set(evidence) != {"node_id", "node", "sha256"}
        or evidence["node_id"] != contract.output_node_id
    ):
        raise ValueError("Expected only the selected output node")
    sequence = validate_comfy_artifact(
        evidence["node"],
        mode="frames",
        frame_count=contract.frame_count,
        fps=Fraction(contract.fps),
    )
    assert isinstance(sequence, PngFrames)
    hashes = evidence["sha256"]
    if not isinstance(hashes, dict) or set(hashes) != set(sequence.paths):
        raise ValueError("Expected exactly one digest per selected frame")
    # Match the full frozen prefix, including its folder, without using it locally.
    pattern = re.compile(re.escape(contract.output_prefix) + r"_([0-9]+)_\.png")
    for index, name in enumerate(sequence.paths, 1):
        match = pattern.fullmatch(name)
        if match is None or int(match[1]) != index:
            raise ValueError("Frame prefix or ordinal does not match the frozen output")
        if not isinstance(hashes[name], str) or not re.fullmatch(r"[0-9a-f]{64}", hashes[name]):
            raise ValueError("Invalid frame digest")
    return sequence
