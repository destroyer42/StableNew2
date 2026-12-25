"""FARM-2B: the database allows one running row per worker, this PC and the Mac. Temporary databases, fakes only."""

from __future__ import annotations

import json
import logging
import random
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from src.queue import serial_attempt_repository as serial
from src.queue.interrupt_marks import JobDispatchRecorder
from src.queue.job_model import Job, JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import (
    CONSENT_KEY,
    AttemptConflict,
    AttemptIdentity,
    AttemptState,
    SerialAttempt,
)
from src.queue.single_node_runner import SingleNodeJobRunner
from src.utils.njr_identity import snapshot_fingerprint
from tests.helpers.njr_factory import make_queue_job
from tests.helpers.two_workers import mac_job, run_on_mac

DEADLINE = 20.0


def _copied(name: str) -> Job:
    """A Mac job's marks under another job id: nobody can say whose it is."""
    return make_queue_job(
        name, extra_metadata={CONSENT_KEY: {"target": "mac_image", "job_id": "another"}}
    )


MAKE: dict[str, Any] = {
    "pc": make_queue_job,
    "mac_image": mac_job,
    "mac_pilot": lambda name: mac_job(name, "mac_pilot"),
    "unreadable": _copied,
}
WORKER = {"pc": "pc", "mac_image": "mac", "mac_pilot": "mac", "unreadable": "unreadable"}


def _may_run_beside(first: str, second: str) -> bool:
    return {WORKER[first], WORKER[second]} == {"pc", "mac"}


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "jobs.sqlite3"


@pytest.fixture
def repo(path: Path):
    with JobRepository(path) as repository:
        yield repository


def _add(repo: JobRepository, kind: str, name: str) -> str:
    repo.record_job_submission(MAKE[kind](name))
    return name


def _start(repo: JobRepository, name: str) -> Job:
    job = repo.get_job_model(name)
    return repo.transition_job(job, JobStatus.RUNNING, expected_status=JobStatus.QUEUED)


def _refused(repo: JobRepository, name: str) -> bool:
    try:
        _start(repo, name)
    except AttemptConflict:
        assert repo.get_job(name).status is JobStatus.QUEUED  # nothing was written
        return True
    return False


def _edit(repo: JobRepository, column: str, value: str, name: str) -> None:
    with repo.transaction() as connection:
        connection.execute(f"UPDATE jobs SET {column} = ? WHERE job_id = ?", (value, name))


def _running(repo: JobRepository) -> list[str]:
    return sorted(e.job_id for e in repo.list_jobs(limit=100) if e.status is JobStatus.RUNNING)


def _begin(repo: JobRepository, name: str) -> SerialAttempt:
    fingerprint = snapshot_fingerprint(repo.get_job_model(name).snapshot)
    identity = AttemptIdentity(name, "attempt_1", "mac_image", fingerprint, "a" * 64, "b" * 64)
    return serial.begin_attempt(repo, identity)


# 1. The rule ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("second", MAKE)
@pytest.mark.parametrize("first", MAKE)
def test_a_claim_needs_its_own_worker_free(repo: JobRepository, first: str, second: str) -> None:
    _start(repo, _add(repo, first, "first"))
    _add(repo, second, "second")
    assert _refused(repo, "second") is not _may_run_beside(first, second)


@pytest.mark.parametrize("first", MAKE)
def test_a_finished_job_frees_its_worker(repo: JobRepository, first: str) -> None:
    repo.transition_job(_start(repo, _add(repo, first, "first")), JobStatus.COMPLETED)
    assert not _refused(repo, _add(repo, first, "second"))


@pytest.mark.parametrize("second", ["pc", "mac_image"])
@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("njr_snapshot", "not json"),
        ("njr_snapshot", "{}"),
        ("njr_snapshot", json.dumps({"normalized_job": {"provenance": {"metadata": []}}})),
        # The mark is there, but not where a job keeps it.
        (
            "njr_snapshot",
            json.dumps({"normalized_job": {}, CONSENT_KEY: {}}, separators=(",", ":")),
        ),
        ("execution_metadata", '{"serial_attempt"'),
        ("execution_metadata", json.dumps({"serial_attempt": None})),
        ("execution_metadata", json.dumps({"serial_attempt": {"version": 99}})),
    ],
)
def test_a_damaged_running_row_blocks_both_workers(
    repo: JobRepository, column: str, value: str, second: str
) -> None:
    _start(repo, _add(repo, "pc", "first"))
    _add(repo, second, "second")
    _edit(repo, column, value, "first")
    assert _refused(repo, "second")


def test_an_attempt_begins_beside_a_job_of_this_pc(repo: JobRepository) -> None:
    _start(repo, _add(repo, "pc", "pc"))
    _start(repo, _add(repo, "mac_image", "mac"))
    assert _begin(repo, "mac").state is AttemptState.PREPARED


@pytest.mark.parametrize("other", ["mac_image", "mac_pilot", "unreadable"])
def test_no_attempt_begins_beside_a_second_mac_job_or_an_unreadable_one(
    repo: JobRepository, other: str
) -> None:
    _start(repo, _add(repo, "mac_image", "mac"))
    _edit(repo, "status", "running", _add(repo, other, "other"))  # past the claim
    with pytest.raises(AttemptConflict, match="Another job"):
        _begin(repo, "mac")
    assert not serial.owns_serial_attempt(repo, "mac")


