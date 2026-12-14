"""Store the repeated records of old job results once, then compact the job database (AUDIT-21C, offline only).

The owner runs this through ``tools/compact_job_database.py`` with StableNew closed; the application never calls it. The
approved design is ``docs/roadmap/research/job_database_trim.md``, option B plus compacting. It deletes no job and
touches only ``jobs.result_json`` of finished jobs, plus the bodies it adds to ``result_blocks``.

``dry_run`` writes the list of jobs whose result would change and returns the list's SHA-256. ``apply`` acts on exactly
that list: it backs the database up, changes a second copy, compacts that into a new file, compares the new file with
the live one row by row, and only then swaps it in. A stop anywhere before the swap leaves the jobs as they were.

The stored format is the one new jobs already use (``result_blocks``), so every reader handles the rewritten rows.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import shutil
import sqlite3
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import zip_longest
from pathlib import Path
from typing import Any, Final

from src.queue.job_database_backup import backup_folder, copy_and_check
from src.queue.job_repository import REPOSITORY_SCHEMA_VERSION
from src.queue.result_blocks import canonical_json, externalize, restore
from src.utils.instance_guard import DEFAULT_PORT
from src.utils.single_instance import SingleInstanceLock

#: Only these are rewritten; a queued or running job is never touched.
FINISHED: Final = ("completed", "failed", "cancelled")
LIST_COLUMNS: Final = ("job_id", "result_sha256", "bytes_before", "bytes_after")
#: The backup, the second copy, its journal and the new file could each be as large as the database.
FREE_SPACE_FACTOR: Final = 4
WORK_PREFIX: Final = "job-database-compact-"
#: What a stored body costs beside its text: its hash twice (row and index), its date and the record headers.
_BLOCK_OVERHEAD: Final = 180
_PROGRESS_EVERY: Final = 5000

Say = Callable[[str], None]
Lookup = Callable[[str], str | None]


class CompactionStopped(Exception):
    """The run stopped before the swap: the live database still holds the jobs it held before."""


class _LeaveAsIs(Exception):
    """This row cannot be rewritten so that it reads back exactly equal."""


@dataclass(frozen=True)
class _Rewrite:
    text: str
    bodies: dict[str, str]


@dataclass(frozen=True)
class DryRun:
    code: str
    jobs: int
    bytes_freed: int
    left_as_is: dict[str, str]


@dataclass(frozen=True)
class Applied:
    backup: Path
    bytes_before: int
    bytes_after: int


# --- one row ---------------------------------------------------------------------------------------------------------


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _block_lookup(connection: sqlite3.Connection) -> Lookup:
    def lookup(digest: str) -> str | None:
        row = connection.execute(
            "SELECT block_json FROM result_blocks WHERE sha256 = ?", (digest,)
        ).fetchone()
        return None if row is None else str(row[0])

    return lookup


def _read_back(text: str, lookup: Lookup) -> str:
    """The whole result as the application reads it, as text that also keeps key order and number types."""

    problems: list[str] = []
    result = restore(
        json.loads(text), lookup, lambda digest, why: problems.append(f"{digest[:12]} {why}")
    )
    if problems:
        raise _LeaveAsIs(f"a record it refers to {problems[0].split(' ', 1)[1]}")
    return json.dumps(result)


def _rewrite(text: Any, lookup: Lookup) -> _Rewrite | None:
    """The row with every embedded record stored once, or ``None`` when it embeds none."""

    if not isinstance(text, str):
        raise _LeaveAsIs("its result is not stored as text")
    try:
        result = json.loads(text)
    except ValueError:
        raise _LeaveAsIs("its result is not readable JSON") from None
    compact, bodies = externalize(result)
    if not bodies:
        return None
    rewritten = canonical_json(compact)

    def stored_or_new(digest: str) -> str | None:
        stored = lookup(digest)  # first, because an existing body is never replaced
        return bodies.get(digest) if stored is None else stored

    if _read_back(rewritten, stored_or_new) != _read_back(text, lookup):
        raise _LeaveAsIs("it would not read back exactly equal")
    return _Rewrite(rewritten, bodies)


# --- refusing to run ---------------------------------------------------------------------------------------------------


def _open(path: Path, mode: str) -> closing[sqlite3.Connection]:
    uri = f"{path.absolute().as_uri()}?mode={mode}"
    return closing(sqlite3.connect(uri, uri=True, timeout=0, isolation_level=None))


@contextmanager
def _stablenew_closed(port: int) -> Iterator[None]:
    """Hold the application's one-copy lock, so StableNew is not running and cannot start meanwhile."""

    lock = SingleInstanceLock(port=port, os_lock=True)  # whatever the skip-guard variable says
    if SingleInstanceLock.is_gui_running(port=port) or not lock.acquire():
        raise CompactionStopped("StableNew is running. Close it, then run this again.")
    try:
        yield
    finally:
        lock.release()


