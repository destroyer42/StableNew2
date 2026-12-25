"""150E. Temporary Windows authority, synthetic input and an in-memory forward only."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest

from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import AttemptAcknowledgement, AttemptConflict, ReceiptOutcome
from src.queue.serial_attempt_repository import advance_attempt, read_binding_snapshot
from src.queue.serial_attempt_runtime import SerialRecoveryAdapters, reconcile_serial_attempts
from src.services.serial_attempt_service import SerialAttemptService
from src.video.serial_attempt_binding import fixture_output_prefix, fixture_payload
from src.video.serial_mac_forward import MacApproval, MacLinkHold, MacObservation
from src.video.serial_mac_link import SerialMacLink
from src.video.serial_result_contract import (
    MAX_FRAME_BYTES,
    MAX_MANIFEST_BYTES,
    PilotResultContract,
    canonical_bytes,
    sha256,
    validate_frame_receipt,
)
from src.video.video_adapter_contract import ModelAsset
from tests.helpers.serial_pilot import PNG, pilot_job
from tests.video.test_video_adapter_contract import CLIP, UNET, VAE

APPROVAL = MacApproval("a" * 64, 15001, 15002, "b" * 64, "c" * 64, "d" * 64, 1024)
MODELS = (
    ModelAsset("diffusion_model", *UNET),
    ModelAsset("text_encoder", *CLIP),
    ModelAsset("vae", *VAE),
)
PROOF = MacObservation(
    10.0,
    "channel",
    "mac_pilot",
    "a" * 64,
    True,
    ("127.0.0.1", 15001),
    ("127.0.0.1", 15002),
    "b" * 64,
    "mps",
    MODELS,
    "c" * 64,
    "d" * 64,
    "normal",
    1024,
    True,
    True,
)


class FakeForward:
    now = 10.0
    proof = PROOF
    drift = None
    fault = None
    raw = None
    observations = 0
    closed = 0
    frame = PNG

    def __init__(self, identity):
        self.calls = []
        prefix = fixture_output_prefix(identity.job_id, identity.attempt_id)
        self.names = [f"{prefix}_{i:05d}_.png" for i in range(1, 18)]
        self.data = {
            "prompt_id": "prompt",
            "request_sha256": identity.request_sha256,
            "prepared_input_sha256": sha256(PNG),
            "status": "succeeded",
            "frames": {
                "node_id": "11",
                "node": {
                    "images": [
                        {"type": "output", "subfolder": "stablenew", "filename": name.split("/")[1]}
                        for name in self.names
                    ]
                },
                "sha256": dict.fromkeys(self.names, sha256(PNG)),
            },
        }

    def observe(self, *, deadline):
        self.observations += 1
        if self.fault == "observe":
            raise ConnectionError
        return self.proof

    @contextmanager
    def open_read(self, channel_id, prompt_id, *, frame, limit, deadline):
        assert deadline == 15.0
        self.calls.append((channel_id, prompt_id, frame, limit))
        if self.fault == "open":
            raise TimeoutError
        self.body = (
            self.frame
            if frame
            else (self.raw if self.raw is not None else canonical_bytes(self.data))
        )
        self.offset = 0
        try:
            yield self
        finally:
            self.closed += 1
            if self.drift:
                self.proof = replace(self.proof, **self.drift)
            if self.fault == "close":
                raise ConnectionResetError

    def readinto(self, buffer, *, deadline):
        assert deadline == 15.0 and len(buffer) <= 65536
        if self.fault == "stalled":
            self.now = deadline
        if self.fault == "partial" and self.offset:
            raise ConnectionResetError
        size = min(len(buffer), len(self.body) - self.offset, 777)
        buffer[:size] = self.body[self.offset : self.offset + size]
        self.offset += size
        return size


@pytest.fixture
def pilot(tmp_path):
    with JobRepository(tmp_path / "link.sqlite") as repo:
        service = SerialAttemptService(repo, authorized_target_id="mac_pilot", enabled=True)
        yield repo, JobQueue(repository=repo), service


@pytest.fixture
def case(pilot, tmp_path):
    repo, queue, service = pilot
    queue.submit(pilot_job(tmp_path, "clip"))
    queue.claim_next_job()
    identity = service.bind("clip", "take")
    forward = FakeForward(identity)
    ack = AttemptAcknowledgement(identity, "prompt")

    def link():
        return SerialMacLink(
            service, identity, APPROVAL, forward, enabled=True, clock=lambda: forward.now
        )

    def acknowledge():
        unknown = service.record_dispatch_intent(service.begin(identity))
        return service.acknowledge(unknown, ack)

    return SimpleNamespace(
        repo=repo,
        queue=queue,
        service=service,
        ack=ack,
        forward=forward,
        new=link,
        link=link(),
        acknowledge=acknowledge,
    )


@pytest.fixture(scope="module")
def acknowledged(tmp_path_factory):
    # Read-only authority shared by wire-format cases. Every channel and buffer is fresh.
    root = tmp_path_factory.mktemp("mac-receipt")
    with JobRepository(root / "link.sqlite") as repo:
        service = SerialAttemptService(repo, authorized_target_id="mac_pilot", enabled=True)
        queue = JobQueue(repository=repo)
        queue.submit(pilot_job(root, "clip"))
        queue.claim_next_job()
        ack = AttemptAcknowledgement(service.bind("clip", "take"), "prompt")
        service.acknowledge(service.record_dispatch_intent(service.begin(ack.identity)), ack)
        yield service, ack


@pytest.fixture
def wire(acknowledged):
    service, ack = acknowledged
    forward = FakeForward(ack.identity)
    link = SerialMacLink(
        service, ack.identity, APPROVAL, forward, enabled=True, clock=lambda: forward.now
    )
    return SimpleNamespace(ack=ack, forward=forward, link=link)


def test_disabled_and_wrong_request_never_observe(case, tmp_path):
    identity = case.ack.identity
    with pytest.raises(MacLinkHold):
        SerialMacLink(case.service, identity, APPROVAL, case.forward)
    for changed in (
        replace(identity, target_id="windows_pilot"),
        replace(identity, request_sha256="0" * 64),
    ):
        with pytest.raises(MacLinkHold):
            SerialMacLink(case.service, changed, APPROVAL, case.forward, enabled=True)
    (tmp_path / "prepared.png").write_bytes(PNG + b"drift")
    with pytest.raises(AttemptConflict):
        case.link.preflight()
    assert not case.forward.observations


@pytest.mark.parametrize("target", [None, "legacy", "windows_pilot"])
def test_local_job_cannot_acquire_mac_link(pilot, tmp_path, target):
    _, queue, service = pilot
    queue.submit(pilot_job(tmp_path, "clip", target))
    queue.claim_next_job()
    with pytest.raises(AttemptConflict):
        service.bind("clip", "take")


@pytest.mark.parametrize(
    "change",
    [
        {"peer_sha256": "wrong"},
        {"strict_host_check": 1},
        {"target_id": "windows_pilot"},
        {"channel_id": ""},
        {"listener": ("0.0.0.0", 15001)},
        {"listener": ("127.0.0.1", 15003)},
        {"destination": ("mac", 15002)},
        {"destination": ("127.0.0.1", 15001)},
        {"runtime_sha256": None},
        {"device": "cuda"},
        {"node_schema_sha256": "f" * 64},
        {"models": MODELS[:-1]},
        {"models": (replace(MODELS[0], sha256="f" * 64), *MODELS[1:])},
        {"models": (MODELS[0], replace(MODELS[1], file="fp16"), MODELS[2])},
        {"started_at": 9.9},
        {"started_at": 11},
        {"started_at": float("nan")},
        {"started_at": None},
        {"sampler_sha256": None},
        {"pressure": "warning"},
        {"pressure": "unknown"},
        {"available_bytes": None},
        {"available_bytes": True},
        {"available_bytes": 1023},
        {"render_idle": False},
        {"inference_idle": False},
        {"render_idle": None},
    ],
)
def test_unproven_or_busy_observation(change):
    with pytest.raises(MacLinkHold):
        replace(PROOF, **change).verify(APPROVAL, 10.0, 10.0)


def test_wrong_peer_holds_in_existing_recovery(case):
    current = case.acknowledge()
    case.forward.proof = replace(PROOF, peer_sha256="f" * 64)
    with pytest.raises(MacLinkHold):
        case.link.preflight()
    adapters = SerialRecoveryAdapters("mac_pilot", case.link, SimpleNamespace(), enabled=True)
    reconcile_serial_attempts(case.queue, adapters)
    assert case.service.recovery("clip").attempt == current
    assert not case.forward.calls


def test_only_durable_ack_and_allowlisted_names(case):
    case.link.preflight()
    case.acknowledge()
    for wrong in (
        replace(case.ack, prompt_id="other"),
        replace(case.ack, identity=replace(case.ack.identity, target_id="windows_pilot")),
    ):
        with pytest.raises(MacLinkHold):
            case.link.read_receipt(wrong)
    with pytest.raises(MacLinkHold):
        case.link.read_frame(case.ack, case.forward.names[0], max_bytes=1000)
    assert not case.forward.calls
    receipt = case.link.read_receipt(case.ack)
    assert case.forward.calls == [("channel", "prompt", None, MAX_MANIFEST_BYTES // 2)]
    evidence = case.link.frame_evidence()
    contract = PilotResultContract(case.ack, fixture_output_prefix("clip", "take"))
    assert validate_frame_receipt(contract, receipt, evidence).paths == tuple(case.forward.names)
    evidence["sha256"]["../escape.png"] = sha256(PNG)
    for bad in ("../escape.png", "C:/escape.png", "stablenew/other.png", "file://x"):
        with pytest.raises(MacLinkHold):
            case.link.read_frame(case.ack, bad, max_bytes=1000)
    assert len(case.forward.calls) == 1
    for name in case.forward.names:
        assert case.link.read_frame(case.ack, name, max_bytes=MAX_FRAME_BYTES + 1) == PNG
        assert case.forward.calls[-1] == ("channel", "prompt", name, MAX_FRAME_BYTES)
    assert case.service.recovery("clip").attempt.receipt is None


def test_unknown_dispatch_cannot_guess_prompt(case):
    unknown = case.service.record_dispatch_intent(case.service.begin(case.ack.identity))
    with pytest.raises(MacLinkHold):
        case.link.read_receipt(case.ack)
    assert case.service.recovery("clip").attempt == unknown
    assert not case.forward.calls


@pytest.mark.parametrize("fault", ["observe", "open", "partial", "close", "stalled"])
def test_disconnect_or_timeout_retains_exact_attempt_without_retry(case, fault):
    current = case.acknowledge()
    case.forward.fault = fault
    with pytest.raises(MacLinkHold):
        case.link.read_receipt(case.ack)
    assert case.service.recovery("clip").attempt == current
    assert len(case.forward.calls) == int(fault != "observe")
    assert case.forward.closed == int(fault not in ("observe", "open"))


@pytest.mark.parametrize(
    "change",
    [
        {"channel_id": "rebound"},
        {"peer_sha256": "e" * 64},
        {"sampler_sha256": "a" * 63 + "0"},
        {"node_schema_sha256": "d" * 64},
        {"runtime_sha256": "f" * 64},
    ],
)
def test_drift_during_exchange_discards_receipt(wire, change):
    wire.forward.drift = change
    with pytest.raises(MacLinkHold):
        wire.link.read_receipt(wire.ack)
    with pytest.raises(MacLinkHold):
        wire.link.frame_evidence()


@pytest.mark.parametrize(
    "change",
    [
        {"prompt_id": "different"},
        {"request_sha256": "c" * 64},
        {"prepared_input_sha256": "b" * 64},
        {"status": "unknown"},
        {"status": "failed"},
        {"extra": True},
    ],
)
def test_wrong_or_ambiguous_receipt_holds(wire, change):
    wire.forward.data.update(change)
    with pytest.raises(MacLinkHold):
        wire.link.read_receipt(wire.ack)


@pytest.mark.parametrize(
    "change",
    [
        {"filename": "../escape.png"},
        {"subfolder": "../stablenew"},
        {"filename": "C:\\bad.png"},
        {"type": "input"},
        {"subfolder": "other"},
        {"filename": "other_00001_.png"},
        {"url": "other"},
    ],
)
def test_untrusted_descriptor_never_becomes_a_read(wire, change):
    wire.forward.data["frames"]["node"]["images"][0].update(change)
    with pytest.raises(MacLinkHold):
        wire.link.read_receipt(wire.ack)
    assert len(wire.forward.calls) == 1


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"\xff",
        b'{"status":1,"status":2}',
        b"[" * 2000,
        b"x" * MAX_MANIFEST_BYTES,
    ],
    ids=["empty", "invalid-utf8", "duplicate", "deep", "oversized"],
)
def test_bounded_malformed_metadata(wire, raw):
    wire.forward.raw = raw
    with pytest.raises(MacLinkHold):
        wire.link.read_receipt(wire.ack)
    assert wire.forward.offset <= MAX_MANIFEST_BYTES // 2 + 1
    assert wire.forward.closed == 1


def test_pending_then_explicit_failure(case):
    case.acknowledge()
    case.forward.data.update(status="pending", frames=None)
    assert case.link.read_receipt(case.ack) is None
    case.forward.data.update(status="failed")
    assert case.link.read_receipt(case.ack).outcome is ReceiptOutcome.FAILED
    with pytest.raises(MacLinkHold):
        case.link.frame_evidence()


def test_reopen_requires_same_receipt(case):
    current = case.acknowledge()
    receipt = case.link.read_receipt(case.ack)
    ready = advance_attempt(case.repo, current, receipt)
    assert case.new().read_receipt(case.ack) == receipt
    case.forward.data.update(status="failed", frames=None)
    with pytest.raises(MacLinkHold):
        case.new().read_receipt(case.ack)
    assert case.service.recovery("clip").attempt == ready


def test_frame_bounds_digest_and_recheck(case):
    case.acknowledge()
    case.link.read_receipt(case.ack)
    name = case.forward.names[0]
    with pytest.raises(MacLinkHold):
        case.link.read_frame(case.ack, name, max_bytes=8)
    assert case.forward.offset == 9
    case.forward.frame = b"changed"
    with pytest.raises(MacLinkHold, match="digest"):
        case.link.read_frame(case.ack, name, max_bytes=100)
    case.forward.proof = replace(PROOF, sampler_sha256="a" * 63 + "0")
    with pytest.raises(MacLinkHold, match="sampler"):
        case.link.read_frame(case.ack, name, max_bytes=100)
    assert len(case.forward.calls) == 3


@pytest.mark.parametrize(
    "busy",
    [
        {"pressure": "critical"},
        {"available_bytes": 0},
        {"available_bytes": None},
        {"render_idle": False},
        {"inference_idle": False},
    ],
)
def test_busy_mac_blocks_dispatch_but_not_reads(wire, busy):
    """150I: a finished clip is collected while the model stays loaded or the Mac is in use."""
    wire.forward.proof = replace(PROOF, **busy)
    assert wire.link.read_receipt(wire.ack) is not None
    with pytest.raises(MacLinkHold, match="busy"):
        wire.link.preflight()


def test_frame_transfer_budget_and_exact_boundary(acknowledged, monkeypatch):
    service, ack = acknowledged
    forward = FakeForward(ack.identity)
    monkeypatch.setattr("src.video.serial_mac_link.MAX_TOTAL_FRAME_BYTES", len(PNG) * 2)
    link = SerialMacLink(service, ack.identity, APPROVAL, forward, enabled=True, clock=lambda: 10.0)
    link.read_receipt(ack)
    first, second, third = forward.names[:3]
    assert link.read_frame(ack, first, max_bytes=MAX_FRAME_BYTES) == PNG
    assert link.read_frame(ack, second, max_bytes=MAX_FRAME_BYTES) == PNG
    with pytest.raises(MacLinkHold):
        link.read_frame(ack, third, max_bytes=MAX_FRAME_BYTES)
    assert [call[-1] for call in forward.calls[1:]] == [len(PNG) * 2, len(PNG)]


def test_old_observation_cannot_authorize_next_exchange(wire):
    wire.link.read_receipt(wire.ack)
    wire.forward.now += 0.01
    with pytest.raises(MacLinkHold, match="stale"):
        wire.link.read_frame(wire.ack, wire.forward.names[0], max_bytes=MAX_FRAME_BYTES)
    assert len(wire.forward.calls) == 1


def test_disconnect_during_frame_cannot_return_partial_bytes(wire):
    wire.link.read_receipt(wire.ack)
    wire.forward.fault = "partial"
    with pytest.raises(MacLinkHold):
        wire.link.read_frame(wire.ack, wire.forward.names[0], max_bytes=MAX_FRAME_BYTES)
    assert len(wire.forward.calls) == wire.forward.closed == 2


def test_a_one_byte_reply_is_read_as_an_answer_not_as_a_missing_one(pilot, tmp_path):
    repo, queue, service = pilot
    queue.submit(pilot_job(tmp_path, "clip"))
    queue.claim_next_job()
    identity, graph = fixture_payload(
        read_binding_snapshot(repo, "clip"), "clip", "take", "mac_pilot"
    )
    service.begin(identity)
    forward = FakeForward(identity)
    forward.submit = lambda *_args, **_kwargs: b"1"
    link = SerialMacLink(
        service, identity, APPROVAL, forward, enabled=True, clock=lambda: forward.now
    )

    with pytest.raises(MacLinkHold, match="Unexpected Mac acknowledgement"):
        link.dispatch(forward, graph, PNG, stopping=lambda: False)
