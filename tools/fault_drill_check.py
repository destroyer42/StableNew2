#!/usr/bin/env python3
"""Read what the fault drills left behind and print pass or fail, one line per drill (AUDIT-20A).

The drills are ``docs/runbooks/fault_drills.md``. Nothing here writes: logs are read as text and every database is a
copy opened read-only and immutable. A drill whose start time or evidence path is not given is reported as SKIP.

    python tools/fault_drill_check.py --logs <log folder> [--app-killed TIME --jobs-copy FILE]
        [--backend-stopped TIME] [--close-hung TIME] [--restored FILE --damaged FILE]
        [--network-cut TIME --ledger-copy FILE]

TIME is when the drill started, local time unless it carries an offset (``2026-12-14T09:05:00``). Exit code 1 means a
drill failed or needs a look.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

LOG_PATTERN = "stablenew.log.jsonl*"

# The text the application writes. tests/tools/test_fault_drill_check.py checks each against its source.
INTERRUPTED = "INTERRUPTED_RESTART_ACTION_REQUIRED"  # src/queue/job_history_store.py
OUTAGE_CONFIRMED = "WEBUI_OUTAGE | outage_confirmed"  # src/controller/webui_outage_coordinator.py
HOLD_RELEASED = "WEBUI_OUTAGE | hold_released"
SHUTDOWN_COMPLETE = "[shutdown] result=COMPLETE"  # shutdown_coordinator.py
SHUTDOWN_RESULT = "[shutdown] result="
WATCHDOG_DEADLINE = "[shutdown] Watchdog deadline after"
CLOSING_REPOSITORY = "[shutdown] Closing the job repository before the forced exit"
HARD_EXIT = "Hard exit forced due to shutdown hang."
NOT_CLOSED = "[shutdown] Job repository NOT closed before the forced exit"
SYNC_OFFLINE = "Review gateway sync paused: offline"  # src/app/review_gateway_sync.py


class Result(NamedTuple):
    drill: str
    status: str  # PASS, FAIL, LOOK or SKIP
    detail: str


class Record(NamedTuple):
    at: datetime
    message: str


def parse_time(text: str) -> datetime:
    """Aware; a time without an offset is local."""

    return datetime.fromisoformat(text).astimezone()


def read_log(folder: Path) -> list[Record]:
    """Every record of the JSONL log and its rotated files, oldest first. Unreadable lines are skipped."""

    records = []
    for path in folder.glob(LOG_PATTERN):
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                    records.append(Record(parse_time(row["ts"]), str(row["message"])))
                except (ValueError, KeyError, TypeError):
                    continue
    return sorted(records, key=lambda record: record.at)


def _since(records: Sequence[Record], start: datetime) -> Iterator[Record]:
    return (record for record in records if record.at >= start)


def _query_copy(path: Path, sql: str) -> list[tuple]:
    """Rows from a database copy. ``immutable`` so that SQLite creates no file beside it."""

    if not path.is_file():
        raise ValueError(f"{path.name} is not there")
    wal = path.with_name(path.name + "-wal")
    if wal.is_file() and wal.stat().st_size:
        raise ValueError(f"{wal.name} is not empty: close StableNew, then copy the database again")
    connection = sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro&immutable=1", uri=True)
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


def check_app_killed(start: datetime, jobs_copy: Path) -> Result:
    name = "app-killed"
    rows = _query_copy(
        jobs_copy,
        "SELECT job_id, status, updated_at, error_envelope, execution_metadata FROM jobs",
    )
    found = []
    put_back = 0
    for job_id, status, updated_at, envelope, metadata in rows:
        try:
            failed = json.loads(envelope or "{}").get("error_type") == INTERRUPTED
            marks = json.loads(metadata or "{}").get("interrupt") or {}
            if not failed and not marks.get("interruptions"):
                continue
            # The repository writes naive UTC.
            updated = datetime.fromisoformat(updated_at).replace(tzinfo=UTC)
        except (ValueError, TypeError, AttributeError):
            continue
        if updated >= start and not failed:
            put_back += 1
        elif updated >= start:
            found.append((job_id, status))
    if not found and not put_back:
        return Result(
            name, "FAIL", f"no job was put back or recorded as {INTERRUPTED} after the start time"
        )
    wrong = [job_id for job_id, status in found if status != "failed"]
    if wrong:
        return Result(name, "FAIL", f"interrupted but not left failed: {', '.join(wrong)}")
    return Result(name, "PASS", f"{len(found)} job(s) failed as interrupted, {put_back} put back")


def check_backend_stopped(start: datetime, records: Sequence[Record]) -> Result:
    name = "backend-stopped"
    confirmed = False
    for record in _since(records, start):
        if OUTAGE_CONFIRMED in record.message:
            confirmed = True
        elif confirmed and HOLD_RELEASED in record.message:
            return Result(name, "PASS", "outage confirmed, queue held, hold released")
    if confirmed:
        return Result(name, "FAIL", "outage confirmed but the hold was never released")
    return Result(name, "FAIL", "no confirmed outage in the log after the start time")


def check_close_hung(start: datetime, records: Sequence[Record]) -> Result:
    """The first close after ``start`` only; a later, normal close must not stand in for it."""

    name = "close-hung"
    closing_logged = watchdog = incomplete = False
    for record in _since(records, start):
        message = record.message
        if NOT_CLOSED in message:
            return Result(
                name, "FAIL", "the job database was not closed before the process was ended"
            )
        if SHUTDOWN_COMPLETE in message:
            return Result(name, "PASS", "the close completed inside its budget")
        if HARD_EXIT in message:
            if closing_logged:
                return Result(
                    name, "PASS", "watchdog closed the job database, then ended the process"
                )
            return Result(name, "FAIL", "process ended without the job database close being logged")
        closing_logged = closing_logged or CLOSING_REPOSITORY in message
        watchdog = watchdog or WATCHDOG_DEADLINE in message
        incomplete = incomplete or SHUTDOWN_RESULT in message
    if watchdog:
        return Result(name, "FAIL", "the watchdog deadline passed and the process was not ended")
    if incomplete:
        return Result(name, "LOOK", "close was incomplete with no forced exit: is python.exe gone?")
    return Result(name, "FAIL", "no shutdown in the log after the start time")


def check_restore(restored: Path, damaged: Path) -> Result:
    name = "db-restore"
    check = _query_copy(restored, "PRAGMA quick_check(10)")
    if [str(row[0]) for row in check] != ["ok"]:
        return Result(name, "FAIL", f"the restored copy fails its check: {check[0][0]}")
    jobs = _query_copy(restored, "SELECT COUNT(*) FROM jobs")[0][0]
    try:
        bad = [str(row[0]) for row in _query_copy(damaged, "PRAGMA quick_check(10)")]
    except sqlite3.DatabaseError as exc:
        bad = [str(exc)]
    if bad == ["ok"]:
        return Result(name, "FAIL", "the damaged copy passed the check: damage was not detected")
    return Result(
        name, "PASS", f"restored copy is ok with {jobs} job(s); damaged copy was detected"
    )


def check_network_cut(start: datetime, records: Sequence[Record], ledger_copy: Path) -> Result:
    name = "network-cut"
    offline = next((r.at for r in _since(records, start) if SYNC_OFFLINE in r.message), None)
    if offline is None:
        return Result(name, "FAIL", "the sync never reported the gateway unreachable")
    rows = _query_copy(ledger_copy, "SELECT value FROM meta WHERE key = 'last_pull_at'")
    if not rows or parse_time(rows[0][0]) <= offline:
        return Result(name, "FAIL", "no successful pull after the cut: the sync did not recover")
    return Result(name, "PASS", "sync paused while offline and pulled again afterwards")


def run(args: argparse.Namespace) -> list[Result]:
    records = read_log(args.logs)
    drills = (
        ("app-killed", (args.app_killed, args.jobs_copy), check_app_killed),
        ("backend-stopped", (args.backend_stopped,), lambda t: check_backend_stopped(t, records)),
        ("close-hung", (args.close_hung,), lambda t: check_close_hung(t, records)),
        ("db-restore", (args.restored, args.damaged), check_restore),
        (
            "network-cut",
            (args.network_cut, args.ledger_copy),
            lambda t, ledger: check_network_cut(t, records, ledger),
        ),
    )
    results = []
    for name, inputs, check in drills:
        if all(value is None for value in inputs):
            results.append(Result(name, "SKIP", "not run"))
        elif any(value is None for value in inputs):
            results.append(Result(name, "FAIL", "one of its two arguments is missing"))
        else:
            try:
                results.append(check(*inputs))
            except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
                results.append(Result(name, "FAIL", f"evidence could not be read: {exc}"))
    return results


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the evidence of the fault drills.")
    parser.add_argument("--logs", type=Path, required=True, help="folder with stablenew.log.jsonl")
    parser.add_argument("--app-killed", type=parse_time)
    parser.add_argument("--jobs-copy", type=Path)
    parser.add_argument("--backend-stopped", type=parse_time)
    parser.add_argument("--close-hung", type=parse_time)
    parser.add_argument("--restored", type=Path)
    parser.add_argument("--damaged", type=Path)
    parser.add_argument("--network-cut", type=parse_time)
    parser.add_argument("--ledger-copy", type=Path)
    args = parser.parse_args(argv)
    results = run(args)
    for result in results:
        print(f"{result.status:4} {result.drill}: {result.detail}")
    return 1 if any(result.status in {"FAIL", "LOOK"} for result in results) else 0


if __name__ == "__main__":
    sys.exit(main())