def _beside(database: Path, suffix: str) -> Path:
    return database.with_name(database.name + suffix)


def _size(database: Path) -> int:
    wal = _beside(database, "-wal")
    return database.stat().st_size + (wal.stat().st_size if wal.exists() else 0)


def _require_job_database(database: Path) -> Path:
    if not database.is_file():
        raise CompactionStopped(f"There is no file {database}")
    database = (
        database.resolve()
    )  # a link is followed, so the swap replaces the file and not the link
    with _open(database, "ro") as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
        if not {"jobs", "result_blocks", "repository_metadata"} <= tables:
            raise CompactionStopped(
                f"{database} is not a current StableNew job database. If it is yours from an older version, start and "
                "close the current StableNew once, then run this again."
            )
        version = connection.execute(
            "SELECT value FROM repository_metadata WHERE key = 'schema_version'"
        ).fetchone()
    if version is None or str(version[0]) != str(REPOSITORY_SCHEMA_VERSION):
        raise CompactionStopped("The job database has a layout this tool does not know.")
    return database


def _space_problems(database: Path, backup_dir: Path) -> list[str]:
    if backup_dir.resolve() == backup_folder(database).resolve():
        return [
            f"{backup_dir} is StableNew's own backup folder, which keeps only its newest copies"
        ]
    needed = FREE_SPACE_FACTOR * _size(database)
    problems = []
    for folder in (database.parent, backup_dir):
        existing = next((path for path in (folder, *folder.parents) if path.is_dir()), None)
        if existing is None:
            problems.append(f"{folder} cannot be reached; is its drive connected?")
            continue
        free = shutil.disk_usage(existing).free
        if free < needed:
            problems.append(
                f"{folder} has {_mb(free)} free; this needs {_mb(needed)}, four times the database size"
            )
    return problems


def _require_unused(database: Path) -> None:
    """Stop while any other connection has the file open, and fold a leftover write-ahead log into it.

    In WAL mode every open connection, even an idle one, holds a shared lock on the file, and exclusive locking mode
    needs all of them gone. Closing the last connection removes the log; one left beside a swapped-in file would be
    replayed into it. The log's index (``-shm``) is scratch data that a read-only connection leaves behind.
    """

    try:
        with _open(database, "rw") as connection:
            connection.execute("PRAGMA locking_mode = EXCLUSIVE")
            connection.execute("BEGIN EXCLUSIVE")
            connection.execute("ROLLBACK")
    except sqlite3.OperationalError as exc:
        raise CompactionStopped(f"Another program is using {database} ({exc}).") from exc
    _beside(database, "-shm").unlink(missing_ok=True)
    for suffix in ("-wal", "-journal"):
        if _beside(database, suffix).exists():
            raise CompactionStopped(
                f"{_beside(database, suffix)} is still there; the file is in use."
            )


# --- dry run -----------------------------------------------------------------------------------------------------------


def dry_run(
    database: Path,
    list_path: Path,
    backup_dir: Path,
    *,
    port: int = DEFAULT_PORT,
    say: Say = print,
) -> DryRun:
    """Write the list of jobs whose result would change. Reads the database only."""

    with _stopping(), _stablenew_closed(port):
        database = _require_job_database(database)
        if list_path.exists():
            raise CompactionStopped(f"{list_path} already exists. Delete it or give another name.")
        _report_leftovers(database, say)
        say(f"Dry run on {database} ({_mb(_size(database))}). Nothing in it is changed.")
        with _open(database, "ro") as connection:
            rows, freed, left, total = _scan(connection, say)
        output = io.StringIO()
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(LIST_COLUMNS)
        writer.writerows(rows)
        content = output.getvalue().encode("utf-8")
        with open(list_path, "xb") as stream:
            stream.write(content)
        result = DryRun(hashlib.sha256(content).hexdigest(), len(rows), freed, left)

        say(f"Jobs in the database: {total}. No job is deleted.")
        say(f"Jobs whose result would be stored in the shorter form: {result.jobs}")
        say(f"Space this would free: about {_mb(freed)}")
        say(f"Jobs left as they are because they could not be rewritten exactly: {len(left)}")
        for job_id, reason in list(left.items())[:10]:
            say(f"  {job_id}: {reason}")
        for problem in _space_problems(database, backup_dir):
            say(f"NOT READY TO APPLY: {problem}")
        say(f"List: {list_path}")
        say(f"Code: {result.code}")
        return result


