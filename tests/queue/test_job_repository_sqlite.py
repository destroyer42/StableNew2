from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from src.pipeline.cli_njr_builder import build_cli_njr
from src.queue.job_history_store import INTERRUPTED_RESTART_ACTION_REQUIRED
from src.queue.job_model import Job, JobPriority, JobStatus, RetryAttempt, StageCheckpoint
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.single_node_runner import SingleNodeJobRunner
from src.utils.error_envelope_v2 import UnifiedErrorEnvelope


def _job(job_id: str, *, parent: str | None = None) -> Job:
    record = build_cli_njr(
        prompt=f"prompt {job_id}",
        batch_size=1,
        run_name=job_id,
        config={
            "txt2img": {
                "model": "test.safetensors",
                "steps": 4,
                "cfg_scale": 5.0,
                "width": 64,
                "height": 64,
            }
        },
    )
    if parent:
        record = replace(
            record,
            source=replace(
                record.source,
                parent_job_id=parent,
                parent_artifact_id="artifact-parent",
            ),
        )
    job = Job(job_id=record.job_id, snapshot={"normalized_job": record.to_dict()})
    job._normalized_record = record  # type: ignore[attr-defined]
    return job


def test_queued_job_and_order_survive_restart(tmp_path: Path) -> None:
    path = tmp_path / "jobs.sqlite3"
    repository = JobRepository(path)
    queue = JobQueue(repository=repository)
    queue.submit(_job("first"))
    queue.submit(_job("second"))
    queue.move_up("second")
    repository.close()

    restarted_repository = JobRepository(path)
    restarted = JobQueue(repository=restarted_repository)
    assert [job.job_id for job in restarted.list_active_jobs_ordered()] == ["second", "first"]


def test_running_job_becomes_action_required_after_restart(tmp_path: Path) -> None:
    path = tmp_path / "jobs.sqlite3"
    repository = JobRepository(path)
    queue = JobQueue(repository=repository)
    queue.submit(_job("interrupted"))
    queue.mark_running("interrupted")
    repository.close()

    restarted_repository = JobRepository(path)
    restarted = JobQueue(repository=restarted_repository)
    recovered = restarted.get_job("interrupted")
    assert recovered is not None
    assert recovered.status == JobStatus.FAILED
    assert recovered.execution_metadata.last_control_action == (
        "restart_interrupted_action_required"
    )
    assert recovered.execution_metadata.return_to_queue_count == 0
    assert recovered.error_envelope is not None
    assert recovered.error_envelope.error_type == INTERRUPTED_RESTART_ACTION_REQUIRED
    assert recovered.error_envelope.context == {
        "recovery_identifier": INTERRUPTED_RESTART_ACTION_REQUIRED,
        "action_required": True,
        "generation_outcome": "ambiguous",
        "automatic_replay": False,
    }
    assert "not automatically replayed" in recovered.error_message
    assert restarted.list_active_jobs_ordered() == []
    assert restarted.get_next_job() is None
    executed: list[str] = []
    runner = SingleNodeJobRunner(
        restarted,
        lambda job: executed.append(job.job_id) or {"success": True},
    )
    assert runner.run_next_once() is False
    assert executed == []

    history_entry = restarted_repository.get_job("interrupted")
    assert history_entry is not None
    assert history_entry.status == JobStatus.FAILED
    assert history_entry.error_envelope is not None
    assert history_entry.error_envelope.error_type == INTERRUPTED_RESTART_ACTION_REQUIRED


