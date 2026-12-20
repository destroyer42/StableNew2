"""Temporary synthetic media and fake read/probe adapters; no service or hardware."""

from __future__ import annotations

import io
import json
import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from src.queue.job_model import JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import (
    AttemptAcknowledgement,
    AttemptIdentity,
    AttemptReceipt,
    ReceiptOutcome,
    SerialAttempt,
)
from src.services.serial_attempt_service import RecoveryAction, SerialAttemptService
from src.utils.atomic_io import atomic_write_bytes, atomic_write_json
from src.utils.managed_process import ProcessOutcome
from src.utils.njr_identity import snapshot_fingerprint
from src.video import serial_result_collector as module
from src.video.serial_result_collector import SerialResultCollector, verify_encoded_video
from src.video.serial_result_contract import (
    MAX_FRAME_BYTES,
    MAX_MANIFEST_BYTES,
    PilotResultContract,
    frame_receipt_digest,
    sha256,
)
from src.video.video_artifact_helpers import extract_primary_video_path, video_bundle_from_result
from tests.queue.test_serial_attempt_lifecycle import job


def png(index=0, size=(480, 832), *, format="PNG"):
    buffer = io.BytesIO()
    Image.new("RGB", size, (index * 10, 0, 0)).save(buffer, format=format)
    return buffer.getvalue()


class Source:
    def __init__(self, acknowledgement):
        self.acknowledgement = acknowledgement
        self.frames = {f"stablenew/pilot_{i:05d}_.png": png(i) for i in range(1, 18)}
        self.reads = []

    def evidence(self):
        return {
            "node_id": "11",
            "node": {
                "images": [
                    {"filename": Path(name).name, "subfolder": "stablenew", "type": "output"}
                    for name in reversed(self.frames)
                ]
            },
            "sha256": {name: sha256(body) for name, body in self.frames.items()},
        }

    def read_frame(self, acknowledgement, name, *, max_bytes):
        assert acknowledgement == self.acknowledgement
        self.reads.append((name, max_bytes))
        return self.frames[name]


def receipt(acknowledgement, evidence):
    return AttemptReceipt(
        acknowledgement, ReceiptOutcome.SUCCEEDED, frame_receipt_digest(acknowledgement, evidence)
    )


@pytest.fixture
def case(tmp_path, monkeypatch):
    ack = AttemptAcknowledgement(
        AttemptIdentity("pilot_job", "attempt_1", "mac_pilot", "a" * 64, "b" * 64, "c" * 64),
        "prompt_1",
    )
    contract = PilotResultContract(ack, "stablenew/pilot")
    collector = SerialResultCollector(
        contract, staging_root=tmp_path / "private", output_root=tmp_path / "output"
    )
    source = Source(ack)
    attempt = SerialAttempt(ack.identity).dispatch_intent().acknowledge(ack)
    calls = []

    def fake_export(**kwargs):
        # Real frames_out hashing, reconciliation and Pillow decode surround this fake encode.
        assert kwargs["require_all_frames"] is True
        assert kwargs["fps"] == 24
        assert [path.name for path in kwargs["image_paths"]] == [
            f"frame_{i:05d}.png" for i in range(1, 18)
        ]
        assert kwargs["settings"].crf == 16
        calls.append(kwargs)
        return atomic_write_bytes(kwargs["output_path"], b"synthetic encoder evidence")

    monkeypatch.setattr("src.video.frames_out.export_image_sequence_video", fake_export)
    monkeypatch.setattr(module, "verify_encoded_video", lambda *_: None)
    return collector, source, attempt, calls


def collect(case):
    collector, source, attempt, _ = case
    evidence = source.evidence()
    terminal = receipt(attempt.acknowledgement, evidence)
    return collector.collect(attempt, terminal, evidence, source), terminal


