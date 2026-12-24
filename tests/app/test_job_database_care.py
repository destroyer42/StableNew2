"""AUDIT-02: the job database is checked after startup, warned about when damaged, and backed up while idle."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app import backup_notice, runtime_stack
from src.app import job_database_care as care
from src.queue.job_database_backup import back_up, backup_folder, verified_backups
from src.queue.job_repository import JobRepository


class Root:
    def __init__(self) -> None:
        self.scheduled: list[tuple[int, Any]] = []

    def after(self, ms: int, call: Any) -> None:
        self.scheduled.append((ms, call))

    def run_next(self) -> int:
        ms, call = self.scheduled.pop(0)
        call()
        return ms


class InlineThreads:
    def add_shutdown_listener(self, _listener):
        return lambda: None

    def spawn(self, target, **_kwargs) -> None:
        target()


@pytest.fixture(autouse=True)
def inline_threads(monkeypatch):
    monkeypatch.setattr(care, "get_thread_registry", InlineThreads)
    monkeypatch.setattr(care, "OFF_DISK_BACKUP_DIR", None)  # never the real D: drive
    monkeypatch.setattr(backup_notice, "_notices", {})  # a notice must not reach another test


def _start(database: Path | None, running: list[str] | None = None):
    root, warnings, log = Root(), [], []
    queue = SimpleNamespace(
        repository=SimpleNamespace(path=database), list_jobs=lambda _status: list(running or [])
    )
    app = SimpleNamespace(job_service=SimpleNamespace(job_queue=queue), _append_log=log.append)
    care.schedule_job_database_care(
        root, app, warn=lambda title, text: warnings.append((title, text))
    )
    return root, warnings, log


def _first_pass(root: Root) -> None:
    assert root.run_next() == care.FIRST_RUN_MS  # nothing is read before the delayed first tick
    while root.scheduled and root.scheduled[0][0] == care.POLL_MS:
        root.run_next()


def _database(tmp_path: Path) -> Path:
    path = tmp_path / "jobs.sqlite3"
    JobRepository(path).close()
    return path


def _damage(path: Path) -> None:
    """Break the last index's root page, which the repository does not read when it opens."""

    connection = sqlite3.connect(path)
    page_size = connection.execute("PRAGMA page_size").fetchone()[0]
    root_page = connection.execute(
        "SELECT rootpage FROM sqlite_master WHERE name = 'idx_jobs_created_at'"
    ).fetchone()[0]
    connection.close()
    data = bytearray(path.read_bytes())
    data[(root_page - 1) * page_size : root_page * page_size] = b"\xab" * page_size
    path.write_bytes(bytes(data))


def test_a_healthy_database_is_checked_and_then_backed_up(tmp_path) -> None:
    database = _database(tmp_path)
    root, warnings, log = _start(database)
    assert not backup_folder(database).exists()

    _first_pass(root)

    newest = verified_backups(database)[0]
    assert warnings == []
    assert log == [f"[job database] Backed up to {newest.path}"]
    assert [ms for ms, _ in root.scheduled] == [care.REPEAT_MS]


def test_a_failed_check_on_open_warns_and_names_the_newest_backup(tmp_path) -> None:
    database = _database(tmp_path)
    good = back_up(database, job_running=lambda: False)
    _damage(database)
    damaged = database.read_bytes()
    root, warnings, log = _start(database)

    _first_pass(root)
    root.run_next()  # the next half-hour tick must not copy the damaged database or warn again

    [(title, text)] = warnings
    assert title == care.CHECK_FAILED_TITLE
    assert str(good.path) in text
    assert log == [f"[job database] {text}"]
    assert [item.path for item in verified_backups(database)] == [good.path]
    assert database.read_bytes() == damaged


def test_a_running_job_delays_the_backup_without_noise(tmp_path) -> None:
    database = _database(tmp_path)
    root, warnings, log = _start(database, running=["job-1"])

    _first_pass(root)

    assert (warnings, log, verified_backups(database)) == ([], [], [])


def test_low_disk_is_shown_to_the_operator_once(tmp_path, monkeypatch) -> None:
    database = _database(tmp_path)
    monkeypatch.setattr("shutil.disk_usage", lambda _path: SimpleNamespace(free=0))
    root, warnings, log = _start(database)

    _first_pass(root)
    root.run_next()
    while root.scheduled and root.scheduled[0][0] == care.POLL_MS:
        root.run_next()

    assert warnings == []
    assert len(log) == 1 and "Backup skipped" in log[0] and "twice the database size" in log[0]


def test_without_a_database_file_nothing_is_scheduled() -> None:
    root, _warnings, _log = _start(None)

    assert root.scheduled == []


def test_a_database_too_damaged_to_open_names_the_backup_in_the_log(tmp_path, caplog) -> None:
    database = _database(tmp_path)
    good = back_up(database, job_running=lambda: False)
    database.write_bytes(b"this is not a database" * 500)

    with caplog.at_level(logging.CRITICAL), pytest.raises(sqlite3.DatabaseError):
        runtime_stack._open_application_repository(database)

    assert str(good.path) in caplog.text


def test_the_pc_shows_the_c_only_notice_once_and_says_when_it_clears(tmp_path, monkeypatch) -> None:
    from datetime import UTC, datetime, timedelta

    database = _database(tmp_path)
    off = tmp_path / "D" / "daily"
    off.mkdir(parents=True)
    old = datetime.now(UTC) - timedelta(hours=60)
    (off / f"jobs-{old:%Y%m%dT%H%M%SZ}.sqlite3").write_bytes(b"x")
    monkeypatch.setattr(care, "OFF_DISK_BACKUP_DIR", off)
    monkeypatch.setattr(care, "back_up", lambda *a, **k: care.BackupOutcome("busy", "test"))
    backup_notice.set_notice(None)
    root, warnings, log = _start(database)
    _first_pass(root)
    assert [title for title, _ in warnings] == [care.C_ONLY_TITLE]
    assert backup_notice.current_notice()
    root.run_next()  # next tick
    while root.scheduled and root.scheduled[0][0] == care.POLL_MS:
        root.run_next()
    assert len(warnings) == 1  # not repeated
    fresh = datetime.now(UTC)
    (off / f"jobs-{fresh:%Y%m%dT%H%M%SZ}.sqlite3").write_bytes(b"x")
    root.run_next()
    while root.scheduled and root.scheduled[0][0] == care.POLL_MS:
        root.run_next()
    assert backup_notice.current_notice() is None
    assert any("second drive again" in line for line in log)
    backup_notice.set_notice(None)
