"""150C: real SQLite and application composition, synthetic receipts/media only."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from unittest.mock import Mock

import pytest

from src.app.runtime_stack import RuntimeCompositionError, build_queue_stack
from src.controller.app_controller import AppController
from src.controller.job_service import JobService
from src.queue.job_model import JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import AttemptAcknowledgement, AttemptIdentity, AttemptState
from src.queue.serial_attempt_repository import read_attempt
from src.queue.serial_attempt_runtime import SerialRecoveryAdapters, reconcile_serial_attempts
from src.services.serial_attempt_service import SerialAttemptService
from src.utils.njr_identity import snapshot_fingerprint
from tests.queue.test_serial_attempt_lifecycle import job, publication, receipt


def seed(path, state="acknowledged"):
    with JobRepository(path) as repo:
        queue = JobQueue(repository=repo)
        queue.submit(job("remote"))
        queue.submit(job("waiting"))
        current = queue.claim_next_job()
        identity = AttemptIdentity(
            current.job_id,
            "attempt_1",
            "mac_pilot",
            snapshot_fingerprint(repo.get_job_model(current.job_id).snapshot),
            "a" * 64,
            "b" * 64,
        )
        service = SerialAttemptService(repo, authorized_target_id="mac_pilot", enabled=True)
        attempt = service.begin(identity)
        if state != "prepared":
            attempt = service.record_dispatch_intent(attempt)
        if state == "acknowledged":
            attempt = service.acknowledge(attempt, AttemptAcknowledgement(identity, "prompt_1"))
        return attempt


def compose(repo, adapters=None, **kwargs):
    return build_queue_stack(
        repository=repo,
        serial_recovery=adapters,
        run_callable=lambda _: pytest.fail("unexpected dispatch"),
        on_status_change=lambda *_: None,
        poll_interval=0.01,
        **kwargs,
    )


def readers(attempt, *, enabled=True):
    evidence = receipt(attempt)
    return SerialRecoveryAdapters(
        "mac_pilot",
        Mock(read_receipt=Mock(return_value=evidence)),
        Mock(read_validated_publication=Mock(return_value=publication(evidence))),
        enabled=enabled,
    )


@pytest.mark.parametrize("injected", [False, True])
def test_default_off_preserves_marked_slot_without_reading(tmp_path, injected):
    path = tmp_path / "jobs.sqlite3"
    attempt = seed(path)
    adapters = readers(attempt, enabled=False)
    with JobRepository(path) as repo:
        _, queue, runner = compose(repo, adapters if injected else None)
        assert read_attempt(repo, "remote") == attempt
        assert queue.get_job("remote").status == JobStatus.RUNNING
        assert queue.dispatch_summary()["held_serial"] == 1
        assert queue.peek_next_dispatch_candidate() is None
        assert queue.claim_next_job() is None
        assert runner.run_next_once() is False
        adapters.receipts.read_receipt.assert_not_called()
        adapters.publications.read_validated_publication.assert_not_called()


@pytest.mark.parametrize("state", ["prepared", "dispatch_unknown"])
def test_uncertain_attempt_never_reads_or_retries(tmp_path, state):
    path = tmp_path / "jobs.sqlite3"
    attempt = seed(path, state)
    adapters = SerialRecoveryAdapters("mac_pilot", Mock(), Mock(), enabled=True)
    with JobRepository(path) as repo:
        _, queue, _ = compose(repo, adapters)
        reconcile_serial_attempts(queue, adapters)
        assert read_attempt(repo, "remote") == attempt
        assert queue.claim_next_job() is None
        assert queue.get_job("waiting").status == JobStatus.QUEUED
        assert adapters.receipts.mock_calls == adapters.publications.mock_calls == []


def test_normal_app_close_detaches_then_exact_reopen_completes_once(tmp_path, monkeypatch):
    path = tmp_path / "jobs.sqlite3"
    attempt = seed(path)
    repo = JobRepository(path)
    _, queue, runner = compose(repo)
    service = JobService(queue, runner=runner, require_normalized_records=True)
    app = AppController(None, threaded=False, job_service=service)
    cancel = Mock(wraps=runner.cancel_current)
    monkeypatch.setattr(runner, "cancel_current", cancel)
    cleanup = Mock()
    monkeypatch.setattr(service, "cleanup_external_processes", cleanup)
    app.shutdown_app("serial-detach-test")
    assert app._shutdown_outcome.completed
    assert app._shutdown_outcome.repository == "closed"
    assert queue.is_dispatch_fenced()
    assert queue.requeued_on_close is None
    assert runner.is_quiescent()
    cancel.assert_not_called()
    cleanup.assert_not_called()
    with JobRepository(path) as reopened:
        assert read_attempt(reopened, "remote") == attempt
        adapters = readers(attempt)
        _, queue2, _ = compose(reopened, adapters)
        assert read_attempt(reopened, "remote").state == AttemptState.COMPLETED
        assert queue2.get_job("remote").status == JobStatus.COMPLETED
        assert queue2.dispatch_summary()["held_serial"] == 0
        completed_at = reopened.get_job_model("remote").completed_at
        reconcile_serial_attempts(queue2, adapters)
        assert reopened.get_job_model("remote").completed_at == completed_at
        adapters.receipts.read_receipt.assert_called_once_with(attempt.acknowledgement)
        adapters.publications.read_validated_publication.assert_called_once_with(receipt(attempt))
        assert queue2.claim_next_job().job_id == "waiting"


@pytest.mark.parametrize("problem", ["missing", "exception", "prompt", "target", "publication"])
def test_recovery_failure_retains_global_slot(tmp_path, problem):
    path = tmp_path / "jobs.sqlite3"
    attempt = seed(path)
    adapters = readers(attempt)
    if problem == "missing":
        adapters.receipts.read_receipt.return_value = None
    elif problem == "exception":
        adapters.receipts.read_receipt.side_effect = TimeoutError("bounded read")
    elif problem == "prompt":
        adapters.receipts.read_receipt.return_value = replace(
            receipt(attempt), acknowledgement=replace(attempt.acknowledgement, prompt_id="other")
        )
    elif problem == "target":
        adapters = replace(adapters, authorized_target_id="other")
    else:
        adapters.publications.read_validated_publication.side_effect = ValueError(
            "partial publication"
        )
    with JobRepository(path) as repo:
        _, queue, _ = compose(repo, adapters)
        assert queue.get_job("remote").status == JobStatus.RUNNING
        assert queue.claim_next_job() is None
        assert queue.dispatch_summary()["held_serial"] == 1
        assert read_attempt(repo, "remote").identity == attempt.identity


def test_recovery_precedes_runner_and_competing_claims(tmp_path, monkeypatch):
    from src.app import runtime_stack

    path = tmp_path / "jobs.sqlite3"
    attempt = seed(path)
    entered, release = Event(), Event()
    adapters = readers(attempt)

    def read(ack):
        assert ack == attempt.acknowledgement
        entered.set()
        assert release.wait(5)
        return receipt(attempt)

    adapters.receipts.read_receipt.side_effect = read
    constructor = Mock(wraps=runtime_stack.SingleNodeJobRunner)
    monkeypatch.setattr(runtime_stack, "SingleNodeJobRunner", constructor)
    with JobRepository(path) as owner, JobRepository(path) as competitor:
        other = JobQueue(repository=competitor)
        queue = JobQueue(repository=owner)
        observations = []
        owner.register_callback(
            lambda entry: observations.append((entry.status, queue.get_job(entry.job_id).status))
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(compose, owner, adapters, queue=queue)
            try:
                assert entered.wait(5)
                constructor.assert_not_called()
                assert other.claim_next_job() is None
                assert queue.dispatch_summary()["held_serial"] == 1
            finally:
                release.set()
            future.result(timeout=5)
        assert observations == [(JobStatus.COMPLETED, JobStatus.COMPLETED)]
        assert other.claim_next_job().job_id == "waiting"
        assert other.get_job("remote").status == JobStatus.COMPLETED


def test_malformed_marker_is_held_without_becoming_local_work(tmp_path):
    path = tmp_path / "jobs.sqlite3"
    seed(path)
    with JobRepository(path) as repo:
        with repo.transaction() as connection:
            connection.execute(
                "UPDATE jobs SET execution_metadata = ? WHERE job_id = ?",
                (json.dumps({"serial_attempt": {"version": 999}}), "remote"),
            )
        _, queue, _ = compose(
            repo, SerialRecoveryAdapters("mac_pilot", Mock(), Mock(), enabled=True)
        )
        assert queue.dispatch_summary()["serial_attempt_jobs"] == ["remote"]
        assert queue.claim_next_job() is None
        assert queue.requeue_for_app_close("remote") is None
        assert repo.count([JobStatus.RUNNING]) == 1


def test_runner_direct_cancel_and_forced_close_preserve_stale_attempt(tmp_path):
    path = tmp_path / "jobs.sqlite3"
    attempt = seed(path)
    repo = JobRepository(path)
    _, queue, runner = compose(repo)
    stale = job("remote")
    runner._current_job = stale
    runner._current_cancel_token = Mock()
    runner.begin_shutdown()
    runner.cancel_current(return_to_queue=True)
    runner._current_cancel_token.cancel.assert_not_called()
    assert not runner.is_cancel_requested()
    assert runner._settle_cancel(stale).execution_metadata.serial_attempt == attempt
    repo.close_leaving_interrupted(stale)
    with JobRepository(path) as reopened:
        assert read_attempt(reopened, "remote") == attempt


def test_injected_runner_cannot_bypass_recovery_order(tmp_path):
    path = tmp_path / "jobs.sqlite3"
    attempt = seed(path)
    with JobRepository(path) as repo:
        with pytest.raises(RuntimeCompositionError, match="precede runner"):
            compose(repo, readers(attempt), runner=Mock())


def test_desktop_startup_composition_reads_150b_publication_without_recollection(
    tmp_path, monkeypatch
):
    from src.app import runtime_stack
    from src.utils.atomic_io import atomic_write_bytes
    from src.utils.logger import close_all_structured_loggers
    from src.video import serial_result_collector as collection
    from src.video.serial_result_collector import SerialResultCollector
    from src.video.serial_result_contract import PilotResultContract
    from tests.video.test_serial_result_collector import Source
    from tests.video.test_serial_result_collector import receipt as frame_receipt

    path = tmp_path / "jobs.sqlite3"
    attempt = seed(path)
    collector = SerialResultCollector(
        PilotResultContract(attempt.acknowledgement, "stablenew/pilot"),
        staging_root=tmp_path / "private",
        output_root=tmp_path / "output",
    )
    source = Source(attempt.acknowledgement)
    evidence = source.evidence()
    terminal = frame_receipt(attempt.acknowledgement, evidence)
    monkeypatch.setattr(
        "src.video.frames_out.export_image_sequence_video",
        lambda **kw: atomic_write_bytes(kw["output_path"], b"synthetic mp4"),
    )
    monkeypatch.setattr(collection, "verify_encoded_video", lambda *_: None)
    expected = collector.collect(attempt, terminal, evidence, source)
    before = {p: p.read_bytes() for p in collector.publication_path.rglob("*") if p.is_file()}
    adapters = SerialRecoveryAdapters(
        "mac_pilot", Mock(read_receipt=Mock(return_value=terminal)), collector, enabled=True
    )
    original = runtime_stack.build_queue_stack
    monkeypatch.setattr(runtime_stack, "resolve_job_repository_location", lambda: path)
    monkeypatch.setattr(
        "src.controller.job_execution_controller.build_queue_stack",
        lambda **kw: original(**kw, serial_recovery=adapters),
    )
    app = AppController(None, threaded=False)
    try:
        stack = app.pipeline_controller.get_runtime_stack()
        stack.verify()
        assert stack.repository.path == path
        assert stack.repository.get_job_model("remote").result == expected
        assert stack.queue.get_job("remote").status == JobStatus.COMPLETED
        assert stack.queue.dispatch_summary()["held_serial"] == 0
        assert not stack.runner.is_running()
    finally:
        app.shutdown_app("isolated-startup-close")
        close_all_structured_loggers()
    assert adapters.receipts.read_receipt.call_count == 1
    assert len(source.reads) == 17
    assert before == {p: p.read_bytes() for p in before}