# 2. Two connections --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(4))
def test_two_connections_never_start_two_jobs_of_one_worker(
    repo: JobRepository, path: Path, seed: int
) -> None:
    rng = random.Random(seed)
    with JobRepository(path) as other, ThreadPoolExecutor(2) as pool:
        for number in range(12):
            kinds = [rng.choice(list(MAKE)) for _ in range(2)]
            names = [_add(repo, kind, f"{number}-{i}") for i, kind in enumerate(kinds)]
            barrier = threading.Barrier(2)

            def claim(repository: JobRepository, name: str, gate: threading.Barrier) -> bool:
                gate.wait(DEADLINE)
                return not _refused(repository, name)

            pairs = zip((repo, other), names, strict=True)
            started = [pool.submit(claim, r, name, barrier) for r, name in pairs]
            won = [future.result(DEADLINE) for future in started]

            assert sum(won) == (2 if _may_run_beside(*kinds) else 1)
            assert _running(repo) == [name for name, ok in zip(names, won, strict=True) if ok]
            for name, ok in zip(names, won, strict=True):
                end = JobStatus.COMPLETED if ok else JobStatus.CANCELLED
                repo.transition_job(repo.get_job_model(name), end)


# 3. The app still runs one job in total ------------------------------------------------------------------------------


def test_the_queue_starts_nothing_beside_an_open_attempt_though_the_database_would(
    repo: JobRepository,
) -> None:
    queue = JobQueue(repository=repo)
    run_on_mac(queue, mac_job("mac"))
    _begin(repo, "mac")  # the queue was not told: the claim itself looks
    queue.submit(make_queue_job("pc"))
    assert queue.claim_next_job() is None and queue.is_job_held("pc")
    assert _running(repo) == ["mac"]
    assert not _refused(repo, "pc")  # so it was the queue that held it


def test_the_runner_runs_one_job_at_a_time(repo: JobRepository) -> None:
    queue = JobQueue(repository=repo)
    names = [f"job-{number}" for number in range(5)]
    seen: list[list[str]] = []
    done = threading.Event()

    def run(_job: Any) -> dict[str, Any]:
        seen.append(_running(repo))
        if len(seen) == len(names):
            done.set()
        return {"success": True}

    runner = SingleNodeJobRunner(queue, run, poll_interval=0.005)
    for name in names:
        queue.submit(make_queue_job(name))
    runner.start()
    try:
        assert done.wait(DEADLINE)
    finally:
        assert runner.stop(timeout=DEADLINE)
    assert seen == [[name] for name in names]


def test_a_refused_claim_leaves_the_job_waiting_and_says_why(
    repo: JobRepository, caplog: pytest.LogCaptureFixture
) -> None:
    queue = JobQueue(repository=repo)
    queue.submit(make_queue_job("first"))
    queue.submit(make_queue_job("second"))
    assert queue.claim_next_job().job_id == "first"
    with caplog.at_level(logging.WARNING):
        assert queue.claim_next_job() is None and queue.claim_next_job() is None
    assert caplog.text.count("second was not claimed: Another job owns the render slot: first") == 1
    assert repo.get_job("second").status is JobStatus.QUEUED
    queue.mark_completed("first", {"success": True})
    assert queue.claim_next_job().job_id == "second"


# 4. Restart, also into an older version ------------------------------------------------------------------------------


def _older_claim_rule(connection: sqlite3.Connection, row: sqlite3.Row) -> None:
    """``guard_serial_claim`` of the versions that know ``-150`` but not one job per worker, copied."""
    rows = connection.execute(
        "SELECT execution_metadata FROM jobs WHERE status = 'running' AND job_id != ?",
        (row["job_id"],),
    )
    if any(serial.has_serial_attempt(other["execution_metadata"]) for other in rows):
        raise AttemptConflict("Serial attempt still owns the render slot")


@pytest.mark.parametrize("version", ["this", "older"])
@pytest.mark.parametrize("sent", [False, True])
def test_a_restart_with_a_running_job_on_each_worker(
    path: Path, monkeypatch: pytest.MonkeyPatch, version: str, sent: bool
) -> None:
    with JobRepository(path) as first:
        queue = JobQueue(repository=first)
        queue.submit(make_queue_job("pc"))
        queue.submit(make_queue_job("next"))
        job = queue.claim_next_job()
        if sent:  # to an engine that may live on: it may have made something
            JobDispatchRecorder(queue, job).sent(owned=False)
        _start(first, _add(first, "mac_image", "mac"))
        attempt = serial.advance_attempt(first, _begin(first, "mac"))
        assert _running(first) == ["mac", "pc"]

    if version == "older":
        monkeypatch.setattr(serial, "guard_serial_claim", _older_claim_rule)
    with JobRepository(path) as second:
        assert second.get_setting("schema_version") == serial.SERIAL_WRITER_VERSION
        restored = JobQueue(repository=second)
        # The crash rule of today: put back once when it had made nothing for certain, else failed and never replayed.
        assert second.get_job("pc").status is (JobStatus.FAILED if sent else JobStatus.QUEUED)
        # The Mac's row and its attempt are as they were, and an attempt is never begun twice.
        assert _running(second) == ["mac"] and serial.read_attempt(second, "mac") == attempt
        with pytest.raises(AttemptConflict, match="already owns an attempt"):
            _begin(second, "mac")
        assert restored.claim_next_job() is None and _running(second) == ["mac"]
        assert _refused(second, "next") is (version == "older")
        assert second.get_setting("schema_version") == serial.SERIAL_WRITER_VERSION
