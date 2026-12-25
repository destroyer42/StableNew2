"""Durable pilot invariants on real temporary SQLite; all external evidence is fake."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import cache
from threading import Barrier
from unittest.mock import Mock

import pytest

from src.pipeline.cli_njr_builder import build_cli_njr
from src.queue.job_model import Job, JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import (
    AttemptAcknowledgement,
    AttemptConflict,
    AttemptReceipt,
    AttemptState,
    ReceiptOutcome,
    SerialAttempt,
)
from src.queue.serial_attempt_repository import (
    advance_attempt,
    begin_attempt,
    finish_attempt,
    read_attempt,
)
from src.services.serial_attempt_service import RecoveryAction, SerialAttemptService
from src.utils.njr_identity import snapshot_fingerprint
from src.video import video_graph_compatibility
from tests.helpers.serial_pilot import pilot_job


def job(name):
    record = build_cli_njr(
        prompt="Synthetic paper boat",
        batch_size=1,
        run_name=name,
        config={"txt2img": {"width": 64, "height": 64, "steps": 1}},
    )
    return Job(
        job_id=record.job_id,
        snapshot={"normalized_job": record.to_dict()},
        _normalized_record=record,
    )


@pytest.fixture(scope="module")
def built_in_workflows():
    """The built-in registry, built once: every graph check reads it, and building it takes 0.2 seconds."""
    return cache(video_graph_compatibility.build_default_workflow_registry)


@pytest.fixture(autouse=True)
def _registry_built_once(monkeypatch, built_in_workflows):
    monkeypatch.setattr(
        video_graph_compatibility, "build_default_workflow_registry", built_in_workflows
    )


@pytest.fixture
def setup(tmp_path):
    repo = JobRepository(tmp_path / "jobs.sqlite3")
    queue = JobQueue(repository=repo)
    queue.submit(pilot_job(tmp_path, "first"))
    queue.submit(job("second"))
    claimed = queue.claim_next_job()
    service = SerialAttemptService(repo, authorized_target_id="mac_pilot", enabled=True)
    identity = service.bind(claimed.job_id, "attempt_1")
    yield repo, queue, service, identity
    # Some restart tests close the initial handle deliberately. close is idempotent.
    repo.close()


def acknowledged(service, identity):
    attempt = service.record_dispatch_intent(service.begin(identity))
    return service.acknowledge(attempt, AttemptAcknowledgement(identity, "prompt_1"))


def receipt(attempt, outcome=ReceiptOutcome.SUCCEEDED):
    return AttemptReceipt(attempt.acknowledgement, outcome, "c" * 64)


def publication(evidence):
    # Trusted collector contract fixture; does NOT qualify media validation.
    return {
        "success": True,
        "run_id": evidence.acknowledgement.identity.job_id,
        "serial_attempt": evidence.to_dict(),
        "output_paths": ["synthetic/clip.mp4"],
    }


def test_disabled_and_claimed_job_required(setup):
    repo, queue, _, identity = setup
    with pytest.raises(AttemptConflict, match="disabled"):
        SerialAttemptService(repo, authorized_target_id="mac_pilot")
    queued = repo.get_job_model("second")
    with pytest.raises(AttemptConflict, match="claimed"):
        begin_attempt(
            repo,
            replace(
                identity, job_id="second", njr_fingerprint=snapshot_fingerprint(queued.snapshot)
            ),
        )
    assert repo.get_job_model(identity.job_id).execution_metadata.serial_attempt is None
    assert (
        queue.claim_next_job() is None
    )  # until its attempt begins, the offline fixture counts as this PC's
    with repo.transaction() as connection:
        connection.execute(
            "UPDATE jobs SET status = 'running', njr_snapshot = '{}' WHERE job_id = 'second'"
        )
    with pytest.raises(AttemptConflict, match="Another job"):
        begin_attempt(repo, identity)  # a running row whose worker cannot be read counts for both


def test_dispatch_acknowledgement_and_stale_revision_fences(setup):
    repo, _, service, identity = setup
    prepared = service.begin(identity)
    unknown = service.record_dispatch_intent(prepared)
    assert read_attempt(repo, identity.job_id) == unknown
    for stale in (prepared, unknown):
        with pytest.raises(AttemptConflict):
            service.record_dispatch_intent(stale)
    with pytest.raises(AttemptConflict):
        service.begin(identity)
    ack = AttemptAcknowledgement(identity, "prompt_1")
    with pytest.raises(AttemptConflict, match="Stale"):
        service.acknowledge(prepared, ack)
    current = service.acknowledge(unknown, ack)
    assert service.acknowledge(current, ack) == current
    with pytest.raises(AttemptConflict):
        service.acknowledge(current, replace(ack, prompt_id="other"))
    assert current.revision == 2
    assert not repo.get_job_model(identity.job_id).execution_metadata.stage_checkpoints


@pytest.mark.parametrize(
    "changed",
    [
        "target_id",
        "attempt_id",
        "request_sha256",
        "prepared_input_sha256",
        "njr_fingerprint",
        "job_id",
    ],
)
def test_ack_and_receipt_bind_all_identity_fields(setup, changed):
    repo, _, service, identity = setup
    unknown = service.record_dispatch_intent(service.begin(identity))
    value = "d" * 64 if changed.endswith("sha256") or changed == "njr_fingerprint" else "other"
    wrong = replace(identity, **{changed: value})
    with pytest.raises(AttemptConflict):
        service.acknowledge(unknown, AttemptAcknowledgement(wrong, "prompt_1"))
    current = service.acknowledge(unknown, AttemptAcknowledgement(identity, "prompt_1"))
    wrong_receipt = AttemptReceipt(
        AttemptAcknowledgement(wrong, "prompt_1"), ReceiptOutcome.SUCCEEDED, "c" * 64
    )
    with pytest.raises(AttemptConflict):
        advance_attempt(repo, current, wrong_receipt)
    assert read_attempt(repo, identity.job_id) == current


@pytest.mark.parametrize("state", ["prepared", "dispatch_unknown", "acknowledged", "receipt_ready"])
def test_close_restart_preserves_attempt_and_blocks_next_claim(setup, tmp_path, state):
    repo, queue, service, identity = setup
    current = service.begin(identity)
    if state != "prepared":
        current = service.record_dispatch_intent(current)
    if state in {"acknowledged", "receipt_ready"}:
        current = service.acknowledge(current, AttemptAcknowledgement(identity, "prompt_1"))
    if state == "receipt_ready":
        current = advance_attempt(repo, current, receipt(current))
    before = repo.get_job_model(identity.job_id)
    # Normal close detaches without changing the authoritative attempt.
    assert service.recovery(identity.job_id).attempt == current
    assert queue.requeue_for_app_close(identity.job_id) is None
    assert repo.get_job_model(identity.job_id).execution_metadata.return_to_queue_count == 0
    repo.close()
    with JobRepository(tmp_path / "jobs.sqlite3") as reopened:
        assert reopened.recover_interrupted_jobs() == 0
        restored = JobQueue(repository=reopened)
        recovered = SerialAttemptService(reopened, authorized_target_id="mac_pilot", enabled=True)
        projection = recovered.recovery(identity.job_id)
        assert projection.attempt == current
        assert projection.automatic_resubmit is False
        row = reopened.get_job_model(identity.job_id)
        assert row.status == JobStatus.RUNNING
        assert row.snapshot == before.snapshot and row.started_at == before.started_at
        assert restored.claim_next_job() is None
        assert reopened.get_job_model("second").status == JobStatus.QUEUED
        assert [item.job_id for item in restored.list_active_jobs_ordered()] == [
            identity.job_id,
            "second",
        ]


@pytest.mark.parametrize("status", list(JobStatus))
def test_stale_generic_writers_cannot_drop_or_replace_attempt(setup, status):
    repo, _, service, identity = setup
    stale = repo.get_job_model(identity.job_id)
    current = acknowledged(service, identity)
    with pytest.raises(AttemptConflict):
        repo.transition_job(stale, status, result={"success": True})
    with pytest.raises(AttemptConflict):
        repo.persist_runtime_state(stale)
    assert read_attempt(repo, identity.job_id) == current
    assert repo.get_job_model(identity.job_id).status == JobStatus.RUNNING


def test_ordinary_submission_cannot_inject_attempt(setup):
    repo, _, _, identity = setup
    other = job("injected")
    other.execution_metadata.serial_attempt = SerialAttempt(identity)
    with pytest.raises(AttemptConflict):
        repo.record_job_submission(other)
    assert repo.get_job_model("injected") is None


@pytest.mark.parametrize("payload", [None, {"version": 2}, "broken"])
def test_unknown_or_malformed_attempt_never_becomes_ordinary_recovery(setup, payload):
    repo, queue, service, identity = setup
    with repo.transaction() as connection:
        connection.execute(
            "UPDATE jobs SET execution_metadata = ? WHERE job_id = ?",
            (json.dumps({"serial_attempt": payload}), identity.job_id),
        )
    assert repo.recover_interrupted_jobs() == 0
    with pytest.raises(AttemptConflict):
        service.recovery(identity.job_id)
    assert queue.claim_next_job() is None


def test_target_authorization_and_unknown_outcome_perform_no_reads(setup):
    repo, _, service, identity = setup
    unknown = service.record_dispatch_intent(service.begin(identity))
    reads, publications = Mock(), Mock()
    assert service.reconcile(identity.job_id, reads, publications).attempt == unknown
    reads.read_receipt.assert_not_called()
    publications.read_validated_publication.assert_not_called()
    other = SerialAttemptService(repo, authorized_target_id="windows_pilot", enabled=True)
    with pytest.raises(AttemptConflict, match="originally authorized"):
        other.reconcile(identity.job_id, reads, publications)
    assert read_attempt(repo, identity.job_id) == unknown


@pytest.mark.parametrize("fault", ["missing", "timeout", "wrong_prompt", "wrong_outcome"])
def test_receipt_read_failures_preserve_slot_without_resubmission(setup, fault):
    repo, _, service, identity = setup
    current = acknowledged(service, identity)
    reads, publications = Mock(), Mock()
    if fault == "missing":
        reads.read_receipt.return_value = None
        assert service.reconcile(identity.job_id, reads, publications).attempt == current
    elif fault == "timeout":
        reads.read_receipt.side_effect = TimeoutError("synthetic transport unavailable")
        with pytest.raises(TimeoutError):
            service.reconcile(identity.job_id, reads, publications)
    else:
        evidence = receipt(current)
        if fault == "wrong_prompt":
            evidence = replace(
                evidence, acknowledgement=replace(current.acknowledgement, prompt_id="stale")
            )
        else:
            evidence = {"status": "success"}  # no typed terminal evidence
        reads.read_receipt.return_value = evidence
        with pytest.raises(AttemptConflict):
            service.reconcile(identity.job_id, reads, publications)
    assert read_attempt(repo, identity.job_id) == current
    publications.read_validated_publication.assert_not_called()


def test_receipt_ready_restart_and_idempotent_history_commit(setup, tmp_path):
    repo, _, service, identity = setup
    current = acknowledged(service, identity)
    evidence = receipt(current)
    reads, publications = Mock(), Mock()
    reads.read_receipt.return_value = evidence
    publications.read_validated_publication.return_value = None
    projection = service.reconcile(identity.job_id, reads, publications)
    assert projection.action == RecoveryAction.VALIDATE_PUBLICATION
    assert repo.get_job_model(identity.job_id).result is None
    repo.close()
    with JobRepository(tmp_path / "jobs.sqlite3") as reopened:
        reopened.load_runnable_jobs()  # ordinary recovery must not consume the attempt
        service = SerialAttemptService(reopened, authorized_target_id="mac_pilot", enabled=True)
        publications.read_validated_publication.return_value = publication(evidence)
        reads.reset_mock()
        observed = []
        reopened.register_callback(observed.append)
        completed = service.reconcile(identity.job_id, reads, publications)
        assert completed.action == RecoveryAction.TERMINAL
        assert completed.attempt.state == AttemptState.COMPLETED
        first = reopened.get_job(identity.job_id)
        assert first.status == JobStatus.COMPLETED
        assert first.result == publication(evidence)
        assert len(observed) == 1
        assert service.reconcile(identity.job_id, reads, publications) == completed
        finish_attempt(reopened, completed.attempt, publication(evidence))
        assert reopened.get_job(identity.job_id).completed_at == first.completed_at
        assert len(observed) == 1
        reads.read_receipt.assert_not_called()
        with pytest.raises(AttemptConflict):
            finish_attempt(reopened, completed.attempt, {**publication(evidence), "success": False})
        assert JobQueue(repository=reopened).claim_next_job().job_id == "second"


def test_failed_receipt_finishes_without_publication_or_process_actions(setup):
    repo, queue, service, identity = setup
    current = acknowledged(service, identity)
    reads, publications = Mock(), Mock()
    reads.read_receipt.return_value = receipt(current, ReceiptOutcome.FAILED)
    projection = service.reconcile(identity.job_id, reads, publications)
    assert projection.attempt.state == AttemptState.FAILED
    publications.read_validated_publication.assert_not_called()
    assert repo.get_job(identity.job_id).status == JobStatus.FAILED
    assert queue.claim_next_job().job_id == "second"


def test_invalid_publication_and_interrupted_commit_keep_receipt_ready(setup, monkeypatch):
    repo, _, service, identity = setup
    current = acknowledged(service, identity)
    evidence = receipt(current)
    ready = advance_attempt(repo, current, evidence)
    with pytest.raises(AttemptConflict):
        finish_attempt(repo, ready, {**publication(evidence), "run_id": "wrong"})
    apply = repo._apply_transition

    def fail_after_update(*args, **kwargs):
        apply(*args, **kwargs)
        raise OSError("synthetic failure before commit")

    monkeypatch.setattr(repo, "_apply_transition", fail_after_update)
    with pytest.raises(OSError):
        finish_attempt(repo, ready, publication(evidence))
    assert read_attempt(repo, identity.job_id) == ready
    assert repo.get_job(identity.job_id).status == JobStatus.RUNNING
    assert repo.get_job(identity.job_id).result is None
    monkeypatch.setattr(repo, "_apply_transition", apply)
    finish_attempt(repo, ready, publication(evidence))
    assert repo.get_job(identity.job_id).status == JobStatus.COMPLETED


def test_dispatch_record_rollback_and_two_connection_fence(setup, tmp_path, monkeypatch):
    import src.queue.serial_attempt_repository as operations

    repo, _, service, identity = setup
    prepared = service.begin(identity)
    write = operations._write

    def fail_after_write(*args):
        write(*args)
        raise OSError("synthetic disk failure")

    monkeypatch.setattr(operations, "_write", fail_after_write)
    with pytest.raises(OSError):
        service.record_dispatch_intent(prepared)
    assert read_attempt(repo, identity.job_id) == prepared
    monkeypatch.setattr(operations, "_write", write)
    barrier = Barrier(2)

    def dispatch(repository):
        barrier.wait(timeout=5)
        try:
            return advance_attempt(repository, prepared)
        except AttemptConflict:
            return None

    with JobRepository(tmp_path / "jobs.sqlite3") as second, ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(dispatch, item) for item in (repo, second)]
        outcomes = [future.result(timeout=10) for future in futures]
    assert sum(item is not None for item in outcomes) == 1
    assert read_attempt(repo, identity.job_id).state == AttemptState.DISPATCH_UNKNOWN


def test_attempt_reservation_races_local_claim_in_same_transaction_boundary(setup, tmp_path):
    repo, _, _, identity = setup
    barrier = Barrier(2)

    def reserve():
        barrier.wait(timeout=5)
        try:
            return begin_attempt(repo, identity)
        except AttemptConflict:
            return None

    with JobRepository(tmp_path / "jobs.sqlite3") as second, ThreadPoolExecutor(2) as pool:
        queued = second.get_job_model("second")

        def claim():
            barrier.wait(timeout=5)
            try:
                return second.transition_job(
                    queued, JobStatus.RUNNING, expected_status=JobStatus.QUEUED
                )
            except AttemptConflict:
                return None

        futures = [pool.submit(reserve), pool.submit(claim)]
        outcomes = [future.result(timeout=10) for future in futures]
        # This PC's claim gets in only once the first job is the Mac's, and never costs it the reservation.
        assert outcomes[0] is not None and read_attempt(second, identity.job_id) == outcomes[0]
        claimed = second.get_job_model("second").status == JobStatus.RUNNING
        assert claimed is (outcomes[1] is not None)


def test_reconnect_projection_works_with_read_only_repository(setup, tmp_path):
    _, _, service, identity = setup
    current = acknowledged(service, identity)
    with JobRepository.open_read_only(tmp_path / "jobs.sqlite3") as reader:
        restored = SerialAttemptService(reader, authorized_target_id="mac_pilot", enabled=True)
        assert restored.recovery(identity.job_id).attempt == current
        assert reader._connection.total_changes == 0


@pytest.mark.parametrize(
    "value", ["https://host", "user@host", "127.0.0.1", "../file", "bad\\path", "", "x" * 129]
)
def test_attempt_identifiers_reject_addresses_and_paths(setup, value):
    _, _, _, identity = setup
    with pytest.raises(AttemptConflict):
        replace(identity, target_id=value)


def test_registered_synthetic_windows_then_mac_pair_uses_one_existing_queue(tmp_path):
    with JobRepository(tmp_path / "pair.sqlite3") as repo:
        queue = JobQueue(repository=repo)
        targets = ("windows_pilot", "mac_pilot")
        for target in targets:
            queue.submit(pilot_job(tmp_path, target, target))
        for target in targets:
            claimed = queue.claim_next_job()
            assert claimed.job_id == target
            stored = repo.get_job_model(claimed.job_id)
            lifecycle = SerialAttemptService(repo, authorized_target_id=target, enabled=True)
            identity = lifecycle.bind(claimed.job_id, "attempt_1")
            current = acknowledged(lifecycle, identity)
            if target == "windows_pilot":
                assert queue.claim_next_job() is None
            reads, publications = Mock(), Mock()
            evidence = receipt(current)
            reads.read_receipt.return_value = evidence
            publications.read_validated_publication.return_value = publication(evidence)
            assert (
                lifecycle.reconcile(claimed.job_id, reads, publications).action
                == RecoveryAction.TERMINAL
            )
            reads.read_receipt.assert_called_once_with(current.acknowledgement)
            assert repo.get_job_model(claimed.job_id).snapshot == stored.snapshot
        assert repo.count([JobStatus.COMPLETED]) == 2
        assert queue.claim_next_job() is None


def test_two_collectors_commit_history_once(setup, tmp_path):
    repo, _, service, identity = setup
    current = acknowledged(service, identity)
    evidence = receipt(current)
    ready = advance_attempt(repo, current, evidence)
    barrier = Barrier(2)
    observed = []
    repo.register_callback(observed.append)

    def finish(repository):
        barrier.wait(timeout=5)
        try:
            return finish_attempt(repository, ready, publication(evidence))
        except AttemptConflict:
            return None

    with JobRepository(tmp_path / "jobs.sqlite3") as second, ThreadPoolExecutor(2) as pool:
        second.register_callback(observed.append)
        futures = [pool.submit(finish, item) for item in (repo, second)]
        outcomes = [future.result(timeout=10) for future in futures]
    assert sum(item is not None for item in outcomes) == 1
    assert len(observed) == 1
    assert repo.get_job(identity.job_id).result == publication(evidence)


def test_committed_history_survives_lost_notification_without_repeat(setup, monkeypatch):
    repo, _, service, identity = setup
    current = acknowledged(service, identity)
    evidence = receipt(current)
    reads, publications = Mock(), Mock()
    reads.read_receipt.return_value = evidence
    publications.read_validated_publication.return_value = publication(evidence)

    def lost_notification(_entry):
        raise OSError("synthetic interruption after durable commit")

    monkeypatch.setattr(repo, "_emit", lost_notification)
    with pytest.raises(OSError):
        service.reconcile(identity.job_id, reads, publications)
    committed = repo.get_job(identity.job_id)
    assert committed.status == JobStatus.COMPLETED
    reads.reset_mock()
    publications.reset_mock()
    assert service.reconcile(identity.job_id, reads, publications).action == RecoveryAction.TERMINAL
    assert repo.get_job(identity.job_id).completed_at == committed.completed_at
    reads.read_receipt.assert_not_called()
    publications.read_validated_publication.assert_not_called()


def test_old_metadata_round_trip_and_malformed_marked_json_fail_closed(setup):
    from src.queue.execution_metadata import (
        execution_metadata_from_dict,
        execution_metadata_to_dict,
    )

    repo, queue, service, identity = setup
    legacy = {
        "external_pids": [],
        "retry_attempts": [],
        "stage_checkpoints": [],
        "last_control_action": None,
        "return_to_queue_count": 0,
    }
    assert execution_metadata_to_dict(execution_metadata_from_dict(legacy)) == legacy
    with repo.transaction() as connection:
        connection.execute(
            "UPDATE jobs SET execution_metadata = ? WHERE job_id = ?",
            ('{"serial_attempt":', identity.job_id),
        )
    assert repo.recover_interrupted_jobs() == 0
    with pytest.raises(AttemptConflict):
        service.recovery(identity.job_id)
    assert queue.claim_next_job() is None
