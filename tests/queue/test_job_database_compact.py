"""AUDIT-21C: the offline tool stores repeats once and compacts, and any stop leaves the live database as it was.

Every database here is made up in ``tmp_path``, and every run uses a free port, so the lock of a StableNew that is
running on this computer is neither read nor held.
"""

from __future__ import annotations

import csv
import functools
import hashlib
import shutil
import socket
import sqlite3
import subprocess
import sys
from collections import namedtuple
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from src.queue import job_database_compact as compact
from src.queue import result_blocks
from src.queue.job_database_backup import backup_folder
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.utils.single_instance import SingleInstanceLock
from tests.queue.test_job_repository_sqlite import _job
from tests.queue.test_result_blocks import (
    _canonical,
    _complete,
    _digest,
    _full_result,
    _record,
    _set_row,
)
from tools import compact_job_database as cli

EMBEDDED = ("old-1", "old-2", "old-3", "failed")
CHANGED = (*EMBEDDED, "v3-only")


def _sql(path: Path, *statements: tuple[str, tuple[Any, ...]]) -> None:
    with closing(sqlite3.connect(path)) as connection, connection:
        for statement, parameters in statements:
            connection.execute(statement, parameters)


def _dump(path: Path) -> dict[str, list[tuple[Any, ...]]]:
    """Every row of every table with its rowid."""

    with closing(sqlite3.connect(path)) as connection:
        names = [
            name
            for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        ]
        return {
            name: connection.execute(f"SELECT rowid, * FROM {name} ORDER BY rowid").fetchall()
            for name in names
        }


def _results(path: Path) -> dict[str, Any]:
    with JobRepository.open_read_only(path) as repository:
        return {job_id: repository.get_job(job_id).result for job_id in repository.identities()}  # type: ignore[union-attr]


