"""BACKUP-C-ONLY-NOTICE: a notice after 48 hours without a second-drive copy; cleared when one lands. Temp folders only."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src.app import backup_notice
from src.app import review_gateway_protocol as protocol
from src.queue.job_database_backup import backup_folder, c_only_notice

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
_DRIVE_OR_PATH = re.compile(r"[A-Za-z]:|[/\\]")


def _names_no_path(text: str, off: Path) -> None:
    assert not _DRIVE_OR_PATH.search(text), text
    assert str(off.parent) not in text and str(off) not in text


def _copy(folder: Path, made: datetime) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"jobs-{made:%Y%m%dT%H%M%SZ}.sqlite3").write_bytes(b"x")


@pytest.fixture
def rig(tmp_path: Path):
    database = tmp_path / "state" / "jobs.sqlite3"
    database.parent.mkdir()
    database.write_bytes(b"x")
    return database, tmp_path / "D" / "daily"


def test_a_fresh_second_drive_copy_gives_no_notice(rig) -> None:
    database, off = rig
    _copy(backup_folder(database), NOW - timedelta(hours=1))
    _copy(off, NOW - timedelta(hours=47))
    assert c_only_notice(database, off, NOW) is None


def test_c_only_for_49_hours_gives_a_notice_and_a_new_copy_clears_it(rig) -> None:
    database, off = rig
    _copy(off, NOW - timedelta(hours=49))
    _copy(backup_folder(database), NOW - timedelta(hours=1))
    text = c_only_notice(database, off, NOW)
    assert text and "main drive only" in text and "49 hours" in text
    _names_no_path(text, off)
    _copy(off, NOW)
    assert c_only_notice(database, off, NOW) is None


def test_never_on_the_second_drive_warns_after_two_daily_copies(rig) -> None:
    database, off = rig  # off does not exist: D: missing
    assert c_only_notice(database, off, NOW) is None  # no backup at all
    _copy(backup_folder(database), NOW - timedelta(hours=2))
    assert c_only_notice(database, off, NOW) is None  # the first day
    _copy(backup_folder(database), NOW - timedelta(hours=26))
    never = c_only_notice(database, off, NOW)
    assert never
    _names_no_path(never, off)
    assert c_only_notice(database, None, NOW) is None  # no second drive configured


def test_the_phone_status_carries_the_notice_and_the_contract_allows_it() -> None:
    from tests.app.test_live_update_remote import validate_def

    body = protocol.pc_status(queue_state="idle", queued=0, remote_update_enabled=False)
    validate_def(body, "pc_status")
    validate_def({**body, "notices": ["Backup is on C: only."]}, "pc_status")
    with pytest.raises(Exception):  # noqa: B017 - the schema's own error type
        validate_def({**body, "notices": ["a", "b", "c", "d"]}, "pc_status")


def test_the_holder_sets_and_clears() -> None:
    backup_notice.set_notice("x")
    assert backup_notice.current_notice() == "x"
    backup_notice.set_notice(None)
    assert backup_notice.current_notice() is None
