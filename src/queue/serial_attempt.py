"""Typed, inert attempt contract for the disabled serial pilot (no transport)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from enum import Enum
from typing import Any


class AttemptConflict(RuntimeError):
    """Stale, malformed or unauthorized attempt operation; retain ownership."""


def fixture_policy(target_id: str) -> dict[str, Any]:
    """Only for an explicitly targeted offline fixture. Never a production default."""
    if target_id not in ("windows_pilot", "mac_pilot"):
        raise AttemptConflict("Unknown offline fixture target")
    return {
        "version": 1,
        "mode": "synthetic_fixture",
        "backend_id": "comfy",
        "target_id": target_id,
    }


#: Frozen in the job's provenance when the owner confirms one send. Both Mac routes use this one key, so the
#: queue hold and the database writer fence cover both.
CONSENT_KEY = "serial_mac_consent"
VIDEO_TARGET = "mac_pilot"
IMAGE_TARGET = "mac_image"


#: The operator's worker for this job, frozen beside the consent (FARM-1A). A job without it runs on this PC.
CHOICE_KEY = "worker_choice"
MAC_TARGETS = (VIDEO_TARGET, IMAGE_TARGET)
#: Not a target: the job names another worker, but nobody can read which. It runs nowhere.
UNREADABLE = "unreadable"


def worker_choice(target: str, job_id: str) -> dict[str, Any]:
    """The frozen choice of one Mac route for one job. "This PC" is the default and writes nothing."""
    if target not in MAC_TARGETS:
        raise AttemptConflict("Unknown worker")
    return {"version": 1, "worker": "mac", "target": target, "job_id": job_id}


def read_choice(metadata: Any, job_id: str) -> str:
    """``""`` for this PC, else the Mac target, else ``UNREADABLE``. Never a guess in favour of this PC.

    A consent without a choice is a Mac job from before the choice existed. The job id is part of both, so a
    copy under a new id reads as ``UNREADABLE`` instead of inheriting the worker.
    """
    if not isinstance(metadata, Mapping) or not (CHOICE_KEY in metadata or CONSENT_KEY in metadata):
        return ""
    consent = metadata.get(CONSENT_KEY)
    if not isinstance(consent, Mapping) or consent.get("job_id") != job_id:
        return UNREADABLE
    target = consent.get("target")
    if target not in MAC_TARGETS:
        return UNREADABLE
    if CHOICE_KEY in metadata:
        choice = metadata[CHOICE_KEY]
        if (
            not isinstance(choice, Mapping)
            or type(choice.get("version")) is not int
            or dict(choice) != worker_choice(target, job_id)
        ):
            return UNREADABLE
    return str(target)


def chosen_worker(record: Any) -> str:
    """``read_choice`` for a job record."""
    return read_choice(
        getattr(record, "extra_metadata", None), str(getattr(record, "job_id", "") or "")
    )


def _worker(chosen: str) -> str:
    return UNREADABLE if chosen == UNREADABLE else "mac" if chosen else "local"


def worker_of(record: Any) -> str:
    """``local`` (this PC), ``mac`` or ``unreadable``, whichever Mac route it names."""
    return _worker(chosen_worker(record))


def worker_of_snapshot(snapshot: Any, job_id: str = "") -> str:
    """``worker_of`` for a stored History snapshot. One that names no worker is this PC's."""

    def part(value: Any, key: str) -> Any:
        return value.get(key) if isinstance(value, Mapping) else None

    job = part(snapshot, "normalized_job")
    metadata = part(part(job, "provenance"), "metadata")
    return _worker(read_choice(metadata, str(part(job, "job_id") or job_id)))


def worker_of_job(job: Any) -> str:
    """``worker_of`` for a queue job. One without a record is this PC's, as everywhere else in the queue."""
    return worker_of(getattr(job, "_normalized_record", None))


def pc_jobs[T](jobs: Iterable[T]) -> list[T]:
    """Only the jobs of this PC, for a reader that asks about this computer."""
    return [job for job in jobs if worker_of_job(job) == "local"]


def pc_first[T](jobs: Iterable[T]) -> list[T]:
    """The same jobs with this PC's in front; otherwise their order is kept.

    The one order of every ``running_jobs()``, so a reader that can show or stop only one job takes the PC's.
    """
    return sorted(jobs, key=lambda job: worker_of_job(job) != "local")


def worker_words(chosen: str) -> str:
    """What a queue or History row adds to a job's name. Nothing for a job of this PC."""
    if chosen == UNREADABLE:
        return "unreadable worker choice"
    return "on the Mac" if chosen else ""