def _text(path: Path, job_id: str) -> str:
    with closing(sqlite3.connect(path)) as connection:
        return str(
            connection.execute(
                "SELECT result_json FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()[0]
        )


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Full copies, the build that stored only the optimizer record, and today's rows, in one file.

    The row ids have a gap (``gone`` was deleted), so a compaction that renumbers rows cannot pass.
    """

    path = tmp_path_factory.mktemp("template") / "jobs.sqlite3"
    repository = JobRepository(path)
    queue = JobQueue(repository=repository)
    _complete(queue, "gone", {"variants": ["x" * 200_000]})
    for job_id in (*EMBEDDED, "v3-only", "new", "plain"):
        _complete(queue, job_id, _full_result() if job_id == "new" else {"variants": []})
    for job_id in ("running", "queued"):
        queue.submit(_job(job_id))
    repository.close()

    embedded = _canonical(_full_result())
    for job_id in (*EMBEDDED, "running"):
        _set_row(path, job_id, embedded, {})
    reference = _canonical({result_blocks.REFERENCE_KEY: _digest(_record())})
    _set_row(path, "v3-only", embedded.replace(_canonical(_record()), reference), {})
    _sql(
        path,
        ("DELETE FROM jobs WHERE job_id = 'gone'", ()),
        ("UPDATE jobs SET status = 'running' WHERE job_id = 'running'", ()),
        ("UPDATE jobs SET status = 'failed' WHERE job_id = 'failed'", ()),
        ("INSERT INTO experiment_snapshots VALUES ('abc', '{\"plan\": 1}', 'then')", ()),
        ("INSERT INTO repository_metadata VALUES ('setting', 'kept')", ()),
    )
    assert [item.name for item in path.parent.iterdir()] == ["jobs.sqlite3"]
    return path


@pytest.fixture
def database(template: Path, tmp_path: Path) -> Path:
    """This test's own copy of ``template``, which nothing writes to."""

    path = tmp_path / "state" / "jobs.sqlite3"
    path.parent.mkdir()
    shutil.copyfile(template, path)
    return path


class _Run:
    """One operator: the same port, list and backup folder for a dry run and an apply."""

    def __init__(self, database: Path, root: Path) -> None:
        self.database = database
        self.list_path = root / "list.csv"
        self.backups = root / "elsewhere" / "backups"
        self.lines: list[str] = []
        with closing(socket.socket()) as probe:
            probe.bind(("127.0.0.1", 0))
            self.port: int = probe.getsockname()[1]
        self.code = ""

    def dry_run(self) -> compact.DryRun:
        found = compact.dry_run(
            self.database, self.list_path, self.backups, port=self.port, say=self.lines.append
        )
        self.code = found.code
        return found

    def apply(self) -> compact.Applied:
        return compact.apply(
            self.database,
            self.list_path,
            self.code,
            self.backups,
            port=self.port,
            say=self.lines.append,
        )

    def stops(self, match: str) -> None:
        """``apply`` stops for this reason, and the live file and its folder are byte for byte as they were."""

        self.lines.clear()
        before = self.database.read_bytes()
        with pytest.raises(compact.CompactionStopped, match=match):
            self.apply()
        assert self.database.read_bytes() == before
        assert not list(self.database.parent.glob(f"{compact.WORK_PREFIX}*"))
        assert not any(line.startswith("Done") for line in self.lines)


@pytest.fixture
def run(database: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Run:
    # Asking a port nobody listens on takes Windows a second; the tests below that need the answer ask for real.
    monkeypatch.setattr(SingleInstanceLock, "is_gui_running", staticmethod(lambda port: False))
    return _Run(database, tmp_path)


def test_the_dry_run_lists_the_jobs_and_changes_nothing(run: _Run) -> None:
    before = run.database.read_bytes()

    found = run.dry_run()

    assert run.database.read_bytes() == before
    content = run.list_path.read_bytes()
    assert found.code == hashlib.sha256(content).hexdigest()
    rows = list(csv.DictReader(content.decode("utf-8").splitlines()))
    assert [row["job_id"] for row in rows] == list(CHANGED)
    assert all(int(row["bytes_after"]) < int(row["bytes_before"]) for row in rows)
    assert found.jobs == len(CHANGED) and found.bytes_freed > 0 and found.left_as_is == {}
    assert not run.backups.exists()


def test_apply_stores_repeats_once_and_every_job_reads_as_before(run: _Run) -> None:
    results, rows = _results(run.database), _dump(run.database)
    run.dry_run()

    applied = run.apply()

    after = _dump(run.database)
    assert _results(run.database) == results
    assert results["old-1"] == results["v3-only"] == _full_result()
    # The rewritten rows are the rows today's StableNew writes for the same result.
    new = _text(run.database, "new")
    assert all(_text(run.database, job_id) == new for job_id in CHANGED)
    # Nothing else changed: not the running job, another column, another table, an older body, or a row id.
    at = 25  # rowid, then result_json is the 25th column
    assert _text(run.database, "running") == _canonical(_full_result())
    assert [(*row[:at], *row[at + 1 :]) for row in after["jobs"]] == [
        (*row[:at], *row[at + 1 :]) for row in rows["jobs"]
    ]
    untouched = [row for row in rows["jobs"] if row[1] not in CHANGED]
    assert [row for row in after["jobs"] if row[1] not in CHANGED] == untouched
    assert {name: value for name, value in after.items() if name != "jobs"} == {
        name: value for name, value in rows.items() if name != "jobs"
    }
    assert applied.bytes_after == run.database.stat().st_size < applied.bytes_before
    assert _dump(applied.backup) == rows
    assert applied.backup.parent == run.backups
    assert [path.name for path in run.database.parent.iterdir()] == ["jobs.sqlite3"]
    assert any(str(applied.backup) in line for line in run.lines)

    run.list_path.unlink()
    again = run.dry_run()
    assert again.jobs == 0
    run.stops("names no job")


def test_new_bodies_are_added_once(run: _Run) -> None:
    """No job holds these records by reference yet, as in a database from before 28 November."""

    _sql(
        run.database,
        ("DELETE FROM jobs WHERE job_id IN ('new', 'v3-only')", ()),
        ("DELETE FROM result_blocks", ()),
    )
    results = _results(run.database)
    run.dry_run()
    run.apply()

    blocks = _dump(run.database)["result_blocks"]
    assert len(blocks) == 3
    assert all(hashlib.sha256(row[2].encode()).hexdigest() == row[1] for row in blocks)
    assert _results(run.database) == results


def test_the_application_opens_the_compacted_database_and_adds_to_it(run: _Run) -> None:
    run.dry_run()
    run.apply()

    with JobRepository(run.database) as repository:
        _complete(JobQueue(repository=repository), "later", _full_result())
        assert repository.get_job("later").result == _full_result()  # type: ignore[union-attr]
        assert repository.get_job("old-1").result == _full_result()  # type: ignore[union-attr]


def test_a_row_that_would_not_read_back_exactly_is_left_as_it_is(run: _Run) -> None:
    missing = {"replay_descriptor": {"note": "n" * 400, "prompt_optimizer_v3": {}}}
    missing["replay_descriptor"]["prompt_optimizer_v3"] = {result_blocks.REFERENCE_KEY: "0" * 64}
    unsorted = '{"prompt_optimizer_v3":{"z":"' + "n" * 400 + '","a":1}}'
    for job_id, text in (
        ("old-1", _canonical(missing)),
        ("old-2", "{not json"),
        ("old-3", unsorted),
    ):
        _set_row(run.database, job_id, text, {})

    found = run.dry_run()
    run.apply()

    assert set(found.left_as_is) == {"old-1", "old-2", "old-3"}
    assert "is not stored" in found.left_as_is["old-1"]
    assert _text(run.database, "old-1") == _canonical(missing)
    assert _text(run.database, "old-2") == "{not json"
    assert _text(run.database, "old-3") == unsorted
    assert _text(run.database, "failed") == _text(run.database, "new")


# --- refusals ----------------------------------------------------------------------------------------------------------


def test_it_refuses_while_stablenew_holds_its_lock(run: _Run) -> None:
    run.dry_run()
    run.list_path.rename(run.list_path.with_name("kept.csv"))
    application = SingleInstanceLock(port=run.port, os_lock=True)
    assert application.acquire()
    try:
        with pytest.raises(compact.CompactionStopped, match="StableNew is running"):
            run.dry_run()
        assert not run.list_path.exists()
        run.list_path.with_name("kept.csv").rename(run.list_path)
        run.stops("StableNew is running")
    finally:
        application.release()


def test_it_refuses_while_a_stablenew_started_without_the_lock_has_the_port(
    database: Path, tmp_path: Path
) -> None:
    run = _Run(database, tmp_path)
    application = SingleInstanceLock(port=run.port, os_lock=False)
    assert application.acquire()
    try:
        with pytest.raises(compact.CompactionStopped, match="StableNew is running"):
            run.dry_run()
    finally:
        application.release()


def test_stablenew_cannot_start_while_it_runs(run: _Run, monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[bool] = []
    real = compact.copy_and_check

    def start_midway(*args: Any) -> Any:
        started.append(SingleInstanceLock(port=run.port, os_lock=True).acquire())
        return real(*args)

    monkeypatch.setattr(compact, "copy_and_check", start_midway)
    run.dry_run()
    run.apply()
    assert started == [False]
    application = SingleInstanceLock(port=run.port, os_lock=True)
    assert application.acquire()  # released at the end
    application.release()


@pytest.mark.parametrize("statement", ["SELECT COUNT(*) FROM jobs", "BEGIN IMMEDIATE"])
def test_it_refuses_while_another_connection_has_the_file(run: _Run, statement: str) -> None:
    """An idle connection counts: the first statement has finished long before the tool starts."""

    run.dry_run()
    with closing(sqlite3.connect(run.database, isolation_level=None)) as other:
        other.execute(statement).fetchall()
        run.stops("Another program is using")
        assert not run.backups.exists()


def test_it_refuses_a_list_or_code_that_does_not_belong(run: _Run) -> None:
    code = run.dry_run().code
    run.code = "0" * 64
    run.stops("code does not belong")
    run.code = code
    with open(run.list_path, "a", encoding="utf-8") as stream:
        stream.write("plain,0,0,0\n")
    run.stops("code does not belong")


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("UPDATE jobs SET result_json = '{}' WHERE job_id = 'old-2'", "old-2 has changed"),
        ("UPDATE jobs SET status = 'queued' WHERE job_id = 'old-2'", "old-2 is not as it was"),
        ("DELETE FROM jobs WHERE job_id = 'old-2'", "old-2 is not as it was"),
    ],
)
def test_one_listed_job_that_changed_stops_the_run(run: _Run, change: str, reason: str) -> None:
    run.dry_run()
    _sql(run.database, (change, ()))
    run.stops(reason)


def test_low_disk_space_stops_it_and_the_dry_run_says_so(
    run: _Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    usage = namedtuple("usage", "total used free")
    size = run.database.stat().st_size
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: usage(10**12, 0, 4 * size - 1))
    run.dry_run()
    assert any(line.startswith("NOT READY TO APPLY") for line in run.lines)
    run.stops("four times the database size")


def test_the_applications_own_backup_folder_is_refused(run: _Run) -> None:
    run.backups = backup_folder(run.database)
    run.dry_run()
    run.stops("StableNew's own backup folder")


def test_a_backup_folder_that_cannot_be_made_stops_it(run: _Run, tmp_path: Path) -> None:
    (tmp_path / "file").write_text("not a folder", encoding="utf-8")
    run.backups = tmp_path / "file" / "backups"
    run.dry_run()
    run.stops("Error")


def test_a_database_whose_copy_fails_its_check_stops_it(run: _Run) -> None:
    """The backup is the check of the live file: damage is never compacted away."""

    run.dry_run()
    with closing(sqlite3.connect(run.database)) as connection:
        page_size = connection.execute("PRAGMA page_size").fetchone()[0]
        root = connection.execute(
            "SELECT rootpage FROM sqlite_master WHERE name = 'idx_jobs_terminal'"
        ).fetchone()[0]
    with open(run.database, "r+b") as stream:
        stream.seek((root - 1) * page_size)
        stream.write(b"\xff" * page_size)
    run.stops("The backup was not made")
    assert list(run.backups.iterdir()) == []


def test_it_never_overwrites_a_file_with_the_list(run: _Run) -> None:
    run.list_path = run.database
    before = run.database.read_bytes()
    with pytest.raises(compact.CompactionStopped, match="already exists"):
        run.dry_run()
    assert run.database.read_bytes() == before


def test_another_kind_of_database_is_refused(run: _Run, tmp_path: Path) -> None:
    run.database = tmp_path / "missing.sqlite3"
    with pytest.raises(compact.CompactionStopped, match="There is no file"):
        run.dry_run()
    assert not run.database.exists()
    _sql(run.database, ("CREATE TABLE jobs (job_id TEXT)", ()))
    with pytest.raises(compact.CompactionStopped, match="not a current StableNew job database"):
        run.dry_run()


# --- what stops it after the copy was changed -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("damage", "reason"),
    [
        ("UPDATE jobs SET progress = 0.5 WHERE job_id = 'plain'", "plain differs"),
        ("UPDATE jobs SET updated_at = 'x' WHERE job_id = 'old-1'", "old-1 differs"),
        ("UPDATE jobs SET result_json = '{}' WHERE job_id = 'old-1'", "not read back exactly"),
        ("UPDATE jobs SET rowid = 999 WHERE job_id = 'plain'", "differs"),
        ("DELETE FROM jobs WHERE job_id = 'queued'", "same number of jobs"),
        ("UPDATE result_blocks SET block_json = '{}'", "cannot be read back|not identical"),
        ("DELETE FROM experiment_snapshots", "experiment_snapshots is not identical"),
        ("INSERT INTO repository_metadata VALUES ('a', 'b')", "expected number of rows"),
        ("DROP INDEX idx_jobs_terminal", "same tables and indexes"),
    ],
)
def test_any_difference_in_the_new_file_stops_the_swap(
    run: _Run, monkeypatch: pytest.MonkeyPatch, damage: str, reason: str
) -> None:
    real = compact._rewrite_copy

    def rewrite_then_damage(copy: Path, *args: Any) -> int:
        added = real(copy, *args)
        _sql(copy, (damage, ()))
        return added

    monkeypatch.setattr(compact, "_rewrite_copy", rewrite_then_damage)
    run.dry_run()
    run.stops(reason)
    assert len(list(run.backups.iterdir())) == 1