def test_interrupted_recovery_preserves_execution_evidence(tmp_path: Path) -> None:
    path = tmp_path / "jobs.sqlite3"
    repository = JobRepository(path)
    queue = JobQueue(repository=repository)
    job = _job("interrupted-child", parent="parent")
    queue.submit(job)
    queue.mark_running(job.job_id)
    job.execution_metadata.external_pids = [4321]
    job.execution_metadata.retry_attempts.append(
        RetryAttempt(stage="txt2img", attempt_index=1, max_attempts=2, reason="timeout")
    )
    job.execution_metadata.stage_checkpoints.append(
        StageCheckpoint(
            stage_name="txt2img",
            output_paths=["output/checkpoint.png"],
            metadata={"seed": 42},
        )
    )
    job.error_envelope = UnifiedErrorEnvelope(
        error_type="BackendDiagnostic",
        subsystem="pipeline",
        severity="WARNING",
        message="last backend diagnostic",
        cause=None,
        stack="backend-stack",
        job_id=job.job_id,
        stage="txt2img",
        retry_info={"attempt": 1},
    )
    queue.persist_runtime_state(job)
    persisted_running = repository.transition_job(
        job,
        JobStatus.RUNNING,
        result={
            "variants": [{"path": "output/possibly-produced.png"}],
            "metadata": {"backend_request_id": "request-7"},
        },
    )
    original_snapshot = persisted_running.snapshot
    original_created_at = persisted_running.created_at
    original_started_at = persisted_running.started_at
    original_storage_identity = tuple(
        repository._connection.execute(  # noqa: SLF001 - persistence contract evidence
            """
            SELECT njr_fingerprint, queue_order, queued_at
            FROM jobs WHERE job_id = ?
            """,
            (job.job_id,),
        ).fetchone()
    )
    repository.close()

    with JobRepository(path) as restarted_repository:
        restarted = JobQueue(repository=restarted_repository)
        recovered = restarted.get_job(job.job_id)
        assert recovered is not None
        assert recovered.status == JobStatus.FAILED
        assert recovered.snapshot == original_snapshot
        assert recovered.created_at == original_created_at
        assert recovered.started_at == original_started_at
        assert recovered.completed_at is not None
        recovered_storage_identity = tuple(
            restarted_repository._connection.execute(  # noqa: SLF001
                """
                SELECT njr_fingerprint, queue_order, queued_at
                FROM jobs WHERE job_id = ?
                """,
                (job.job_id,),
            ).fetchone()
        )
        assert recovered_storage_identity == original_storage_identity
        assert recovered.result == {
            "variants": [{"path": "output/possibly-produced.png"}],
            "metadata": {"backend_request_id": "request-7"},
        }
        assert restarted_repository.get_artifact_references(job.job_id) == [
            "output/possibly-produced.png"
        ]
        assert restarted_repository.get_lineage(job.job_id) == (
            "parent",
            "artifact-parent",
        )
        assert recovered.execution_metadata.external_pids == [4321]
        assert recovered.execution_metadata.retry_attempts[0].reason == "timeout"
        assert recovered.execution_metadata.stage_checkpoints[0].metadata == {"seed": 42}
        assert recovered.execution_metadata.return_to_queue_count == 0
        assert recovered.error_envelope is not None
        assert recovered.error_envelope.stage == "txt2img"
        assert recovered.error_envelope.retry_info == {"attempt": 1}
        assert recovered.error_envelope.context["prior_error_envelope"]["error_type"] == (
            "BackendDiagnostic"
        )


def test_restart_keeps_queued_order_and_excludes_interrupted_job(tmp_path: Path) -> None:
    path = tmp_path / "jobs.sqlite3"
    repository = JobRepository(path)
    queue = JobQueue(repository=repository)
    queue.submit(_job("first"))
    queue.submit(_job("interrupted"))
    queue.submit(_job("second"))
    queue.mark_running("interrupted")
    queue.pause()
    repository.close()

    restarted_repository = JobRepository(path)
    restarted = JobQueue(repository=restarted_repository)
    assert restarted.is_paused() is True
    assert [job.job_id for job in restarted.list_active_jobs_ordered()] == ["first", "second"]
    assert restarted.get_next_job() is None
    restarted.resume()
    assert restarted.get_next_job().job_id == "first"
    assert restarted.get_next_job().job_id == "second"
    assert restarted.get_next_job() is None


@pytest.mark.parametrize(
    ("status", "error"),
    [(JobStatus.COMPLETED, None), (JobStatus.FAILED, "boom"), (JobStatus.CANCELLED, "stop")],
)
def test_terminal_history_survives_restart(
    tmp_path: Path, status: JobStatus, error: str | None
) -> None:
    path = tmp_path / f"{status.value}.sqlite3"
    repository = JobRepository(path)
    queue = JobQueue(repository=repository)
    queue.submit(_job(status.value))
    if status != JobStatus.CANCELLED:
        queue.mark_running(status.value)
    if status == JobStatus.COMPLETED:
        queue.mark_completed(status.value, {"image_paths": ["output/image.png"]})
    elif status == JobStatus.FAILED:
        queue.mark_failed(status.value, error or "failed", {"code": "pipeline_failed"})
    else:
        queue.mark_cancelled(status.value, error)
    repository.close()

    with JobRepository(path) as restarted:
        entry = restarted.get_job(status.value)
        assert entry is not None
        assert entry.status == status
        assert entry.error_message == error
        if status == JobStatus.COMPLETED:
            assert restarted.get_artifact_references(status.value) == ["output/image.png"]


