"""PHONE-NOTIFY: when a run counts as finished on the PC."""

from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from src.app.phone_runs import SETTLED_S, RunWatch, _inbox_waits, build_run_watch, read_job_ends


class Bench:
    def __init__(self, folder) -> None:
        self.path = folder / "phone_runs.json"
        self.ends: dict[str, tuple[str, str]] = {}
        self.time = 100.0
        self.now = datetime(2026, 12, 1, tzinfo=UTC)
        self.more = False
        self.start()

    def start(self) -> None:
        self.watch = RunWatch(
            lambda ids: {job: self.ends[job] for job in ids if job in self.ends},
            self.path,
            more_to_come=lambda _key: self.more,
            monotonic=lambda: self.time,
            now=lambda: self.now,
        )

    def submit(self, *jobs: str, batch: str = "") -> None:
        metadata = {}
        if batch:
            metadata["batch"] = {
                "schema": "stablenew.batch.v1",
                "batch_kind": "inbox",
                "batch_id": batch,
                "source_index": 0,
                "source_count": 9,
            }
        for job in jobs:
            self.ends[job] = ("queued", "")
            snapshot = {"normalized_job": {"provenance": {"metadata": metadata}}}
            self.watch.submitted(SimpleNamespace(job_id=job, snapshot=snapshot), None)

    def end(self, job: str, status: str = "completed") -> None:
        self.now += timedelta(seconds=1)
        self.ends[job] = (status, self.now.isoformat())

    def told(self) -> bool:
        """Whether a run finished since the last call."""

        self.time += SETTLED_S
        self.now += timedelta(seconds=1)
        member = self.watch()
        before, self.member = getattr(self, "member", None), member
        return member is not None and member != before


@pytest.fixture
def bench(tmp_path) -> Bench:
    return Bench(tmp_path)


def test_a_run_ends_with_its_last_job_once(bench) -> None:
    bench.submit("a", "b")
    assert not bench.told() and bench.member is None
    bench.end("a")
    assert not bench.told()
    bench.end("b", "failed")
    assert bench.told() and bench.member["version"] == 1
    assert not bench.told()


def test_two_submissions_are_two_runs(bench) -> None:
    bench.submit("a")
    bench.time += 5
    bench.submit("b")
    bench.end("a")
    assert bench.told()
    bench.end("b")
    assert bench.told()


def test_a_cancelled_run_and_one_that_made_nothing_are_not_told(bench) -> None:
    bench.submit("a", "b")
    bench.end("a")
    bench.end("b", "cancelled")
    assert not bench.told()
    bench.submit("c")
    bench.end("c", "failed")
    assert not bench.told()
    bench.submit("gone")
    del bench.ends["gone"]
    assert not bench.told()


def test_one_job_taken_out_does_not_hide_the_run(bench) -> None:
    bench.submit("a", "b")
    bench.end("a", "cancelled")
    bench.end("b")
    assert bench.told()


def test_a_run_survives_a_restart(bench) -> None:
    bench.submit("a", "b")
    bench.end("a")
    assert not bench.told()
    bench.start()
    bench.end("b")
    assert bench.told()
    bench.start()
    assert not bench.told() and bench.member is not None


def test_a_batch_is_one_run_however_it_is_admitted(bench) -> None:
    bench.submit("a", batch="night-1")
    bench.time += 60
    bench.submit("b", batch="night-1")
    bench.end("a")
    assert not bench.told()
    bench.end("b")
    bench.more = True
    assert not bench.told()
    bench.more = False
    assert bench.told()


def test_a_damaged_file_and_a_failing_database_harm_nothing(bench) -> None:
    bench.path.write_text("[", encoding="utf-8")
    bench.start()
    bench.submit("a")

    def locked(_ids: list[str]) -> dict[str, tuple[str, str]]:
        raise sqlite3.OperationalError("database is locked")

    bench.watch._ends = locked
    assert not bench.told() and bench.member is None


def test_the_inbox_says_whether_more_of_a_batch_comes() -> None:
    rows = [
        SimpleNamespace(batch_id="one", state="deferred"),
        SimpleNamespace(batch_id="two", state="done"),
    ]
    controls = SimpleNamespace(snapshot=lambda: SimpleNamespace(rows=rows))
    app = SimpleNamespace(batch_inbox_panel=SimpleNamespace(controls=controls))
    assert _inbox_waits(app, "inbox:one") and not _inbox_waits(app, "inbox:two")
    assert not _inbox_waits(app, "review:one") and not _inbox_waits(SimpleNamespace(), "inbox:one")


def test_the_ends_are_read_from_the_job_table_and_the_event_is_followed(tmp_path) -> None:
    file = tmp_path / "jobs.sqlite3"
    with closing(sqlite3.connect(file)) as db, db:
        db.execute("CREATE TABLE jobs (job_id TEXT, status TEXT, completed_at TEXT)")
        db.execute("INSERT INTO jobs VALUES ('a', 'completed', '2026'), ('b', 'queued', NULL)")

    @contextmanager
    def reader():
        with closing(sqlite3.connect(file)) as db:
            db.row_factory = sqlite3.Row
            yield db

    repository = SimpleNamespace(_reader=reader)
    assert read_job_ends(repository, ["a", "b", "c"]) == {
        "a": ("completed", "2026"),
        "b": ("queued", ""),
    }

    heard = {}
    service = SimpleNamespace(EVENT_JOB_SUBMITTED="submitted", register_callback=heard.__setitem__)
    watch = build_run_watch(
        SimpleNamespace(job_service=service), SimpleNamespace(repository=repository), tmp_path
    )
    assert heard["submitted"] == watch.submitted and watch() is None
    assert build_run_watch(SimpleNamespace(), None, tmp_path)() is None