def picture_bound(record: Any) -> bool:
    """A Mac job that is not the video pilot's. An unreadable one counts, so it never runs here."""
    return worker_of(record) != "local" and chosen_worker(record) != VIDEO_TARGET


def serial_stages(record: Any) -> list[str]:
    """The only stage plan the serial handler takes for this job."""
    return ["txt2img"] if picture_bound(record) else ["video_workflow"]


def targeted(record: Any) -> bool:
    """Detect either mirror before any local runtime work. Validation still requires both."""
    if worker_of(record) != "local":
        return True

    def external(stage: Any) -> bool:
        if not isinstance(stage, Mapping):
            return False
        execution = stage.get("video_execution")
        contract = execution.get("admission_contract") if isinstance(execution, Mapping) else None
        return isinstance(contract, Mapping) and contract.get("target_policy") != {
            "version": 1,
            "mode": "local_only",
            "backend_id": "comfy",
        }

    config = getattr(record, "config", None)
    return isinstance(config, Mapping) and (
        external(config.get("video_workflow"))
        or any(external(getattr(stage, "extra", None)) for stage in getattr(record, "stages", ()))
    )


class AttemptState(str, Enum):
    PREPARED = "prepared"
    DISPATCH_UNKNOWN = "dispatch_unknown"
    ACKNOWLEDGED = "acknowledged"
    RECEIPT_READY = "receipt_ready"
    COMPLETED = "completed"
    FAILED = "failed"
    # The owner checked the Mac and gave the slot back. Terminal, no claim about the render.
    RELEASED = "released"


class ReceiptOutcome(str, Enum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"


def _identifier(value: str) -> None:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise AttemptConflict("Expected an opaque identifier, not an address or path")


def _digest(value: str) -> None:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise AttemptConflict("Expected a lowercase SHA-256 identity")


@dataclass(frozen=True)
class AttemptIdentity:
    job_id: str
    attempt_id: str
    target_id: str
    njr_fingerprint: str
    prepared_input_sha256: str
    request_sha256: str

    def __post_init__(self) -> None:
        for value in (self.job_id, self.attempt_id, self.target_id):
            _identifier(value)
        for value in (self.njr_fingerprint, self.prepared_input_sha256, self.request_sha256):
            _digest(value)


@dataclass(frozen=True)
class AttemptAcknowledgement:
    identity: AttemptIdentity
    prompt_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.identity, AttemptIdentity):
            raise AttemptConflict("Expected a typed attempt identity")
        _identifier(self.prompt_id)


