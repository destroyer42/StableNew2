"""AUDIT-02: verified copies of the job database, on small temporary databases."""

from __future__ import annotations

import shutil
import sqlite3
from collections import namedtuple
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src.queue import job_database_backup as backup

DAY = timedelta(days=1)
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
Usage = namedtuple("Usage", "total used free")


def _make_database(path: Path, rows: int = 400) -> sqlite3.Connection:
    """A WAL database with a few hundred pages; the returned writer stays open, as the app's does."""

    writer = sqlite3.connect(path, isolation_level=None)
    writer.execute("PRAGMA journal_mode = WAL")
    writer.execute("CREATE TABLE jobs (job_id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
    writer.execute("CREATE INDEX idx_body ON jobs(body)")
    writer.execute("BEGIN")
    writer.executemany(
        "INSERT INTO jobs(body) VALUES (?)", [(f"{n:06d}" + "x" * 900,) for n in range(rows)]
    )
    writer.execute("COMMIT")
    return writer


def _count(path: Path) -> int:
    connection = sqlite3.connect(path)
    try:
        return int(connection.execute("SELECT COUNT(*) FROM jobs").fetchone()[0])
    finally:
        connection.close()


def _files(database: Path) -> list[str]:
    folder = backup.backup_folder(database)
    return sorted(path.name for path in folder.iterdir()) if folder.exists() else []


def _idle() -> bool:
    return False


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "jobs.sqlite3"
    writer = _make_database(path)
    yield path
    writer.close()


def test_a_database_that_is_written_to_still_yields_a_sound_copy(tmp_path) -> None:
    path = tmp_path / "jobs.sqlite3"
    writer = _make_database(path)
    steps = 0

    def write_twice_during_the_copy() -> bool:
        nonlocal steps
        steps += 1
        if steps in (3, 6):
            writer.execute("INSERT INTO jobs(body) VALUES ('written during the copy')")
        return False

    outcome = backup.back_up(path, job_running=write_twice_during_the_copy, pages=16, now=NOW)
    writer.close()

    assert outcome.status == "made", outcome.detail
    assert backup.check_database(outcome.path).ok is True
    assert _count(outcome.path) == 402  # both writes restarted the copy, so both are in it
    assert _files(path) == [outcome.path.name]  # one self-contained file: no partial, -wal or -shm


def test_a_database_that_never_stops_changing_gives_up(tmp_path) -> None:
    path = tmp_path / "jobs.sqlite3"
    writer = _make_database(path)

    def write_on_every_step() -> bool:
        writer.execute("INSERT INTO jobs(body) VALUES ('again')")
        return False

    outcome = backup.back_up(path, job_running=write_on_every_step, pages=16, now=NOW)
    writer.close()

    assert (outcome.status, outcome.detail) == (
        "failed",
        "the database kept changing while it was copied",
    )
    assert _files(path) == []


def test_only_the_two_newest_copies_are_kept(database) -> None:
    made = [backup.back_up(database, job_running=_idle, now=NOW + DAY * day) for day in range(4)]

    assert [outcome.status for outcome in made] == ["made"] * 4
    assert [item.path for item in backup.verified_backups(database)] == [made[3].path, made[2].path]
    assert len(_files(database)) == 2


def test_the_copy_just_made_is_kept_when_the_clock_went_backwards(database) -> None:
    for day in (10, 12):
        backup.back_up(database, job_running=_idle, now=NOW + DAY * day)

    outcome = backup.back_up(database, job_running=_idle, now=NOW)

    assert outcome.status == "made" and outcome.path.exists()
    assert len(_files(database)) == 2


def test_at_most_one_copy_a_day(database) -> None:
    first = backup.back_up(database, job_running=_idle, now=NOW)

    second = backup.back_up(database, job_running=_idle, now=NOW + timedelta(hours=23))

    assert (second.status, second.path) == ("recent", first.path)
    assert len(_files(database)) == 1


def test_low_disk_skips_and_says_why(database, monkeypatch) -> None:
    size = database.stat().st_size
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: Usage(10**12, 0, size))

    outcome = backup.back_up(database, job_running=_idle, now=NOW)

    assert outcome.status == "low_disk"
    assert "twice the database size" in outcome.detail
    assert _files(database) == []


def test_a_running_job_stops_a_copy_before_it_starts(database) -> None:
    outcome = backup.back_up(database, job_running=lambda: True, now=NOW)

    assert outcome.status == "busy"
    assert _files(database) == []


@pytest.mark.parametrize(
    ("reason", "detail"), [("job", "a job started"), ("close", "StableNew is closing")]
)
def test_a_job_start_or_app_close_cancels_the_copy(database, reason, detail) -> None:
    calls = {"job": 0, "close": 0}

    def after_a_few_steps(name: str) -> bool:
        calls[name] += 1
        return name == reason and calls[name] > 3

    outcome = backup.back_up(
        database,
        job_running=lambda: after_a_few_steps("job"),
        closing=lambda: after_a_few_steps("close"),
        pages=16,
        now=NOW,
    )

    assert (outcome.status, outcome.detail) == ("cancelled", detail)
    assert _files(database) == []


def _damage(path: Path) -> None:
    """Overwrite pages in the middle of a closed database."""

    data = bytearray(path.read_bytes())
    start = (len(data) // 4096 // 2) * 4096
    data[start : start + 8 * 4096] = b"\xab" * (8 * 4096)
    path.write_bytes(bytes(data))


def test_a_corrupt_copy_is_rejected_and_never_replaces_a_good_one(tmp_path) -> None:
    path = tmp_path / "jobs.sqlite3"
    _make_database(path).close()
    good = backup.back_up(path, job_running=_idle, now=NOW)
    good_bytes = good.path.read_bytes()
    _damage(path)

    outcome = backup.back_up(path, job_running=_idle, now=NOW + DAY * 2)

    assert outcome.status == "rejected"
    assert _files(path) == [good.path.name]
    assert good.path.read_bytes() == good_bytes


def test_a_partial_left_by_a_crash_is_removed_and_never_counted(database) -> None:
    folder = backup.backup_folder(database)
    folder.mkdir()
    (folder / "jobs-20261201T000000Z.sqlite3.partial").write_bytes(b"half a copy")

    assert backup.verified_backups(database) == []
    outcome = backup.back_up(database, job_running=_idle, now=NOW)

    assert _files(database) == [outcome.path.name]


def test_the_check_reports_damage_and_leaves_the_file_as_it_was(tmp_path) -> None:
    path = tmp_path / "jobs.sqlite3"
    _make_database(path).close()
    assert backup.check_database(path).ok is True
    _damage(path)
    damaged = path.read_bytes()

    check = backup.check_database(path)

    assert check.ok is False and check.detail
    assert path.read_bytes() == damaged


def test_a_check_that_cannot_run_is_not_a_failure(database, tmp_path) -> None:
    assert backup.check_database(tmp_path / "missing.sqlite3").ok is None
    assert backup.check_database(database, should_stop=lambda: True).ok is None


def test_the_warning_names_the_newest_verified_copy(database) -> None:
    assert "No verified backup exists yet." in backup.failed_check_warning(database, "bad page")
    backup.back_up(database, job_running=_idle, now=NOW)
    newest = backup.back_up(database, job_running=_idle, now=NOW + DAY)

    text = backup.failed_check_warning(database, "bad page")

    assert "bad page" in text and str(newest.path) in text and "jobs.sqlite3-wal" in text
