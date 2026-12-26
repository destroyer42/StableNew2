"""Check the job database after startup and back it up while no job is running (AUDIT-02).

The check and the copy are ``src/queue/job_database_backup.py``. All scheduling and every warning stay on the Tk thread;
only the database work runs on a registered worker. The first pass comes after the window is up: it checks the database,
and copies are made only after that check passed, so a damaged database never replaces a good copy. A failed check is
repeated a few hours later; until one passes, the other copies go on and the database is not copied. Nothing restores
anything. The same pass warns when the output drive is filling up (``src/app/storage_notices.py``).
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src.app.backup_notice import current_notice, set_notice
from src.app.kept_output_copy import KeptOutcome, copy_kept_outputs_off_pc
from src.app.off_pc_copy import copy_job_database_off_pc, copy_motion_library_off_pc
from src.app.storage_notices import OffPcNotice, check_output_drive
from src.app.user_data_backup import Source, back_up_user_data, copy_off_pc
from src.queue.job_database_backup import (
    OFF_DISK_DIR,
    BackupOutcome,
    back_up,
    c_only_notice,
    check_database,
    failed_check_warning,
)
from src.queue.job_model import JobStatus
from src.review.archive import job_queue_of
from src.utils.thread_registry import get_thread_registry

logger = logging.getLogger(__name__)

FIRST_RUN_MS = 30 * 1000
REPEAT_MS = 30 * 60 * 1000
POLL_MS = 1000
RETRY_AFTER_FAILURE_SECONDS = (
    6 * 60 * 60
)  # a failed copy of several gigabytes is not repeated every half hour

CHECK_FAILED_TITLE = "Job database check failed"
COPY_REJECTED_TITLE = "Job database backup rejected"
C_ONLY_TITLE = "Job database backup is on the main drive only"
OUTPUT_LOW_TITLE = "The output drive is filling up"

# What a pass can find besides a failed check: a warning with its window title, or the line that says it is over.
_WARNING_TITLES = {"c_only": C_ONLY_TITLE, "output_low": OUTPUT_LOW_TITLE}
_ALL_CLEAR = {
    "c_only_cleared": "A backup copy reached the second drive again.",
    "check_ok": "The job database passed its check now; it is backed up again.",
    "output_ok": "The output drive has enough free space again.",
}

# The parts of the off-PC copy, by the name the operator log uses.
_USER_DATA, _LIBRARY, _DATABASE = "user data", "Motion Library", "job database"
_KEPT = "kept pictures and clips"

# BACKUP-OFF-DISK: the second drive for the daily copies. Tests set it to a temporary folder or None.
OFF_DISK_BACKUP_DIR = OFF_DISK_DIR

Warn = Callable[[str, str], object]

# What an off-PC part can raise: unreachable or damaged files, a damaged listing, the queue or the import behind it.
_OFF_PC_ERRORS = (
    OSError,
    ValueError,
    RuntimeError,
    LookupError,
    TypeError,
    AttributeError,
    ImportError,
    sqlite3.Error,
)


def schedule_job_database_care(
    root: Any,
    app: Any,
    *,
    warn: Warn,
    user_data: Callable[[], list[Source]] | None = None,
    off_pc: Callable[[], str] | None = None,
    library_root: Callable[[], str] | None = None,
    output_dir: Callable[[], str] | None = None,
    kept_records: Callable[[], Path | None] | None = None,
) -> Callable[[], None]:
    """Check the database shortly after startup, then back it up when due; returns the call that stops it.

    ``user_data`` lists the files of the daily user data copy (USER-DATA-BACKUP); without it none is made.
    ``off_pc`` gives the folder outside this PC that also gets the newest one ("" when none is set). That folder also
    gets the newest verified database backup and, with ``library_root``, the Motion Library (OFF-PC-COPY-2).
    ``kept_records`` gives the records that hold the Keep and Favorite marks, or None while the copy of those files is
    switched off (OUTPUT-COPY-RESTORE).
    ``output_dir`` gives the output folder, whose drive is watched for free space; without it none is.
    """

    queue = job_queue_of(app)
    database = getattr(getattr(queue, "repository", None), "path", None)
    if database is None:  # no file repository (tests, or no queue): nothing to check or copy
        return lambda: None

    stop = threading.Event()
    remove_listener = get_thread_registry().add_shutdown_listener(stop.set)
    busy = threading.Lock()
    passed = threading.Event()  # the check on open succeeded, so copies may be made
    damaged = threading.Event()  # the last check failed; it is repeated from recheck_at on
    recheck_at = [0.0]
    told: set[str] = set()
    retry_at = [0.0]
    user_retry_at = [0.0]
    off_pc_busy = threading.Lock()
    off_pc_retry_at: dict[str, float] = {}  # per part: one that failed does not hold up the others
    off_pc_seen = [""]  # the folder of the last off-PC pass
    off_pc_notice = OffPcNotice()

    def job_running() -> bool:
        try:
            return bool(queue.list_jobs(JobStatus.RUNNING))
        except Exception:  # noqa: BLE001 - an unreadable queue counts as busy
            return True

    def operator_log(text: str) -> None:
        append = getattr(app, "_append_log", None)
        if callable(append):
            append(f"[job database] {text}")

    def tell_once(key: str, text: str) -> None:
        if key not in told:
            told.add(key)
            operator_log(text)

    def _update_c_only(found: list[tuple[str, str]]) -> None:  # worker: file names only
        before = current_notice()
        text = c_only_notice(database, OFF_DISK_BACKUP_DIR)
        set_notice(text)
        if text and not before:
            found.append(("c_only", text))
        elif before and not text:
            found.append(("c_only_cleared", ""))

    def check_passed(found: list[tuple[str, str]]) -> bool:  # worker
        if passed.is_set():
            return True
        # After a failed check: not every half hour (it reads the whole file), and not beside a job.
        if damaged.is_set() and (time.monotonic() < recheck_at[0] or job_running()):
            return False
        started = time.perf_counter()
        check = check_database(database, should_stop=stop.is_set)
        if check.ok is None:
            if not stop.is_set():
                found.append(("unchecked", check.detail))
            return False
        if not check.ok:
            recheck_at[0] = time.monotonic() + RETRY_AFTER_FAILURE_SECONDS
            if damaged.is_set():  # the operator was told
                logger.warning("The job database still fails its check: %s", check.detail)
                return False
            damaged.set()
            found.append(
                ("damaged", failed_check_warning(database, check.detail, OFF_DISK_BACKUP_DIR))
            )
            return False
        logger.info("Job database check passed in %.0fs", time.perf_counter() - started)
        if damaged.is_set():
            damaged.clear()
            found.append(("check_ok", ""))
        passed.set()
        return True

    def pass_once(found: list[tuple[str, str]], done_backup: list[BackupOutcome]) -> None:  # worker
        if not check_passed(found) or time.monotonic() < retry_at[0]:
            return
        done_backup.append(
            back_up(
                database,
                job_running=job_running,
                closing=stop.is_set,
                off_disk_dir=OFF_DISK_BACKUP_DIR,
            )
        )

    def pass_output_drive(found: list[tuple[str, str]]) -> None:  # worker
        if output_dir is not None and (changed := check_output_drive(output_dir())):
            found.append(changed)

    def pass_user_data(done_user: list[BackupOutcome]) -> None:  # worker
        if user_data is None or stop.is_set() or time.monotonic() < user_retry_at[0]:
            return
        try:
            done_user.append(
                back_up_user_data(
                    database,
                    user_data(),
                    job_running=job_running,
                    closing=stop.is_set,
                    off_disk_dir=OFF_DISK_BACKUP_DIR,
                )
            )
        except (
            OSError,
            ValueError,
            RuntimeError,
            sqlite3.Error,
        ) as exc:  # shown like a failed copy
            logger.warning("User data backup failed", exc_info=True)
            done_user.append(BackupOutcome("failed", type(exc).__name__))

    def report_user_data(outcome: BackupOutcome) -> None:  # Tk thread
        if outcome.status == "made":
            told.discard("user_low_disk")
            operator_log(
                f"User data backed up to {outcome.path} (phone uploads, archived ones too)"
            )
            if outcome.detail:  # something was left out, or the copy is only on C:
                logger.warning("User data backup: %s", outcome.detail)
                operator_log(f"User data backup: {outcome.detail}")
        elif outcome.status == "low_disk":
            logger.warning("User data backup skipped: %s", outcome.detail)
            tell_once("user_low_disk", f"User data backup skipped: {outcome.detail}")
        elif outcome.status == "failed":
            user_retry_at[0] = time.monotonic() + RETRY_AFTER_FAILURE_SECONDS
            logger.warning("User data backup failed: %s", outcome.detail)
            operator_log(f"User data backup failed, will retry later: {outcome.detail}")
        else:  # recent, busy, cancelled: routine
            logger.debug("User data backup: %s (%s)", outcome.status, outcome.detail)

    def report_off_pc(part: str, outcome: BackupOutcome) -> None:  # Tk thread
        key = f"off_pc:{part}:"
        off_pc_notice.note(
            part, outcome.status, source_damaged=part == _DATABASE and damaged.is_set()
        )
        if isinstance(outcome, KeptOutcome):
            off_pc_notice.note_room(outcome.filling_up)
            if outcome.filling_up:
                tell_once("off_pc_filling_up", outcome.filling_up)
            else:
                told.discard("off_pc_filling_up")
        if outcome.status == "made":
            for said in [said for said in told if said.startswith(key) or said == "off_pc_off"]:
                told.discard(said)
            operator_log(f"{part[0].upper()}{part[1:]} also copied off this PC to {outcome.path}")
        elif outcome.status == "off":
            tell_once(
                "off_pc_off",
                "No off-PC copy of the user data is set (Engine Settings > Off-PC backup folder).",
            )
        elif outcome.status in ("missing", "low_disk", "limit", "failed", "no_backup"):
            if outcome.status == "failed":
                off_pc_retry_at[part] = time.monotonic() + RETRY_AFTER_FAILURE_SECONDS
            logger.warning("Off-PC %s copy not made: %s", part, outcome.detail)
            tell_once(key + outcome.detail, f"Off-PC {part} copy not made: {outcome.detail}")
        else:  # recent, waiting, busy, cancelled: routine
            logger.debug("Off-PC %s copy: %s (%s)", part, outcome.status, outcome.detail)
        if part in (_LIBRARY, _KEPT) and outcome.status in ("made", "recent") and outcome.detail:
            tell_once(f"off_pc_note:{outcome.detail}", f"Off-PC {part} copy: {outcome.detail}")

    def off_pc_parts(folder: str) -> list[tuple[str, Callable[[], BackupOutcome]]]:  # worker
        options: dict[str, Any] = {
            "job_running": job_running,
            "closing": stop.is_set,
            "off_disk_dir": OFF_DISK_BACKUP_DIR,
        }
        parts = [(_USER_DATA, lambda: copy_off_pc(database, folder, **options))]
        if not folder:  # off: said once, by the first part
            return parts
        if library_root is not None:
            parts.append(
                (
                    _LIBRARY,
                    lambda: copy_motion_library_off_pc(database, folder, library_root(), **options),
                )
            )
        parts.append((_DATABASE, lambda: copy_job_database_off_pc(database, folder, **options)))
        if kept_records is not None:  # last: the others come first when room is short
            records = kept_records()
            if records is None:  # switched off: an earlier failure is over
                off_pc_retry_at.pop(_KEPT, None)
            parts.append(
                (
                    _KEPT,
                    lambda: copy_kept_outputs_off_pc(database, folder, records, **options),
                )
            )
        return parts

    def start_off_pc() -> None:  # Tk thread, after the daily copy
        if off_pc is None or stop.is_set():
            return
        if not off_pc_busy.acquire(blocking=False):  # still waiting for a slow or hung share
            return
        done = threading.Event()
        outcomes: list[tuple[str, BackupOutcome]] = []

        def work() -> None:
            try:
                folder = off_pc()
                if folder != off_pc_seen[0]:  # another folder: what failed in the old one is over
                    off_pc_seen[0] = folder
                    off_pc_retry_at.clear()
                for part, copy_part in off_pc_parts(folder):
                    if stop.is_set():
                        break
                    if time.monotonic() < off_pc_retry_at.get(part, 0.0):
                        continue
                    try:
                        outcomes.append((part, copy_part()))
                    except _OFF_PC_ERRORS as exc:  # one part must not stop the others
                        logger.warning("Off-PC %s copy failed", part, exc_info=True)
                        outcomes.append((part, BackupOutcome("failed", type(exc).__name__)))
            finally:
                off_pc_busy.release()
                done.set()

        def collect() -> None:
            if stop.is_set():
                return
            if not done.is_set():
                root.after(POLL_MS, collect)
                return
            for part, outcome in outcomes:
                report_off_pc(part, outcome)

        try:
            # Its own thread: a share that hangs must not hold up the daily copies.
            get_thread_registry().spawn(
                target=work,
                name="OffPcCopy",
                purpose="Copy the backups and the Motion Library to the off-PC folder",
            )
        except RuntimeError:  # shutting down
            off_pc_busy.release()
            return
        root.after(POLL_MS, collect)

    def report(found: list[tuple[str, str]], outcomes: list[BackupOutcome]) -> None:  # Tk thread
        for kind, text in found:
            if kind in _WARNING_TITLES:
                logger.warning("%s", text)
                operator_log(text)
                warn(_WARNING_TITLES[kind], text)
            elif kind in _ALL_CLEAR:
                operator_log(_ALL_CLEAR[kind])
            elif kind == "damaged":
                logger.error("%s", text)
                operator_log(text)
                warn(CHECK_FAILED_TITLE, text)
            else:
                logger.warning("The job database could not be checked: %s", text)
                tell_once("unchecked", f"The job database could not be checked yet: {text}")
        for outcome in outcomes:
            if outcome.status == "made":
                told.discard("low_disk")
                operator_log(f"Backed up to {outcome.path}")
                if outcome.detail:  # the copy exists, but not on the second drive
                    logger.warning("Job database backup: %s", outcome.detail)
                    tell_once("off_disk", f"Backup is only on drive C: {outcome.detail}")
                else:
                    told.discard("off_disk")
            elif outcome.status == "low_disk":
                logger.warning("Job database backup skipped: %s", outcome.detail)
                tell_once("low_disk", f"Backup skipped: {outcome.detail}")
            elif outcome.status == "failed":
                retry_at[0] = time.monotonic() + RETRY_AFTER_FAILURE_SECONDS
                logger.warning("Job database backup failed: %s", outcome.detail)
                operator_log(f"Backup failed, will retry later: {outcome.detail}")
            elif outcome.status == "rejected":
                retry_at[0] = time.monotonic() + RETRY_AFTER_FAILURE_SECONDS
                text = failed_check_warning(
                    database,
                    f"A new copy failed and was discarded: {outcome.detail}",
                    OFF_DISK_BACKUP_DIR,
                )
                logger.error("%s", text)
                operator_log(text)
                if "rejected" not in told:
                    told.add("rejected")
                    warn(COPY_REJECTED_TITLE, text)
            else:  # recent, busy, cancelled: routine
                logger.debug("Job database backup: %s (%s)", outcome.status, outcome.detail)

    def start_pass() -> None:
        if stop.is_set() or not busy.acquire(blocking=False):
            return
        done = threading.Event()
        found: list[tuple[str, str]] = []
        outcomes: list[BackupOutcome] = []
        user_outcomes: list[BackupOutcome] = []

        def work() -> None:
            known_damaged = damaged.is_set()
            try:
                pass_output_drive(found)
                pass_once(found, outcomes)
                if not known_damaged:  # else no new copy is due: the second drive is not to blame
                    _update_c_only(found)
                pass_user_data(user_outcomes)  # also when the database failed its check
            except Exception:  # noqa: BLE001 - housekeeping must never affect the app
                logger.warning("Job database care failed", exc_info=True)
            finally:
                busy.release()
                done.set()

        def collect() -> None:  # on the Tk thread: a worker never touches Tk
            if stop.is_set():
                return
            if not done.is_set():
                root.after(POLL_MS, collect)
                return
            start_off_pc()  # before the warnings: a window nobody closes must not hold up the copy
            report(found, outcomes)
            for outcome in user_outcomes:
                report_user_data(outcome)

        try:
            get_thread_registry().spawn(
                target=work, name="JobDatabaseCare", purpose="Check and back up the job database"
            )
        except RuntimeError:  # shutting down
            busy.release()
            return
        root.after(POLL_MS, collect)

    def tick() -> None:
        if stop.is_set():
            return
        start_pass()
        root.after(REPEAT_MS, tick)

    root.after(FIRST_RUN_MS, tick)

    def stop_care() -> None:
        stop.set()
        remove_listener()

    return stop_care
