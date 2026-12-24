"""OUTPUT-AND-BACKUP-GAPS: off-PC copies are tried again and a failure is shown; a filling output drive warns."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from src.app import backup_notice
from src.app import job_database_care as care
from src.app.off_pc_copy import OFF_PC_DATABASE_FOLDER_NAME
from src.app.storage_notices import OffPcNotice, check_output_drive
from src.app.user_data_backup import OFF_PC_FOLDER_NAME
from src.queue.job_database_backup import back_up, check_database, verified_backups
from src.utils import disk_floor
from tests.app.test_job_database_care import (
    Root,
    _damage,
    _database,
    inline_threads,  # noqa: F401 - autouse fixture: inline worker, no real second drive, no notices
)
from tests.app.test_user_data_backup import (
    _photos,
    _share,
    no_acl_change,  # noqa: F401 - autouse fixture: no icacls
)

GIB = disk_floor.GIB


class Care:
    """The scheduled care of one temporary database, with a clock the test moves."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **options) -> None:
        self.now = 1_000_000.0
        self.running: list[str] = []
        self.checks: list[bool | None] = []
        self.root, self.warnings, self.log = Root(), [], []
        monkeypatch.setattr(
            care,
            "time",
            SimpleNamespace(monotonic=lambda: self.now, perf_counter=lambda: self.now),
        )
        monkeypatch.setattr(care, "check_database", self._check)
        self.database = tmp_path / "jobs.sqlite3"
        queue = SimpleNamespace(
            repository=SimpleNamespace(path=self.database),
            list_jobs=lambda _status: list(self.running),
        )
        app = SimpleNamespace(
            job_service=SimpleNamespace(job_queue=queue), _append_log=self.log.append
        )
        care.schedule_job_database_care(self.root, app, warn=self._warn, **options)

    def _check(self, path: Path, **kwargs):
        result = check_database(path, **kwargs)
        self.checks.append(result.ok)
        return result

    def _warn(self, title: str, _text: str) -> None:
        self.warnings.append(title)

    def tick(self) -> str:
        """Run the next tick and every poll it leads to; returns what the app log got."""

        before = len(self.log)
        self.root.run_next()
        while polls := [item for item in self.root.scheduled if item[0] == care.POLL_MS]:
            self.root.scheduled.remove(polls[0])
            polls[0][1]()
        return "\n".join(self.log[before:])


def _off_pc_notice() -> str | None:
    return backup_notice.current_notice(backup_notice.OFF_PC)


def test_after_a_failed_check_the_off_pc_copies_are_tried_again(tmp_path, monkeypatch) -> None:
    healthy = _database(tmp_path).read_bytes()
    _damage(tmp_path / "jobs.sqlite3")
    share = tmp_path / "share"  # not there yet
    sources = _photos(tmp_path)
    app = Care(tmp_path, monkeypatch, user_data=lambda: sources, off_pc=lambda: str(share))

    app.tick()
    assert app.warnings == [care.CHECK_FAILED_TITLE]
    assert "the folder cannot be reached" in (_off_pc_notice() or "")

    _share(tmp_path)
    assert "User data also copied off this PC" in app.tick()  # the next half hour, same run
    assert len(list((share / OFF_PC_FOLDER_NAME).iterdir())) == 1
    assert not (share / OFF_PC_DATABASE_FOLDER_NAME).exists()  # nothing verified to copy
    assert "job database: no verified backup yet" in (_off_pc_notice() or "")
    assert "user data" not in (_off_pc_notice() or "")

    app.database.write_bytes(healthy)
    app.tick()
    assert app.checks == [False]  # the whole file is not read every half hour

    app.now += care.RETRY_AFTER_FAILURE_SECONDS
    app.running = ["job-1"]
    app.tick()
    assert app.checks == [False]  # nor beside a job

    app.running = []
    text = app.tick()
    assert app.checks == [False, True]
    assert "passed its check now" in text and "Job database also copied off this PC" in text
    [copy] = (share / OFF_PC_DATABASE_FOLDER_NAME).iterdir()
    assert check_database(copy).ok is True
    assert _off_pc_notice() is None
    assert app.warnings == [care.CHECK_FAILED_TITLE]


