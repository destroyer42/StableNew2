"""PERF-LOCKS: UI and projection reads never take the repository lock the queue worker needs.

The History refresh read ran on the shared connection under ``job_repository``'s lock. In the 2026-11-26..29 logs it
held that lock 115 times (310 s in total, up to 14.7 s) and the queue worker waited up to 13.9 s for its next
transition. The other UI reads below had the same shape. A file repository now serves them from their own short-lived
read-only connection (a WAL reader never blocks the writer).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import replace

import pytest

from src.pipeline.cli_njr_builder import build_cli_njr
from src.queue.history_query import HistoryQuery
from src.queue.job_model import Job, JobStatus
from src.queue.job_repository import JobRepository

TERMINAL = {JobStatus.COMPLETED, JobStatus.FAILED}
#: Padding added to each synthetic stored NJR, close to the live repository's average snapshot.
PADDING_BYTES = 60_000
TERMINAL_ROWS = 1200
#: Newer than every finished job, so a newest-first walk meets them first (the live queue holds hundreds).
QUEUED_ROWS = 400


def _job(job_id: str) -> Job:
    record = build_cli_njr(
        prompt=f"prompt {job_id}",
        batch_size=1,
        run_name=job_id,
        config={
            "txt2img": {
                "model": "m.safetensors",
                "steps": 4,
                "cfg_scale": 5.0,
                "width": 64,
                "height": 64,
            }
        },
    )
    record = replace(record, job_id=job_id)
    job = Job(job_id=job_id, snapshot={"normalized_job": record.to_dict()})
    job._normalized_record = record  # type: ignore[attr-defined]
    return job


def _clone(
    repository: JobRepository, source_id: str, prefix: str, count: int, status: str, day: int
) -> None:
    """``count`` copies of ``source_id`` with padded snapshots, written straight to the table (fast to seed)."""

    with repository.transaction() as connection:
        columns = [row["name"] for row in connection.execute("PRAGMA table_info(jobs)")]
        expressions = {
            "job_id": f"printf('{prefix}-%05d', n.value)",
            "status": f"'{status}'",
            "queue_order": f"{day}000000 + n.value",
            "created_at": f"printf('2026-11-{day:02d}T00:00:%09.3f', n.value / 1000.0)",
            "njr_snapshot": f"json_set(j.njr_snapshot, '$.padding', printf('%.*c', {PADDING_BYTES}, 'x'))",
        }
        selected = ", ".join(expressions.get(name, f"j.{name}") for name in columns)
        connection.execute(
            f"WITH RECURSIVE n(value) AS (SELECT 1 UNION ALL SELECT value + 1 FROM n WHERE value < {count}) "
            f"INSERT INTO jobs ({', '.join(columns)}) SELECT {selected} FROM jobs j, n WHERE j.job_id = ?",
            (source_id,),
        )


@pytest.fixture(scope="module")
def large_repository(tmp_path_factory: pytest.TempPathFactory):
    repository = JobRepository(tmp_path_factory.mktemp("large") / "jobs.sqlite3")
    seed = _job("seed")
    repository.record_job_submission(seed)
    _clone(repository, "seed", "done", TERMINAL_ROWS, "completed", day=1)
    _clone(repository, "seed", "wait", QUEUED_ROWS, "queued", day=2)
    yield repository
    repository.close()


UI_READS: list[tuple[str, Callable[[JobRepository], object]]] = [
    ("history_refresh", lambda r: r.list_recent_jobs(statuses=TERMINAL, limit=20)),
    (
        "history_refresh_with_stop",
        lambda r: r.list_recent_jobs(statuses=TERMINAL, limit=20, stop=threading.Event()),
    ),
    ("duration_stats", lambda r: r.list_jobs(limit=50)),
    (
        "history_search",
        lambda r: r.query_history(HistoryQuery(text="prompt", limit=10, max_examined=400)),
    ),
    ("model_evidence", lambda r: r.read_run_evidence_page(window=100)),
    ("batch_candidates", lambda r: r.read_batch_candidate_page(window=100)),
    ("phone_page", lambda r: r.read_phone_job_page("owner")),
    ("job_entries", lambda r: r.get_job_entries(["done-00001", "done-00002"])),
    ("replay_children", lambda r: r.list_replay_child_rows(["done-00001"])),
    ("review_children", lambda r: r.read_review_child_rows(parent_job_ids=["done-00001"])),
    (
        "experiment_siblings",
        lambda r: r.list_experiment_sibling_entries("done-00001", "experiment"),
    ),
    # Point lookups the Tk thread makes (the Learning tab reconciles one job per variant).
    ("job_model", lambda r: r.get_job_model("done-00001")),
    ("job_entry", lambda r: r.get_job("done-00001")),
    ("experiment_snapshot", lambda r: r.get_experiment_snapshot("0" * 64)),
]


@pytest.mark.parametrize(
    "read", [read for _name, read in UI_READS], ids=[name for name, _read in UI_READS]
)
def test_a_ui_read_finishes_while_a_writer_holds_the_repository_lock(
    large_repository: JobRepository, read
):
    """Pre-fix: every one of these waited for the lock, so a write and a UI read stalled each other."""

    finished = threading.Event()
    failures: list[BaseException] = []

    def run() -> None:
        try:
            read(large_repository)
        except BaseException as exc:  # noqa: BLE001 - reported by the assertion below
            failures.append(exc)
        finally:
            finished.set()

    with large_repository.transaction():  # a queue transition in flight
        reader = threading.Thread(target=run, daemon=True)
        reader.start()
        completed_under_the_lock = finished.wait(20)
    reader.join(20)

    assert completed_under_the_lock, "the UI read waited for the repository lock"
    assert failures == []


def test_the_queue_worker_never_waits_behind_a_running_history_refresh(
    large_repository: JobRepository,
):
    """The worker keeps writing while the refresh loops: the refresh never takes the lock, so no write queues for it."""

    repository = large_repository
    lock_users: set[str] = set()
    original_acquire = repository._lock.acquire  # noqa: SLF001

    def recording_acquire(*args, **kwargs):
        lock_users.add(threading.current_thread().name)
        return original_acquire(*args, **kwargs)

    stop = threading.Event()
    refreshes: list[list[str]] = []
    failures: list[BaseException] = []

    def refresh_loop() -> None:
        try:
            while not stop.is_set():
                entries = repository.list_recent_jobs(statuses=TERMINAL, limit=20)
                refreshes.append([entry.job_id for entry in entries])
                repository.list_jobs(limit=100)
        except BaseException as exc:  # noqa: BLE001
            failures.append(exc)

    repository._lock.acquire = recording_acquire  # type: ignore[method-assign]  # noqa: SLF001
    refresher = threading.Thread(target=refresh_loop, name="HistoryProjectionRefresh", daemon=True)
    waits: list[float] = []
    try:
        refresher.start()
        job = repository.get_job_model("wait-00001")
        assert job is not None
        started = time.perf_counter()
        repository.transition_job(job, JobStatus.RUNNING)
        waits.append(time.perf_counter() - started)
        while len(refreshes) < 3 and not failures:
            started = time.perf_counter()
            repository.update_progress(job.job_id, 0.5, 1.0)
            waits.append(time.perf_counter() - started)
    finally:
        stop.set()
        refresher.join(60)
        repository._lock.acquire = original_acquire  # type: ignore[method-assign]  # noqa: SLF001

    assert failures == []
    assert "HistoryProjectionRefresh" not in lock_users
    assert refreshes[0] == [
        f"done-{index:05d}" for index in range(TERMINAL_ROWS, TERMINAL_ROWS - 20, -1)
    ]
    # A generous bound for a loaded CI disk; the logged waits this fixes were up to 13.9 s.
    assert max(waits) < 3.0, f"slowest queue write {max(waits):.2f}s"


@pytest.mark.parametrize(
    "statuses", [TERMINAL, {JobStatus.COMPLETED}, {JobStatus.FAILED}, {JobStatus.CANCELLED}]
)
def test_finished_job_lists_pick_their_rows_from_indexes_alone(
    large_repository: JobRepository, statuses
):
    """``status`` is stored after the NJR snapshot, so testing it on the row reads that snapshot's overflow pages.

    Newer non-matching jobs (the queued ones) must be skipped inside the indexes, never by reading their rows.
    """

    statements: list[str] = []
    original = large_repository._reader  # noqa: SLF001

    @contextmanager
    def traced():
        with original() as connection:
            connection.set_trace_callback(statements.append)
            yield connection

    large_repository._reader = traced  # type: ignore[method-assign]  # noqa: SLF001
    try:
        large_repository.list_recent_jobs(statuses=set(statuses), limit=5)
    finally:
        large_repository._reader = original  # type: ignore[method-assign]  # noqa: SLF001

    (sql,) = [text for text in statements if text.lstrip().upper().startswith("SELECT * FROM JOBS")]
    with large_repository.transaction() as connection:
        plan = [str(row["detail"]) for row in connection.execute("EXPLAIN QUERY PLAN " + sql)]
    scans = [
        line
        for line in plan
        if line.startswith(("SCAN jobs", "SEARCH jobs")) and "(rowid=?)" not in line
    ]
    assert scans, plan
    assert all("USING COVERING INDEX" in line for line in scans), plan