def _scan(
    connection: sqlite3.Connection, say: Say
) -> tuple[list[tuple[str, str, int, int]], int, dict[str, str], int]:
    lookup = _block_lookup(connection)
    rows: list[tuple[str, str, int, int]] = []
    left: dict[str, str] = {}
    added: set[str] = set()
    freed = int(connection.execute("PRAGMA freelist_count").fetchone()[0]) * int(
        connection.execute("PRAGMA page_size").fetchone()[0]
    )
    total = 0
    statement = "SELECT job_id, status, result_json FROM jobs ORDER BY rowid"
    for job_id, status, text in connection.execute(statement):
        total += 1
        if total % _PROGRESS_EVERY == 0:
            say(f"  read {total} jobs")
        if status not in FINISHED or text is None:
            continue
        try:
            rewrite = _rewrite(text, lookup)
        except _LeaveAsIs as reason:
            left[str(job_id)] = str(reason)
            continue
        if rewrite is None:
            continue
        before, after = len(text.encode("utf-8")), len(rewrite.text.encode("utf-8"))
        rows.append((job_id, _sha256(text), before, after))
        freed += before - after
        for digest, body in rewrite.bodies.items():
            if digest not in added and lookup(digest) is None:
                added.add(digest)
                freed -= len(body) + _BLOCK_OVERHEAD
    return rows, freed, left, total


# --- apply -------------------------------------------------------------------------------------------------------------


def apply(
    database: Path,
    list_path: Path,
    code: str,
    backup_dir: Path,
    *,
    port: int = DEFAULT_PORT,
    say: Say = print,
) -> Applied:
    """Do what the approved list says, on a copy, and swap the checked result in."""

    with _stopping(), _stablenew_closed(port):
        approved = _read_list(list_path, code)
        database = _require_job_database(database)
        _report_leftovers(database, say)
        problems = _space_problems(database, backup_dir)
        if problems:
            raise CompactionStopped("; ".join(problems))
        _require_unused(database)
        before = database.stat().st_size
        fingerprint = _file_sha256(database)

        say(f"1/5 Backing up {database} ({_mb(before)})")
        backup = _back_up(database, backup_dir)
        say(f"    Backup made and checked: {backup}")

        work = database.parent / f"{WORK_PREFIX}{_stamp()}"
        work.mkdir()
        try:
            copy, compacted = work / "copy.sqlite3", work / "compacted.sqlite3"
            say(f"2/5 Storing repeats once in {len(approved)} jobs, in a second copy")
            shutil.copyfile(backup, copy)
            added = _rewrite_copy(copy, approved, say)
            say("3/5 Compacting into a new file")
            with _open(copy, "rw") as connection:
                connection.execute("VACUUM INTO ?", (str(compacted),))
            say("4/5 Checking the new file and comparing every job with the live database")
            _check_new_file(database, compacted, approved, added, say)
            say("5/5 Swapping the new file in")
            _swap(database, compacted, fingerprint)
            say("Done. The compacted job database is in place.")
        finally:
            shutil.rmtree(work, ignore_errors=True)
            _report_leftovers(database, say)

        result = Applied(backup, before, database.stat().st_size)
        say(f"Size before: {_mb(result.bytes_before)}")
        say(f"Size after:  {_mb(result.bytes_after)}")
        say(f"Backup:      {backup}")
        say("Keep the backup for 30 days, then delete it yourself; nothing deletes it for you.")
        say("To go back to it (jobs run after today are then lost): close StableNew and run")
        for line in restore_commands(database, backup):
            say(f"    {line}")
        return result


def restore_commands(database: Path, backup: Path) -> list[str]:
    """PowerShell that sets the live file (and any log beside it) aside and copies the backup over it."""

    def quoted(path: Path | str) -> str:
        return "'" + str(path).replace("'", "''") + "'"

    return [
        f"$live = {quoted(database)}",
        "foreach ($end in '', '-wal', '-shm') { if (Test-Path -LiteralPath ($live + $end)) "
        "{ Move-Item -LiteralPath ($live + $end) -Destination ($live + '.set-aside' + $end) } }",
        f"Copy-Item -LiteralPath {quoted(backup)} -Destination $live",
    ]