def test_atomic_publication_and_read_only_reopen(case, tmp_path):
    collector, source, attempt, calls = case
    assert (
        collector.read_validated_publication(receipt(attempt.acknowledgement, source.evidence()))
        is None
    )
    assert not (tmp_path / "output").exists()
    result, terminal = collect(case)
    assert len(source.reads) == 17 and len(calls) == 1
    assert [name for name, _ in source.reads] == sorted(source.frames)
    assert all(limit == MAX_FRAME_BYTES for _, limit in source.reads)
    assert result["serial_attempt"] == terminal.to_dict()
    assert result["artifact"]["primary_path"] == str(collector.publication_path / "clip.mp4")
    assert result["artifact"]["manifest_path"] == result["manifest_path"]
    bundle = video_bundle_from_result(result)
    assert extract_primary_video_path(bundle) == result["video_path"]
    assert bundle["frame_paths"] == result["frame_paths"]
    assert json.loads(Path(result["manifest_path"]).read_bytes())["artifact"] == result["artifact"]
    assert result["frames_out"]["reconciliation"]["status"] == "match"
    assert not list((tmp_path / "private").iterdir())
    before = {p: p.read_bytes() for p in collector.publication_path.rglob("*") if p.is_file()}
    reopened = SerialResultCollector(
        collector.contract, staging_root=tmp_path / "private", output_root=tmp_path / "output"
    )
    assert reopened.read_validated_publication(terminal) == result
    assert collector.collect(attempt, terminal, source.evidence(), source) == result
    assert len(source.reads) == 17 and len(calls) == 1
    assert before == {p: p.read_bytes() for p in before}
    serialized = Path(result["manifest_path"]).read_text()
    assert str(tmp_path / "private").replace("\\", "\\\\") not in serialized


@pytest.mark.parametrize(
    "mutation", ["target", "prompt", "receipt", "node", "prefix", "extra", "gap", "repeat"]
)
def test_evidence_mismatches_refuse_before_reads(case, mutation):
    collector, source, attempt, calls = case
    evidence = source.evidence()
    ack = attempt.acknowledgement
    if mutation == "target":
        ack = replace(ack, identity=replace(ack.identity, target_id="different"))
    if mutation == "prompt":
        ack = replace(ack, prompt_id="different")
    if mutation == "node":
        evidence["node_id"] = "58"
    if mutation == "prefix":
        evidence["node"]["images"][0]["subfolder"] = "other"
    if mutation == "extra":
        evidence["node"]["images"].append(dict(evidence["node"]["images"][0]))
    if mutation == "gap":
        evidence["node"]["images"][0]["filename"] = "pilot_00018_.png"
    if mutation == "repeat":
        evidence["node"]["images"][0] = dict(evidence["node"]["images"][1])
    terminal = receipt(ack, evidence)
    if mutation == "receipt":
        terminal = replace(terminal, receipt_sha256="d" * 64)
    with pytest.raises(ValueError):
        collector.collect(attempt, terminal, evidence, source)
    assert source.reads == [] and calls == [] and not collector.publication_path.exists()


@pytest.mark.parametrize("kind", ["hash", "geometry", "format", "truncated", "empty", "oversize"])
def test_bad_frame_never_reaches_public_output(case, kind):
    collector, source, attempt, calls = case
    evidence = source.evidence()
    name = sorted(source.frames)[0]
    source.frames[name] = {
        "hash": png(2),
        "geometry": png(size=(480, 480)),
        "format": png(format="JPEG"),
        "truncated": png()[:100],
        "empty": b"",
        "oversize": b"x" * (MAX_FRAME_BYTES + 1),
    }[kind]
    if kind != "hash":
        evidence["sha256"][name] = sha256(source.frames[name])
    with pytest.raises((ValueError, OSError)):
        collector.collect(attempt, receipt(attempt.acknowledgement, evidence), evidence, source)
    assert not collector.publication_path.exists() and not calls


def test_cumulative_read_budget_is_enforced(case, monkeypatch):
    collector, source, attempt, _ = case
    first_size = len(source.frames[sorted(source.frames)[0]])
    monkeypatch.setattr(module, "MAX_TOTAL_FRAME_BYTES", first_size + 10)
    with pytest.raises(ValueError, match="bound"):
        collect(case)
    assert source.reads[0][1] == first_size + 10
    assert source.reads[1][1] == 10
    assert not collector.publication_path.exists()


def test_interrupted_reads_leave_only_private_staging(case, monkeypatch, tmp_path):
    collector, source, _, _ = case
    read = source.read_frame

    def interrupted(*args, **kwargs):
        if len(source.reads) == 2:
            raise InterruptedError("synthetic read interruption")
        return read(*args, **kwargs)

    monkeypatch.setattr(source, "read_frame", interrupted)
    with pytest.raises(InterruptedError):
        collect(case)
    assert not list((tmp_path / "output").iterdir())
    assert len(list((tmp_path / "private").rglob("*.png"))) == 2
    monkeypatch.setattr(source, "read_frame", read)
    result, _ = collect(case)
    assert Path(result["video_path"]).exists()
    assert len(list((tmp_path / "private").rglob("*.png"))) == 2


def test_encode_or_validation_failure_cannot_publish(case, monkeypatch):
    collector, _, _, _ = case

    def refuse(*args):
        raise ValueError("synthetic decode failure")

    monkeypatch.setattr(module, "verify_encoded_video", refuse)
    with pytest.raises(ValueError, match="decode failure"):
        collect(case)
    assert not collector.publication_path.exists()


