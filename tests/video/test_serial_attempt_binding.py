"""Offline admission, exact request and transactional binding regressions for 150D."""

from copy import deepcopy
from dataclasses import replace

import pytest

from src.controller.job_service import JobService
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import AttemptConflict, AttemptIdentity, AttemptState
from src.queue.serial_attempt_repository import begin_attempt, read_attempt
from src.services.serial_attempt_service import SerialAttemptService
from src.utils.njr_identity import snapshot_fingerprint
from src.video.serial_result_contract import canonical_bytes, sha256
from tests.helpers.serial_pilot import PNG, pilot_job
from tests.video.test_video_adapter_contract import GOLDEN_GRAPH


@pytest.fixture
def pilot(tmp_path):
    with JobRepository(tmp_path / "pilot.sqlite") as repo:
        queue = JobQueue(repository=repo)
        service = SerialAttemptService(repo, authorized_target_id="mac_pilot", enabled=True)
        yield repo, queue, service


def expected(repo):
    graph = deepcopy(GOLDEN_GRAPH)
    namespace = sha256(canonical_bytes(["clip", "take"]))
    graph["11"]["inputs"]["filename_prefix"] = f"stablenew/wan22_{namespace}"
    return AttemptIdentity(
        "clip",
        "take",
        "mac_pilot",
        snapshot_fingerprint(repo.get_job_model("clip").snapshot),
        sha256(PNG),
        sha256(canonical_bytes(graph)),
    )


@pytest.mark.parametrize("target", [None, "legacy"])
def test_production_admission_stays_local(pilot, tmp_path, target):
    repo, queue, service = pilot
    submissions = JobService(queue, require_normalized_records=True)
    submissions.auto_run_enabled = False
    try:
        local = pilot_job(tmp_path, "clip", target)
        assert submissions.submit_njrs([local._normalized_record]) == ["clip"]
        remote = pilot_job(tmp_path, "remote")
        with pytest.raises(ValueError, match="target policy"):
            submissions.submit_njrs([remote._normalized_record])
        assert queue.claim_next_job().job_id == "clip"
        identity = expected(repo)
        with pytest.raises(AttemptConflict):
            service.begin(identity)
        with pytest.raises(AttemptConflict):
            begin_attempt(repo, identity)
        assert repo.get_job_model("clip").execution_metadata.serial_attempt is None
        assert repo.get_job_model("remote") is None
    finally:
        submissions.runner.stop()


@pytest.mark.parametrize(
    "changes",
    [
        {"target": "windows_pilot"},
        {"prompt": "Another prompt"},
        {"seed": "1220"},
        {"frame_count": 21},
        {"workflow_version": "1.6.0"},
    ],
)
def test_even_consistent_other_requests_are_refused(pilot, tmp_path, changes):
    repo, queue, service = pilot
    queue.submit(pilot_job(tmp_path, "clip", **changes))
    queue.claim_next_job()
    with pytest.raises(AttemptConflict):
        service.bind("clip", "take")
    assert repo.get_job_model("clip").execution_metadata.serial_attempt is None


def test_exact_compiled_identity_and_prepared_bytes_reverified(pilot, tmp_path):
    repo, queue, service = pilot
    queue.submit(pilot_job(tmp_path, "clip"))
    queue.claim_next_job()
    identity = expected(repo)
    assert service.bind("clip", "take") == identity
    assert service.bind("clip", "other").request_sha256 != identity.request_sha256
    for field in ("request_sha256", "prepared_input_sha256", "njr_fingerprint"):
        with pytest.raises(AttemptConflict):
            service.begin(replace(identity, **{field: "0" * 64}))
    prepared = service.begin(identity)
    path = tmp_path / "prepared.png"
    path.write_bytes(PNG + b"changed")
    with pytest.raises(AttemptConflict):
        service.record_dispatch_intent(prepared)
    assert read_attempt(repo, "clip") == prepared
    path.write_bytes(PNG)
    assert service.record_dispatch_intent(prepared).state == AttemptState.DISPATCH_UNKNOWN
    with pytest.raises(AttemptConflict, match="Stale"):
        service.record_dispatch_intent(prepared)


def test_snapshot_changed_after_validation_cannot_commit_intent(pilot, tmp_path, monkeypatch):
    import src.services.serial_attempt_service as module

    repo, queue, service = pilot
    queue.submit(pilot_job(tmp_path, "clip"))
    queue.claim_next_job()
    prepared = service.begin(expected(repo))
    advance = module.advance_attempt

    def race(repository, attempt):
        with repository.transaction() as connection:
            connection.execute(
                "UPDATE jobs SET njr_snapshot = njr_snapshot || ' ' WHERE job_id = 'clip'"
            )
        return advance(repository, attempt)

    monkeypatch.setattr(module, "advance_attempt", race)
    with pytest.raises(AttemptConflict, match="snapshot changed"):
        service.record_dispatch_intent(prepared)
    assert read_attempt(repo, "clip") == prepared