@dataclass(frozen=True)
class AttemptReceipt:
    acknowledgement: AttemptAcknowledgement
    outcome: ReceiptOutcome
    receipt_sha256: str

    def __post_init__(self) -> None:
        if not isinstance(self.acknowledgement, AttemptAcknowledgement):
            raise AttemptConflict("Expected a typed acknowledgement")
        _digest(self.receipt_sha256)
        if not isinstance(self.outcome, ReceiptOutcome):
            raise AttemptConflict("Unknown receipt outcome")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SerialAttempt:
    identity: AttemptIdentity
    revision: int = 0
    state: AttemptState = AttemptState.PREPARED
    acknowledgement: AttemptAcknowledgement | None = None
    receipt: AttemptReceipt | None = None
    version: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.identity, AttemptIdentity):
            raise AttemptConflict("Expected a typed attempt identity")
        if self.acknowledgement is not None and not isinstance(
            self.acknowledgement, AttemptAcknowledgement
        ):
            raise AttemptConflict("Expected a typed acknowledgement")
        if self.receipt is not None and not isinstance(self.receipt, AttemptReceipt):
            raise AttemptConflict("Expected a typed receipt")
        if type(self.version) is not int or self.version != 1:
            raise AttemptConflict("Unsupported attempt version")
        if type(self.revision) is not int or self.revision < 0:
            raise AttemptConflict("Invalid attempt revision")
        if not isinstance(self.state, AttemptState):
            raise AttemptConflict("Unknown attempt state")
        needs_ack = self.state not in {AttemptState.PREPARED, AttemptState.DISPATCH_UNKNOWN}
        needs_receipt = self.state in {
            AttemptState.RECEIPT_READY,
            AttemptState.COMPLETED,
            AttemptState.FAILED,
        }
        released = self.state == AttemptState.RELEASED
        if not released and needs_ack != (self.acknowledgement is not None):
            raise AttemptConflict("Attempt acknowledgement/state mismatch")
        if not released and needs_receipt != (self.receipt is not None):
            raise AttemptConflict("Attempt receipt/state mismatch")
        if self.acknowledgement and self.acknowledgement.identity != self.identity:
            raise AttemptConflict("Acknowledgement belongs to another attempt")
        if self.receipt and self.receipt.acknowledgement != self.acknowledgement:
            raise AttemptConflict("Receipt belongs to another acknowledgement")
        if (
            self.state == AttemptState.COMPLETED
            and self.receipt is not None
            and self.receipt.outcome != ReceiptOutcome.SUCCEEDED
        ):
            raise AttemptConflict("Completion requires a successful receipt")
        if (
            self.state == AttemptState.FAILED
            and self.receipt is not None
            and self.receipt.outcome != ReceiptOutcome.FAILED
        ):
            raise AttemptConflict("Failure requires a failed receipt")

    def dispatch_intent(self) -> SerialAttempt:
        if self.state != AttemptState.PREPARED:
            raise AttemptConflict("Dispatch already fenced; never resubmit")
        return replace(self, revision=self.revision + 1, state=AttemptState.DISPATCH_UNKNOWN)

    def acknowledge(self, acknowledgement: AttemptAcknowledgement) -> SerialAttempt:
        if self.acknowledgement == acknowledgement:
            return self
        if self.state != AttemptState.DISPATCH_UNKNOWN:
            raise AttemptConflict("Acknowledgement requires dispatch intent")
        return replace(
            self,
            revision=self.revision + 1,
            state=AttemptState.ACKNOWLEDGED,
            acknowledgement=acknowledgement,
        )

    def observe(self, receipt: AttemptReceipt) -> SerialAttempt:
        if self.receipt == receipt:
            return self
        if self.state != AttemptState.ACKNOWLEDGED:
            raise AttemptConflict("Receipt requires the exact acknowledgement")
        return replace(
            self, revision=self.revision + 1, state=AttemptState.RECEIPT_READY, receipt=receipt
        )

    def finish(self) -> SerialAttempt:
        if self.state != AttemptState.RECEIPT_READY or self.receipt is None:
            raise AttemptConflict("Completion requires a validated terminal receipt")
        state = (
            AttemptState.COMPLETED
            if self.receipt.outcome == ReceiptOutcome.SUCCEEDED
            else AttemptState.FAILED
        )
        return replace(self, revision=self.revision + 1, state=state)

    def release(self) -> SerialAttempt:
        """Owner decision only. Keeps whatever evidence exists; nothing can dispatch afterwards."""
        if self.state in {AttemptState.COMPLETED, AttemptState.FAILED, AttemptState.RELEASED}:
            raise AttemptConflict("Attempt already ended")
        return replace(self, revision=self.revision + 1, state=AttemptState.RELEASED)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> SerialAttempt:
        # Strict shape/version decoding: a future or corrupt attempt cannot become
        # an unmarked ordinary job and accidentally enter whole-job recovery.
        try:
            data = dict(raw)
            data["identity"] = AttemptIdentity(**data["identity"])
            data["state"] = AttemptState(data["state"])
            ack = data.get("acknowledgement")
            if ack is not None:
                data["acknowledgement"] = AttemptAcknowledgement(
                    identity=AttemptIdentity(**ack["identity"]), prompt_id=ack["prompt_id"]
                )
                if set(ack) != {"identity", "prompt_id"}:
                    raise AttemptConflict("Unknown acknowledgement fields")
            receipt = data.get("receipt")
            if receipt is not None:
                ack = receipt["acknowledgement"]
                data["receipt"] = AttemptReceipt(
                    AttemptAcknowledgement(AttemptIdentity(**ack["identity"]), ack["prompt_id"]),
                    ReceiptOutcome(receipt["outcome"]),
                    receipt["receipt_sha256"],
                )
                if set(receipt) != {"acknowledgement", "outcome", "receipt_sha256"} or set(ack) != {
                    "identity",
                    "prompt_id",
                }:
                    raise AttemptConflict("Unknown receipt fields")
            if set(data) != {
                "identity",
                "revision",
                "state",
                "acknowledgement",
                "receipt",
                "version",
            }:
                raise AttemptConflict("Incomplete attempt record")
            return cls(**data)
        except (KeyError, TypeError, ValueError) as exc:
            raise AttemptConflict("Malformed durable attempt") from exc