def test_rename_before_history_gap_reopens_without_reads(case, monkeypatch):
    collector, source, attempt, _ = case
    original = module.atomic_replace

    def interrupted(stage, final):
        original(stage, final)
        raise InterruptedError("synthetic crash before History")

    monkeypatch.setattr(module, "atomic_replace", interrupted)
    with pytest.raises(InterruptedError):
        collect(case)
    assert collector.publication_path.is_dir()
    terminal = receipt(attempt.acknowledgement, source.evidence())
    assert collector.read_validated_publication(terminal)["success"] is True
    assert len(source.reads) == 17


def test_150a_finishes_history_only_after_validated_publication_on_reopen(case, tmp_path):
    # Reuse 150A's synthetic NJR fixture; this exercises its seam, not runtime composition.
    initial, _, _, _ = case
    database = tmp_path / "jobs.sqlite3"
    repo = JobRepository(database)
    queue = JobQueue(repository=repo)
    queue.submit(job("collector"))
    claimed = queue.claim_next_job()
    identity = replace(
        initial.contract.acknowledgement.identity,
        job_id=claimed.job_id,
        njr_fingerprint=snapshot_fingerprint(repo.get_job_model(claimed.job_id).snapshot),
    )
    service = SerialAttemptService(repo, authorized_target_id=identity.target_id, enabled=True)
    pending = service.record_dispatch_intent(service.begin(identity))
    ack = AttemptAcknowledgement(identity, "prompt_1")
    attempt = service.acknowledge(pending, ack)
    collector = SerialResultCollector(
        replace(initial.contract, acknowledgement=ack),
        staging_root=tmp_path / "private",
        output_root=tmp_path / "output",
    )
    source = Source(ack)
    evidence = source.evidence()
    terminal = receipt(ack, evidence)
    receipts = SimpleNamespace(read_receipt=lambda _: terminal)
    try:
        assert (
            service.reconcile(identity.job_id, receipts, collector).action
            == RecoveryAction.VALIDATE_PUBLICATION
        )
        assert repo.get_job_model(identity.job_id).status == JobStatus.RUNNING
        assert repo.get_job_model(identity.job_id).result is None
        result = collector.collect(attempt, terminal, evidence, source)
        assert repo.get_job_model(identity.job_id).status == JobStatus.RUNNING
    finally:
        repo.close()
    reopened = JobRepository(database)
    try:
        service = SerialAttemptService(
            reopened, authorized_target_id=identity.target_id, enabled=True
        )
        assert (
            service.reconcile(identity.job_id, receipts, collector).action
            == RecoveryAction.TERMINAL
        )
        assert reopened.get_job_model(identity.job_id).result == result
        assert (
            service.reconcile(identity.job_id, receipts, collector).action
            == RecoveryAction.TERMINAL
        )
        assert len(source.reads) == 17
    finally:
        reopened.close()


@pytest.mark.parametrize(
    "kind", ["frame", "video", "manifest", "record", "artifact", "extra", "oversized_manifest"]
)
def test_reopen_revalidates_content_manifest_and_canonical_paths(case, kind):
    collector, _, _, _ = case
    result, terminal = collect(case)
    if kind == "frame":
        atomic_write_bytes(Path(result["frame_paths"][0]), png(2))
    elif kind == "video":
        atomic_write_bytes(Path(result["video_path"]), b"changed")
    elif kind == "extra":
        atomic_write_bytes(collector.publication_path / "unexpected.mp4", b"extra")
    elif kind == "oversized_manifest":
        atomic_write_bytes(Path(result["manifest_path"]), b"x" * (MAX_MANIFEST_BYTES + 1))
    else:
        manifest = json.loads(Path(result["manifest_path"]).read_bytes())
        if kind == "manifest":
            manifest["contract"]["width"] = 481
        elif kind == "artifact":
            manifest["artifact"]["primary_path"] = "elsewhere/clip.mp4"
        else:
            manifest["frames_out"]["video_path"] = "elsewhere/clip.mp4"
        atomic_write_json(result["manifest_path"], manifest)
    with pytest.raises(ValueError):
        collector.read_validated_publication(terminal)


def test_conflicting_existing_directory_is_preserved(case):
    collector, source, _, calls = case
    collector.publication_path.mkdir(parents=True)
    sentinel = atomic_write_bytes(collector.publication_path / "keep", b"user owned")
    with pytest.raises(ValueError):
        collect(case)
    assert sentinel.read_bytes() == b"user owned" and source.reads == [] and calls == []