def _after_check(monkeypatch: pytest.MonkeyPatch, action: Callable[[], None]) -> None:
    real = compact._check_new_file

    def check_then(*args: Any) -> None:
        real(*args)
        action()

    monkeypatch.setattr(compact, "_check_new_file", check_then)


def test_a_write_to_the_live_database_during_the_run_stops_the_swap(
    run: _Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    change = ("UPDATE jobs SET progress = 0.25 WHERE job_id = 'plain'", ())
    _after_check(monkeypatch, lambda: _sql(run.database, change))
    run.dry_run()
    with pytest.raises(compact.CompactionStopped, match="changed during the run"):
        run.apply()
    assert {row[1]: row[12] for row in _dump(run.database)["jobs"]}["plain"] == 0.25
    assert _text(run.database, "old-1") == _canonical(_full_result())


def test_a_failed_swap_leaves_the_live_database(run: _Run, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: Any) -> None:
        raise PermissionError("the file is open")

    run.dry_run()
    _after_check(monkeypatch, lambda: monkeypatch.setattr(compact.os, "replace", refuse))
    run.stops("the file is open")


def test_jobs_still_in_the_write_ahead_log_are_kept(run: _Run, tmp_path: Path) -> None:
    """StableNew was killed: the last job is only in ``-wal``, which must not outlive the swap."""

    crashed = tmp_path / "crashed" / "jobs.sqlite3"
    crashed.parent.mkdir()
    with closing(sqlite3.connect(run.database)) as connection:
        connection.execute("PRAGMA wal_autocheckpoint = 0")
        with connection:
            connection.execute("UPDATE jobs SET progress = 0.75 WHERE job_id = 'plain'")
        for suffix in ("", "-wal"):
            shutil.copyfile(f"{run.database}{suffix}", f"{crashed}{suffix}")
    assert Path(f"{crashed}-wal").stat().st_size > 0
    run.database = crashed

    run.dry_run()
    run.apply()

    assert [path.name for path in crashed.parent.iterdir()] == ["jobs.sqlite3"]
    assert {row[1]: row[12] for row in _dump(crashed)["jobs"]}["plain"] == 0.75


# --- going back, and the command line ------------------------------------------------------------------------------------


def test_the_backup_restores_the_database_as_it_was(run: _Run) -> None:
    rows = _dump(run.database)
    run.dry_run()
    applied = run.apply()
    commands = compact.restore_commands(run.database, applied.backup)
    assert [line.strip() for line in run.lines[-len(commands) :]] == commands

    if sys.platform == "win32":
        script = "$ErrorActionPreference = 'Stop'; " + "; ".join(commands)
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            check=True,
            timeout=120,
        )
        assert Path(f"{run.database}.set-aside").is_file()
    else:
        shutil.copyfile(applied.backup, run.database)

    assert _dump(run.database) == rows
    with JobRepository(run.database) as repository:
        assert repository.get_job("old-1").result == _full_result()  # type: ignore[union-attr]


def test_the_command_line_needs_the_code_to_apply(
    run: _Run, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("dry_run", "apply"):
        real = getattr(compact, name)
        monkeypatch.setattr(compact, name, functools.partial(real, port=run.port))
    paths = ["--database", str(run.database), "--list", str(run.list_path)]
    paths += ["--backup-dir", str(run.backups)]
    for wrong in (["--apply"], ["--code", "0" * 64]):
        with pytest.raises(SystemExit):
            cli.main([*paths, *wrong])

    assert cli.main(paths) == 0
    code = capsys.readouterr().out.split("Code: ")[1].split()[0]
    assert cli.main([*paths, "--apply", "--code", "0" * 64]) == 1
    assert "STOPPED: The code does not belong" in capsys.readouterr().err
    assert cli.main([*paths, "--apply", "--code", code]) == 0
    assert "Done. The compacted job database is in place." in capsys.readouterr().out