def _read_list(list_path: Path, code: str) -> dict[str, str]:
    """``job_id`` -> the SHA-256 of the result the owner approved changing."""

    content = list_path.read_bytes()
    if hashlib.sha256(content).hexdigest() != code.strip().lower():
        raise CompactionStopped(f"The code does not belong to {list_path}. Nothing was started.")
    rows = list(csv.reader(io.StringIO(content.decode("utf-8"), newline="")))
    if not rows or tuple(rows[0]) != LIST_COLUMNS or any(len(row) != len(rows[0]) for row in rows):
        raise CompactionStopped(f"{list_path} is not a list this tool wrote.")
    approved = {row[0]: row[1] for row in rows[1:]}
    if len(approved) != len(rows) - 1:
        raise CompactionStopped(f"{list_path} names a job twice.")
    if not approved:
        raise CompactionStopped(f"{list_path} names no job, so there is nothing to do.")
    return approved


def _back_up(database: Path, backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    final = backup_dir / f"{database.stem}-before-compact-{_stamp()}.sqlite3"
    if final.exists():
        raise CompactionStopped(f"{final} already exists.")
    outcome = copy_and_check(database, final)
    if outcome.status != "made":
        raise CompactionStopped(f"The backup was not made ({outcome.status}): {outcome.detail}")
    return final


def _rewrite_copy(copy: Path, approved: Mapping[str, str], say: Say) -> int:
    """Rewrite exactly the approved rows; return how many bodies were added. Any difference from the list stops."""

    created = datetime.now(UTC).replace(tzinfo=None).isoformat()  # as ``JobRepository`` writes it
    added = 0
    with _open(copy, "rw") as connection:
        connection.execute(
            "PRAGMA journal_mode = OFF"
        )  # a failed copy is thrown away, not rolled back
        connection.execute("PRAGMA synchronous = OFF")
        connection.execute("BEGIN")
        lookup = _block_lookup(connection)
        for number, (job_id, digest) in enumerate(approved.items(), start=1):
            row = connection.execute(
                "SELECT status, result_json FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            if row is None or row[0] not in FINISHED or not isinstance(row[1], str):
                raise CompactionStopped(
                    f"Job {job_id} is not as it was in the dry run. Run it again."
                )
            if _sha256(row[1]) != digest:
                raise CompactionStopped(
                    f"Job {job_id} has changed since the dry run. Run it again."
                )
            try:
                rewrite = _rewrite(row[1], lookup)
            except _LeaveAsIs as reason:
                raise CompactionStopped(f"Job {job_id} cannot be rewritten: {reason}") from None
            if rewrite is None:
                raise CompactionStopped(f"Job {job_id} holds nothing to store once.")
            for sha256, body in rewrite.bodies.items():
                added += connection.execute(
                    "INSERT OR IGNORE INTO result_blocks(sha256, block_json, created_at) VALUES (?, ?, ?)",
                    (sha256, body, created),
                ).rowcount
            connection.execute(
                "UPDATE jobs SET result_json = ? WHERE job_id = ?", (rewrite.text, job_id)
            )
            if number % _PROGRESS_EVERY == 0:
                say(f"    {number} of {len(approved)}")
        connection.execute("COMMIT")
    return added


def _check_new_file(
    database: Path, compacted: Path, approved: Mapping[str, str], added: int, say: Say
) -> None:
    """Full integrity check, then every row of every table against the live database."""

    with _open(database, "ro") as live, _open(compacted, "ro") as new:
        found = [str(row[0]) for row in new.execute("PRAGMA integrity_check(10)")]
        if found != ["ok"]:
            raise CompactionStopped(f"The new file failed its integrity check: {'; '.join(found)}")
        layout = "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
        tables = live.execute(layout).fetchall()
        if new.execute(layout).fetchall() != tables:
            raise CompactionStopped("The new file does not have the same tables and indexes.")
        for pragma in ("user_version", "application_id", "encoding", "page_size", "auto_vacuum"):
            statement = f"PRAGMA {pragma}"
            if live.execute(statement).fetchone() != new.execute(statement).fetchone():
                raise CompactionStopped(f"The new file has another {pragma}.")
        for kind, name, _table, _sql in tables:
            if kind != "table":
                continue
            if name == "jobs":
                _compare_jobs(live, new, approved, say)
            else:
                _compare_table(live, new, name, extra=added if name == "result_blocks" else 0)


def _rows(connection: sqlite3.Connection, table: str) -> closing[sqlite3.Cursor]:
    """Closed by the caller: an open cursor keeps the file open, so a stop could not delete the working files."""

    quoted = table.replace('"', '""')
    # The rowid is compared too: history pages and the batch catalog use it as their position.
    return closing(connection.execute(f'SELECT rowid, * FROM "{quoted}" ORDER BY rowid'))


def _compare_table(
    live: sqlite3.Connection, new: sqlite3.Connection, table: str, *, extra: int
) -> None:
    with _rows(live, table) as live_rows, _rows(new, table) as new_rows:
        for row in live_rows:
            if new_rows.fetchone() != row:
                raise CompactionStopped(f"Table {table} is not identical in the new file.")
        if sum(1 for _ in new_rows) != extra:
            raise CompactionStopped(f"Table {table} does not have the expected number of rows.")


def _compare_jobs(
    live: sqlite3.Connection, new: sqlite3.Connection, approved: Mapping[str, str], say: Say
) -> None:
    live_lookup, new_lookup = _block_lookup(live), _block_lookup(new)
    changed = 0
    with _rows(live, "jobs") as live_rows, _rows(new, "jobs") as new_rows:
        names = [column[0] for column in live_rows.description]
        id_at, result_at = names.index("job_id"), names.index("result_json")
        for number, (before, after) in enumerate(zip_longest(live_rows, new_rows), start=1):
            if before is None or after is None:
                raise CompactionStopped("The new file does not have the same number of jobs.")
            if number % _PROGRESS_EVERY == 0:
                say(f"    compared {number} jobs")
            if before == after:
                continue
            job_id = before[id_at]
            others_equal = (
                before[:result_at] == after[:result_at]
                and before[result_at + 1 :] == after[result_at + 1 :]
            )
            if job_id not in approved or not others_equal:
                raise CompactionStopped(f"Job {job_id} differs in the new file.")
            try:
                equal = _read_back(before[result_at], live_lookup) == _read_back(
                    after[result_at], new_lookup
                )
            except _LeaveAsIs as reason:
                raise CompactionStopped(f"Job {job_id} cannot be read back: {reason}") from None
            if not equal:
                raise CompactionStopped(f"Job {job_id} does not read back exactly equal.")
            changed += 1
    if changed != len(approved):
        raise CompactionStopped(f"{changed} jobs changed, but the list names {len(approved)}.")


def _swap(database: Path, compacted: Path, fingerprint: str) -> None:
    with open(compacted, "r+b") as stream:  # ``VACUUM INTO`` does not promise to reach the disk
        os.fsync(stream.fileno())
    _require_unused(database)
    hashed = database.stat()
    # Hashed without a lock: on Windows SQLite's exclusive lock would block reading bytes at 1 GB.
    if _file_sha256(database) != fingerprint:
        raise CompactionStopped(
            "The live job database changed during the run. Run the dry run again."
        )
    _require_unused(database)
    now = database.stat()
    if (now.st_size, now.st_mtime_ns) != (hashed.st_size, hashed.st_mtime_ns):
        raise CompactionStopped(
            "The live job database changed during the run. Run the dry run again."
        )
    os.replace(compacted, database)


# --- small helpers -----------------------------------------------------------------------------------------------------


@contextmanager
def _stopping() -> Iterator[None]:
    """Report a database or file error as a stop. Only for code in which nothing can fail after the swap."""

    try:
        yield
    except (sqlite3.Error, OSError) as exc:
        raise CompactionStopped(f"{type(exc).__name__}: {exc}") from exc


def _report_leftovers(database: Path, say: Say) -> None:
    for folder in sorted(database.parent.glob(f"{WORK_PREFIX}*")):
        say(f"Working files of a run that did not finish; you can delete this folder: {folder}")


def _file_sha256(path: Path) -> str:
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _stamp() -> str:
    return f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}"


def _mb(size: int) -> str:
    return f"{size / 1e6:,.1f} MB"


__all__ = [
    "Applied",
    "CompactionStopped",
    "DryRun",
    "apply",
    "dry_run",
    "restore_commands",
]