@pytest.mark.parametrize("overlap", ["same", "stage_inside", "output_inside"])
def test_owned_roots_must_be_disjoint(case, tmp_path, overlap):
    collector, _, _, _ = case
    stage, output = tmp_path / "owned", tmp_path / "owned"
    if overlap == "stage_inside":
        stage /= "stage"
    elif overlap == "output_inside":
        output /= "output"
    with pytest.raises(ValueError, match="disjoint"):
        SerialResultCollector(collector.contract, staging_root=stage, output_root=output)


def test_linked_root_and_linked_reopen_are_rejected(case, tmp_path):
    collector, _, _, _ = case
    result, terminal = collect(case)
    link = tmp_path / "redirected"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(collector.publication_path), str(link))
    else:
        link.symlink_to(collector.publication_path, target_is_directory=True)
    with pytest.raises(ValueError, match="links or reparse"):
        SerialResultCollector(
            collector.contract, staging_root=tmp_path / "private", output_root=link
        )
    # A junction/symlink substituted after construction is rejected on reopen too.
    collector.publication_path = link
    with pytest.raises(ValueError, match="links or reparse"):
        collector.read_validated_publication(terminal)
    assert Path(result["video_path"]).exists()


@pytest.mark.parametrize(
    "change",
    [
        {"frame_count": 21},
        {"width": 832},
        {"height": 480},
        {"fps": 16},
        {"fps": True},
        {"output_node_id": "58"},
        {"output_prefix": ""},
    ],
)
def test_only_exact_frozen_pilot_is_supported(case, change):
    with pytest.raises(ValueError):
        replace(case[0].contract, **change)


def test_attempt_identity_changes_namespace_and_states_fail_closed(case, tmp_path):
    collector, source, attempt, _ = case
    for field in ("job_id", "attempt_id", "target_id"):
        ack = replace(
            attempt.acknowledgement, identity=replace(attempt.identity, **{field: "other"})
        )
        other = SerialResultCollector(
            replace(collector.contract, acknowledgement=ack),
            staging_root=tmp_path / "private",
            output_root=tmp_path / "output",
        )
        assert other.publication_path != collector.publication_path
    terminal = receipt(attempt.acknowledgement, source.evidence())
    for state in (SerialAttempt(attempt.identity), attempt.observe(terminal).finish()):
        with pytest.raises(ValueError):
            collector.collect(state, terminal, source.evidence(), source)
    assert source.reads == []


def probe_json(**changes):
    stream = {
        "codec_type": "video",
        "codec_name": "h264",
        "width": 480,
        "height": 832,
        "pix_fmt": "yuv420p",
        "avg_frame_rate": "24/1",
        "r_frame_rate": "24/1",
        "nb_read_frames": "17",
        "color_space": "bt709",
        "color_transfer": "bt709",
        "color_primaries": "bt709",
    }
    stream.update(changes)
    return json.dumps({"streams": [stream], "format": {"format_name": "mov,mp4"}}).encode()


def test_media_verifier_uses_contained_bounded_full_frame_count(case, monkeypatch):
    collector, _, _, _ = case
    seen = []
    monkeypatch.setattr(module, "resolve_ffprobe_executable", lambda: Path("ffprobe"))

    def runner(command, **kwargs):
        seen.append((command, kwargs))
        return ProcessOutcome(0, stdout=probe_json())

    monkeypatch.setattr(module, "run_bounded", runner)
    verify_encoded_video(Path("synthetic.mp4"), collector.contract)
    command, bounds = seen[0]
    assert "-count_frames" in command and "file" in command
    assert bounds == {"timeout_seconds": 30, "max_stdout_bytes": 16384, "max_stderr_bytes": 2048}


@pytest.mark.parametrize(
    "outcome",
    [
        ProcessOutcome(0, stdout=probe_json(nb_read_frames="16")),
        ProcessOutcome(0, stdout=probe_json(width=832)),
        ProcessOutcome(0, stdout=probe_json(avg_frame_rate="16/1")),
        ProcessOutcome(0, stdout=probe_json(codec_name="hevc")),
        ProcessOutcome(0, stdout=probe_json(), stderr=b"decode error"),
        ProcessOutcome(0, stdout=probe_json(), timed_out=True),
        ProcessOutcome(0, stdout=probe_json(), output_truncated=True),
        ProcessOutcome(1),
        ProcessOutcome(None, launch_error="containment failed"),
    ],
)
def test_media_verification_fails_closed(case, monkeypatch, outcome):
    monkeypatch.setattr(module, "resolve_ffprobe_executable", lambda: Path("ffprobe"))
    monkeypatch.setattr(module, "run_bounded", lambda *a, **k: outcome)
    with pytest.raises(ValueError):
        verify_encoded_video(Path("synthetic.mp4"), case[0].contract)