def test_retry_checkpoint_result_and_lineage_survive(tmp_path: Path) -> None:
    path = tmp_path / "jobs.sqlite3"
    repository = JobRepository(path)
    queue = JobQueue(repository=repository)
    job = _job("child", parent="parent")
    queue.submit(job)
    queue.mark_running(job.job_id)
    job.execution_metadata.retry_attempts.append(
        RetryAttempt(stage="txt2img", attempt_index=2, max_attempts=2, reason="restart")
    )
    job.execution_metadata.stage_checkpoints.append(
        StageCheckpoint(stage_name="txt2img", output_paths=["output/checkpoint.png"])
    )
    queue.persist_runtime_state(job)
    queue.mark_completed(job.job_id, {"variants": [{"path": "output/final.png"}]})
    repository.close()

    with JobRepository(path) as restarted:
        restored = restarted.get_job_model("child")
        assert restored is not None
        assert restored.execution_metadata.retry_attempts[0].attempt_index == 2
        assert restored.execution_metadata.stage_checkpoints[0].output_paths == [
            "output/checkpoint.png"
        ]
        assert restored.result == {"variants": [{"path": "output/final.png"}]}
        assert restarted.get_artifact_references("child") == ["output/final.png"]
        assert restarted.get_lineage("child") == ("parent", "artifact-parent")


