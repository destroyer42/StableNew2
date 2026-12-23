from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tools import fault_drill_check as drill

pytestmark = pytest.mark.tool_nightly

ROOT = Path(__file__).resolve().parents[2]
START = drill.parse_time("2026-12-14T09:00:00+00:00")


def _log(folder: Path, *messages: str, name: str = "stablenew.log.jsonl", offset: int = 0) -> None:
    lines = [
        json.dumps({"ts": (START + timedelta(seconds=offset + i)).isoformat(), "message": text})
        for i, text in enumerate(messages)
    ]
    (folder / name).write_text("\n".join([*lines, "not json", ""]), encoding="utf-8")


def _database(path: Path, *statements: str) -> Path:
    connection = sqlite3.connect(path)
    with connection:
        for statement in statements:
            connection.execute(statement)
    connection.close()
    return path


def _jobs(
    path: Path, status: str = "failed", updated: datetime = START, metadata: str = "{}"
) -> Path:
    envelope = json.dumps({"error_type": drill.INTERRUPTED})
    stamp = updated.astimezone(UTC).replace(tzinfo=None).isoformat()
    return _database(
        path,
        "CREATE TABLE jobs (job_id TEXT, status TEXT, updated_at TEXT, error_envelope TEXT, "
        "execution_metadata TEXT)",
        f"INSERT INTO jobs VALUES ('j1', '{status}', '{stamp}', '{envelope}', '{metadata}')",
    )


@pytest.mark.parametrize(
    ("status", "age", "expected"),
    [("failed", 1, "PASS"), ("queued", 1, "FAIL"), ("failed", -3600, "FAIL")],
)
def test_app_killed(tmp_path: Path, status: str, age: int, expected: str) -> None:
    copy = _jobs(tmp_path / "jobs.sqlite3", status, START + timedelta(seconds=age))
    assert drill.check_app_killed(START, copy).status == expected


def test_app_killed_accepts_a_job_that_was_put_back(tmp_path: Path) -> None:
    path = tmp_path / "jobs.sqlite3"
    copy = _jobs(path, "queued", metadata=json.dumps({"interrupt": {"interruptions": 1}}))
    with sqlite3.connect(copy) as connection:
        connection.execute("UPDATE jobs SET error_envelope = NULL")
    connection.close()
    result = drill.check_app_killed(START, copy)
    assert (result.status, result.detail) == (
        "PASS",
        "0 job(s) failed as interrupted, 1 put back",
    )


@pytest.mark.parametrize(
    ("messages", "expected"),
    [
        ((drill.OUTAGE_CONFIRMED, drill.HOLD_RELEASED), "PASS"),
        ((drill.OUTAGE_CONFIRMED,), "FAIL"),
        ((drill.HOLD_RELEASED,), "FAIL"),
    ],
)
def test_backend_stopped(tmp_path: Path, messages: tuple[str, ...], expected: str) -> None:
    _log(tmp_path, *messages)
    assert drill.check_backend_stopped(START, drill.read_log(tmp_path)).status == expected


@pytest.mark.parametrize(
    ("messages", "expected"),
    [
        ((drill.SHUTDOWN_COMPLETE,), "PASS"),
        (
            (f"{drill.SHUTDOWN_RESULT}INCOMPLETE", drill.CLOSING_REPOSITORY, drill.HARD_EXIT),
            "PASS",
        ),
        ((drill.WATCHDOG_DEADLINE, drill.NOT_CLOSED), "FAIL"),
        ((drill.WATCHDOG_DEADLINE, drill.SHUTDOWN_COMPLETE.replace("COMPLETE", "IN")), "FAIL"),
        ((f"{drill.SHUTDOWN_RESULT}INCOMPLETE",), "LOOK"),
        ((), "FAIL"),
    ],
)
def test_close_hung(tmp_path: Path, messages: tuple[str, ...], expected: str) -> None:
    _log(tmp_path, *messages)
    assert drill.check_close_hung(START, drill.read_log(tmp_path)).status == expected


def test_rotated_logs_are_read_in_time_order_and_old_lines_do_not_count(tmp_path: Path) -> None:
    _log(tmp_path, drill.OUTAGE_CONFIRMED, name="stablenew.log.jsonl.1")
    _log(tmp_path, drill.HOLD_RELEASED, offset=10)
    records = drill.read_log(tmp_path)
    assert drill.check_backend_stopped(START, records).status == "PASS"
    assert drill.check_backend_stopped(START + timedelta(hours=1), records).status == "FAIL"


def test_restore(tmp_path: Path) -> None:
    good = _database(
        tmp_path / "restored.sqlite3",
        "CREATE TABLE jobs (job_id TEXT)",
        "INSERT INTO jobs VALUES ('j1')",
    )
    damaged = tmp_path / "damaged.sqlite3"
    damaged.write_bytes(b"not a database" * 100)
    before = sorted(path.name for path in tmp_path.iterdir())
    assert drill.check_restore(good, damaged).status == "PASS"
    assert drill.check_restore(good, good).status == "FAIL"
    assert sorted(path.name for path in tmp_path.iterdir()) == before


@pytest.mark.parametrize(("pulled", "expected"), [(60, "PASS"), (-60, "FAIL")])
def test_network_cut(tmp_path: Path, pulled: int, expected: str) -> None:
    _log(tmp_path, drill.SYNC_OFFLINE)
    stamp = (START + timedelta(seconds=pulled)).astimezone(UTC).isoformat()
    ledger = _database(
        tmp_path / "ledger.sqlite3",
        "CREATE TABLE meta (key TEXT, value TEXT)",
        f"INSERT INTO meta VALUES ('last_pull_at', '{stamp}')",
    )
    records = drill.read_log(tmp_path)
    assert drill.check_network_cut(START, records, ledger).status == expected


def test_main_skips_what_was_not_run_and_fails_a_half_given_drill(tmp_path: Path, capsys) -> None:
    assert drill.main(["--logs", str(tmp_path)]) == 0
    assert capsys.readouterr().out.count("SKIP") == 5
    assert drill.main(["--logs", str(tmp_path), "--app-killed", "2026-12-14T09:00"]) == 1
    assert "FAIL app-killed" in capsys.readouterr().out


def test_missing_evidence_file_is_a_failure(tmp_path: Path, capsys) -> None:
    args = ["--logs", str(tmp_path), "--restored", str(tmp_path / "no"), "--damaged", "no"]
    assert drill.main(args) == 1
    assert "FAIL db-restore" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("source", "texts"),
    [
        ("src/queue/job_history_store.py", [drill.INTERRUPTED]),
        (
            "src/controller/webui_outage_coordinator.py",
            ["WEBUI_OUTAGE | {event}", '"outage_confirmed"', '"hold_released"'],
        ),
        (
            "src/controller/app_controller_services/shutdown_coordinator.py",
            [
                '"[shutdown] result=%s %s"',
                drill.WATCHDOG_DEADLINE,
                drill.CLOSING_REPOSITORY,
                drill.HARD_EXIT,
                drill.NOT_CLOSED,
            ],
        ),
        (
            "src/app/review_gateway_sync.py",
            ['"Review gateway sync paused: %s"', '"offline"', '"last_pull_at"'],
        ),
    ],
)
def test_the_quoted_text_is_still_what_the_application_writes(
    source: str, texts: list[str]
) -> None:
    code = (ROOT / source).read_text(encoding="utf-8")
    for text in texts:
        assert text in code