def test_a_database_that_keeps_failing_is_never_copied_and_warns_once(
    tmp_path, monkeypatch
) -> None:
    database = _database(tmp_path)
    good = back_up(database, job_running=lambda: False)
    _damage(database)
    share = _share(tmp_path)
    app = Care(tmp_path, monkeypatch, off_pc=lambda: str(share))

    for _ in range(3):
        app.tick()
        app.now += care.RETRY_AFTER_FAILURE_SECONDS

    assert app.checks == [False, False, False]
    assert app.warnings == [care.CHECK_FAILED_TITLE]
    assert [item.path for item in verified_backups(database)] == [good.path]
    [copy] = (share / OFF_PC_DATABASE_FOLDER_NAME).iterdir()
    assert copy.read_bytes() == good.path.read_bytes()  # the older verified one
    assert "job database: the database failed its check" in (_off_pc_notice() or "")


def test_the_off_pc_copy_starts_before_a_warning_nobody_closes(tmp_path, monkeypatch) -> None:
    _damage(_database(tmp_path))
    share = _share(tmp_path)
    started: list[bool] = []
    app = Care(tmp_path, monkeypatch, off_pc=lambda: started.append(True) or str(share))
    monkeypatch.setattr(app, "warnings", SimpleNamespace(append=lambda _t: started.append(False)))

    app.tick()

    assert started == [True, False]


def test_another_folder_is_tried_at_once(tmp_path, monkeypatch) -> None:
    _database(tmp_path)
    chosen = ["not-a-full-path"]
    app = Care(tmp_path, monkeypatch, off_pc=lambda: chosen[0])

    app.tick()
    assert "copying failed" in (_off_pc_notice() or "")
    chosen[0] = str(_share(tmp_path))
    app.tick()

    assert _off_pc_notice() is None
    assert len(list((tmp_path / "share" / OFF_PC_DATABASE_FOLDER_NAME).iterdir())) == 1


def test_no_folder_set_is_not_a_failure(tmp_path, monkeypatch) -> None:
    _database(tmp_path)
    chosen = [str(tmp_path / "unplugged")]
    app = Care(tmp_path, monkeypatch, off_pc=lambda: chosen[0])

    app.tick()
    text = _off_pc_notice()
    assert text and str(tmp_path) not in text and "unplugged" not in text
    chosen[0] = ""
    app.tick()

    assert _off_pc_notice() is None


def test_each_part_clears_only_itself_and_routine_outcomes_change_nothing() -> None:
    notice = OffPcNotice()
    for status in ("busy", "waiting", "cancelled", "recent", "made"):
        notice.note("user data", status)
        assert _off_pc_notice() is None
    for part in ("user data", "Motion Library", "job database"):
        notice.note(part, "failed")
    assert len(_off_pc_notice() or "") <= 300  # the phone contract's limit
    notice.note("user data", "busy")
    assert "user data" in (_off_pc_notice() or "")
    notice.note("user data", "made")
    notice.note("Motion Library", "recent")
    assert "user data" not in (_off_pc_notice() or "")
    assert "job database: copying failed" in (_off_pc_notice() or "")
    notice.note("job database", "recent", source_damaged=True)
    assert "failed its check" in (_off_pc_notice() or "")
    notice.note("job database", "recent")
    assert _off_pc_notice() is None


def test_a_filling_output_drive_warns_once_and_clears(tmp_path, monkeypatch) -> None:
    _database(tmp_path)
    free = [99]
    monkeypatch.setattr(disk_floor, "_free_bytes", lambda _folder: free[0] * GIB)
    app = Care(tmp_path, monkeypatch, output_dir=lambda: str(tmp_path / "output"))

    assert "filling up: 99.0 GB free" in app.tick()
    assert app.warnings == [care.OUTPUT_LOW_TITLE]
    assert backup_notice.current_notices() == [
        backup_notice.current_notice(backup_notice.OUTPUT_DRIVE)
    ]
    assert str(tmp_path) not in backup_notice.current_notices()[0]

    free[0] = 90
    assert "filling up" not in app.tick()
    assert "90.0 GB free" in backup_notice.current_notices()[0]  # the phone has today's number

    free[0] = 105
    assert "enough free space again" in app.tick()
    assert backup_notice.current_notices() == []
    assert app.warnings == [care.OUTPUT_LOW_TITLE]


def test_an_unreadable_output_drive_leaves_the_warning_as_it_was(tmp_path, monkeypatch) -> None:
    def gone(_folder: Path) -> int:
        raise OSError("gone")

    backup_notice.set_notice("low", backup_notice.OUTPUT_DRIVE)
    monkeypatch.setattr(disk_floor, "_free_bytes", gone)

    assert check_output_drive(str(tmp_path)) is None
    assert backup_notice.current_notice(backup_notice.OUTPUT_DRIVE) == "low"


def test_an_unknown_subject_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown notice subject"):
        backup_notice.set_notice("x", "typo")