def test_failed_transition_rolls_back_without_partial_state(tmp_path: Path) -> None:
    repository = JobRepository(tmp_path / "jobs.sqlite3")
    queue = JobQueue(repository=repository)
    job = _job("atomic")
    queue.submit(job)
    with repository.transaction() as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_running BEFORE UPDATE OF status ON jobs
            WHEN NEW.status = 'running'
            BEGIN SELECT RAISE(ABORT, 'injected transition failure'); END
            """
        )
    with pytest.raises(sqlite3.IntegrityError, match="injected transition failure"):
        repository.transition_job(job, JobStatus.RUNNING)
    persisted = repository.get_job_model("atomic")
    assert persisted is not None
    assert persisted.status == JobStatus.QUEUED
    assert persisted.completed_at is None


_RECOVERY_ACTION = "restart_interrupted_action_required"


def _forbid_hydration(monkeypatch, repository: JobRepository) -> None:
    def forbidden(*_args, **_kwargs):
        raise AssertionError("Scalar recovery projection must not hydrate jobs/NJRs")

    monkeypatch.setattr(repository, "_row_to_job", forbidden)
    monkeypatch.setattr("src.utils.snapshot_builder_v2.normalized_job_from_snapshot", forbidden)


def _metadata_only_authorizer(action, table, column, *_args):
    if action == sqlite3.SQLITE_READ and table == "jobs" and column != "execution_metadata":
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


@pytest.mark.parametrize("count", [0, 1, 3])
def test_control_action_count_is_exact_and_read_only(tmp_path: Path, monkeypatch, count: int) -> None:
    with JobRepository(tmp_path / "jobs.sqlite3") as repository:
        queue = JobQueue(repository=repository)
        for index in range(count):
            job = _job(f"recovered-{index}")
            job.execution_metadata.last_control_action = _RECOVERY_ACTION
            queue.submit(job)
        queue.submit(_job("unrelated"))
        before = [tuple(row) for row in repository._connection.execute("SELECT * FROM jobs")]
        counts = {status: repository.count([status]) for status in JobStatus}
        changes = repository._connection.total_changes
        _forbid_hydration(monkeypatch, repository)
        repository._connection.set_authorizer(_metadata_only_authorizer)
        try:
            assert repository.count_jobs_with_last_control_action(_RECOVERY_ACTION) == count
        finally:
            repository._connection.set_authorizer(None)
        assert repository._connection.total_changes == changes
        assert [tuple(row) for row in repository._connection.execute("SELECT * FROM jobs")] == before
        assert {status: repository.count([status]) for status in JobStatus} == counts


@pytest.mark.parametrize(
    "metadata",
    [
        "", "null", "{}", "[]", '"restart_interrupted_action_required"',
        '{"last_control_action":null}', '{"last_control_action":false}',
        '{"last_control_action":123}', '{"last_control_action":"other_action"}',
        '{"last_control_action":"restart_interrupted_action_required_suffix"}',
        '{"note":"restart_interrupted_action_required"}',
        '{"nested":{"last_control_action":"restart_interrupted_action_required"}}',
        '[{"last_control_action":"restart_interrupted_action_required"}]',
        '{"last_control_action":"restart_interrupted_action_required"',
    ],
)
def test_control_action_count_excludes_missing_null_malformed_and_unrelated_metadata(
    tmp_path: Path, monkeypatch, metadata: str,
) -> None:
    with JobRepository(tmp_path / "jobs.sqlite3") as repository:
        JobQueue(repository=repository).submit(_job("metadata"))
        repository._connection.execute(
            "UPDATE jobs SET execution_metadata = ? WHERE job_id = ?", (metadata, "metadata")
        )
        _forbid_hydration(monkeypatch, repository)
        assert repository.count_jobs_with_last_control_action(_RECOVERY_ACTION) == 0


def test_control_action_count_empty_repository(tmp_path: Path, monkeypatch) -> None:
    with JobRepository(tmp_path / "jobs.sqlite3") as repository:
        _forbid_hydration(monkeypatch, repository)
        assert repository.count_jobs_with_last_control_action(_RECOVERY_ACTION) == 0


def test_control_action_count_at_workstation_scale_reads_only_metadata(
    tmp_path: Path, monkeypatch,
) -> None:
    with JobRepository(tmp_path / "jobs.sqlite3") as repository:
        JobQueue(repository=repository).submit(_job("template"))
        template = dict(repository._connection.execute("SELECT * FROM jobs").fetchone())
        columns = tuple(template)
        rows = []
        expected = 0
        for index in range(10_925):
            action = _RECOVERY_ACTION if index % 701 == 0 else "unrelated"
            expected += action == _RECOVERY_ACTION
            row = {
                **template,
                "job_id": f"scale-{index}",
                "status": "queued" if index < 33 else "completed",
                # Poison unrelated payloads so accidental reconstruction cannot be hidden.
                "njr_snapshot": "not an NJR", "result_json": "not a result",
                "artifact_references": "not artifacts",
                "execution_metadata": json.dumps({"last_control_action": action}),
            }
            rows.append(tuple(row[column] for column in columns))
        with repository.transaction() as connection:
            connection.executemany(
                f"INSERT INTO jobs ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                rows,
            )
        assert repository.count() == 10_926
        assert repository.count([JobStatus.QUEUED]) == 34
        changes = repository._connection.total_changes
        # The count reads on its own read-only connection (it must not hold the shared repository lock for a scan of
        # the whole file), so the trace and the metadata-only authorizer go on THAT connection.
        shared_queries: list[str] = []
        reader_queries: list[str] = []
        repository._connection.set_trace_callback(shared_queries.append)
        real_connect = sqlite3.connect

        def instrumented_connect(*args, **kwargs):
            connection = real_connect(*args, **kwargs)
            connection.set_trace_callback(reader_queries.append)
            connection.set_authorizer(_metadata_only_authorizer)
            return connection

        monkeypatch.setattr("src.queue.job_repository.sqlite3.connect", instrumented_connect)
        _forbid_hydration(monkeypatch, repository)
        try:
            assert repository.count_jobs_with_last_control_action(_RECOVERY_ACTION) == expected
        finally:
            repository._connection.set_trace_callback(None)
        assert reader_queries == ["SELECT execution_metadata FROM jobs"]
        assert shared_queries == []
        assert repository._connection.total_changes == changes


def test_worker_id_round_trips_through_repository_and_history(tmp_path: Path) -> None:
    path = tmp_path / "worker.sqlite3"
    repository = JobRepository(path)
    job = _job("with-worker")
    job.worker_id = "local"
    JobQueue(repository=repository).submit(job)
    repository.close()

    with JobRepository(path) as restarted:
        model = restarted.get_job_model("with-worker")
        entry = restarted.get_job("with-worker")
        assert model is not None and model.worker_id == "local"
        assert entry is not None and entry.worker_id == "local"


def test_legacy_row_without_worker_id_still_loads(tmp_path: Path) -> None:
    path = tmp_path / "legacy.sqlite3"
    repository = JobRepository(path)
    JobQueue(repository=repository).submit(_job("legacy"))
    repository.close()

    connection = sqlite3.connect(path)
    try:
        connection.execute("UPDATE jobs SET worker_id = NULL WHERE job_id = ?", ("legacy",))
        connection.commit()
    finally:
        connection.close()

    with JobRepository(path) as restarted:
        model = restarted.get_job_model("legacy")
        entry = restarted.get_job("legacy")
        assert model is not None and model.worker_id is None
        assert entry is not None and entry.worker_id is None


def test_after_a_restart_waiting_jobs_run_once_and_in_turn_without_the_interrupted_one(
    tmp_path: Path,
) -> None:
    path = tmp_path / "jobs.sqlite3"
    repository = JobRepository(path)
    queue = JobQueue(repository=repository)
    queue.submit(_job("interrupted"))
    queue.mark_running("interrupted")
    queue.submit(_job("waiting"))
    urgent = _job("urgent")
    urgent.priority = JobPriority.HIGH
    queue.submit(urgent)
    repository.close()

    restarted = JobQueue(repository=JobRepository(path))
    restarted.submit(_job("added-later"))
    dispatched: list[str] = []
    while (job := restarted.claim_next_job()) is not None:
        dispatched.append(job.job_id)
        restarted.mark_completed(job.job_id)
    assert dispatched == ["urgent", "waiting", "added-later"]
