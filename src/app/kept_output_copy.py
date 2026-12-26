"""OUTPUT-COPY-RESTORE: copy the pictures and clips marked Keep or Favorite to the off-PC folder, and bring one back.

The fourth part of the off-PC copy (``src/app/job_database_care.py`` runs it last). A mark is the last review decision
about a file's bytes in the learning records. On the share each file is named by its SHA-256, and ``kept-files.json``
says where it was and how it is marked. That list is written before the files, so no file there is ever without a line.
A finished file is never deleted or replaced there; only this module's own ``.stablenew.partial`` files are removed.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PureWindowsPath
from typing import Any

from src.app.off_pc_copy import (
    PART_SUFFIX,
    _publish,
    _put_bytes,
    _remove_file,
)
from src.app.user_data_backup import (
    _Cancelled,
    _copy_bytes,
    _is_link,
    _JobStarted,
    _long,
    _off_pc_destination,
    _watch,
)
from src.queue.job_database_backup import BackupOutcome

KEPT_SETTING = "kept_output_off_pc_enabled"
KEPT_FOLDER_NAME = "StableNew-kept-outputs"
LIST_NAME = "kept-files.json"
LIST_SCHEMA = "stablenew.kept-files.v1"
FILES_FOLDER_NAME = "files"
LIMIT_BYTES = 300_000_000_000  # the owner's limit for this part, 25 December 2026
KEEP_FREE_BYTES = 10_000_000_000  # always left free for the other backups
MONTH_DAYS = 30.0
MIN_RATE_DAYS = 7.0  # marks younger than this say little about a month
MAX_FAILURES = (
    5  # then the pass ends: on a share that went away every further file would fail slowly too
)
FAVORITE, KEEP, UNMARKED = "favorite", "keep", ""
_FILE_NAME = re.compile(r"([0-9a-f]{64})(\.[a-z0-9]{1,8})?")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_SUFFIX = re.compile(r"\.[a-z0-9]{1,8}")
_SUBFOLDER = re.compile(r"[0-9a-f]{2}")

# Files whose bytes are not those that were marked, by path, size and file time: not read again on every pass.
_differs: set[tuple[str, int, int]] = set()


@dataclass(frozen=True)
class Mark:
    """The last decision about one file's bytes; ``mark`` is empty when that is neither Keep nor Favorite."""

    sha256: str
    mark: str
    path: str
    decided_at: str


@dataclass(frozen=True)
class KeptOutcome(BackupOutcome):
    """An outcome that also knows the room left: ``filling_up`` is the warning, or "" when there is enough."""

    filling_up: str = ""


def kept_copy_enabled() -> bool:
    """Whether the owner switched this copy on, read from the settings file on every pass."""

    from src.utils.settings_storage import SETTINGS_FILENAME, resolve_settings_dir

    try:
        data = json.loads((resolve_settings_dir() / SETTINGS_FILENAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and data.get(KEPT_SETTING) is True


def kept_records_path() -> Path | None:
    """The records that hold the marks, or None while this copy is switched off."""

    from src.learning.learning_paths import get_learning_records_path

    return get_learning_records_path(create_parent=False) if kept_copy_enabled() else None


def read_marks(records_path: Path) -> dict[str, Mark]:
    """The current mark of every file that was ever decided about, oldest decision first."""

    from src.learning.decision_rates import DISPOSITION_RECORD_KIND
    from src.learning.record_store import rows_of_kind

    marks: dict[str, Mark] = {}
    for row in rows_of_kind(records_path, (DISPOSITION_RECORD_KIND,)):
        facts = row["metadata"]
        digest = str(facts.get("artifact_sha256") or "").strip().lower()
        if not _DIGEST.fullmatch(digest):
            continue
        mark = UNMARKED
        if facts.get("review_disposition") == "retain":
            mark = FAVORITE if facts.get("review_favorite") is True else KEEP
        marks.pop(digest, None)  # the place of the last decision, not of the first
        marks[digest] = Mark(
            digest, mark, str(facts.get("image_path") or ""), str(row.get("timestamp") or "")
        )
    return marks


def copy_kept_outputs_off_pc(
    database: Path,
    folder: str,
    records_path: Path | None,
    *,
    job_running: Callable[[], bool] = lambda: False,
    closing: Callable[[], bool] = lambda: False,
    off_disk_dir: Path | None = None,
) -> BackupOutcome:
    """Copy the marked files that are not in ``folder`` yet; ``records_path`` is None while the copy is switched off.

    Nothing is written unless everything still to copy fits below ``LIMIT_BYTES`` and leaves ``KEEP_FREE_BYTES`` free for the other backups.
    """

    if records_path is None:
        return KeptOutcome("waiting", "the copy of kept pictures and clips is switched off")
    chosen = _off_pc_destination(database, folder, job_running, closing, off_disk_dir)
    if isinstance(chosen, BackupOutcome):
        return chosen
    if not records_path.is_file():
        return BackupOutcome("waiting", "no picture or clip has been marked yet")
    target = chosen / KEPT_FOLDER_NAME
    files = target / FILES_FOLDER_NAME
    stop = _watch(closing, job_running)
    copied = absent = changed = 0
    reserve = KEEP_FREE_BYTES
    try:
        marks = read_marks(records_path)
        listed = read_list(target)
        entries = _updated(listed, marks)
        there, parts = _scan(files)
        parts.append(target / f"{LIST_NAME}{PART_SUFFIX}")
        for part in parts:  # left by a crash; their room counts as free
            _remove_file(part)
        wanted, absent, changed = _still_to_copy(marks, entries, there, stop)
        sizes = {name[:64]: size for name, size in there.items()}
        sizes.update((name[:64], info.st_size) for _path, info, name in wanted)
        month = _month_bytes(marks, sizes)
        if wanted or entries != listed:
            data = _list_bytes(entries)
            needed = sum(info.st_size for _path, info, _name in wanted)
            reserve += 2 * len(data)  # the list is written anew before the old one goes
            if refused := _refusal(chosen, sum(there.values()), needed, reserve, month):
                return refused
            target.mkdir(exist_ok=True)  # never parents: a share that went away is not made again
            files.mkdir(exist_ok=True)
            if entries != listed:
                _put_bytes(data, target / LIST_NAME, stop)

        failed: list[str] = []
        for path, info, name in wanted:
            if stop():
                raise _Cancelled
            if (free := shutil.disk_usage(chosen).free) < info.st_size + reserve:
                return KeptOutcome(
                    "low_disk",
                    f"{folder} filled up during the copy; {copied} files were copied",
                    filling_up=_filling_up(free, month),
                )
            try:
                if _put_kept(path, files / name[:2] / name, stop, info.st_mtime_ns):
                    copied += 1
                else:
                    _differs.add(_seen(path, info))
                    changed += 1
            except OSError as exc:
                failed.append(f"{path.name} ({exc.strerror or exc})")
                if len(failed) >= MAX_FAILURES:
                    break
        if failed:
            return BackupOutcome("failed", f"not copied to {folder}: {', '.join(failed)}")
        filling_up = _filling_up(shutil.disk_usage(chosen).free, month)
    except _Cancelled:
        return BackupOutcome("cancelled", "StableNew is closing")
    except _JobStarted:
        return BackupOutcome("busy", f"a job started; {copied} files were copied")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return BackupOutcome("failed", f"the copy of kept files to {folder} failed: {exc}")

    notes = []
    if absent:
        notes.append(f"{absent} marked files are no longer where they were marked")
    if changed:
        notes.append(f"{changed} files changed after they were marked and are not copied")
    return KeptOutcome("made" if copied else "recent", "; ".join(notes), target, filling_up)


def _still_to_copy(
    marks: Mapping[str, Mark],
    entries: Mapping[str, dict[str, Any]],
    there: Mapping[str, int],
    stop: Callable[[], bool],
) -> tuple[list[tuple[Path, os.stat_result, str]], int, int]:
    """The marked files that are not on the share, and how many are gone from their place or changed since."""

    wanted: list[tuple[Path, os.stat_result, str]] = []
    absent = changed = 0
    # Favorites first: a copy that is cut short has those.
    for item in sorted(marks.values(), key=lambda one: one.mark != FAVORITE):
        if stop():
            raise _Cancelled
        if not item.mark or entries[item.sha256]["file"] in there:
            continue
        path = Path(item.path)
        try:
            info = _long(path).stat()
        except OSError:
            absent += 1
            continue
        if _is_link(_long(path)) or not _long(path).is_file():
            absent += 1
        elif _seen(path, info) in _differs:
            changed += 1
        else:
            wanted.append((path, info, entries[item.sha256]["file"]))
    return wanted, absent, changed


def _refusal(
    chosen: Path, held: int, needed: int, reserve: int, month: float
) -> KeptOutcome | None:
    """Why nothing may be copied now: this part's own limit, or the room kept free for the other backups."""

    free = shutil.disk_usage(chosen).free
    filling_up = _filling_up(free, month)
    if held + needed > LIMIT_BYTES:
        return KeptOutcome(
            "limit",
            f"the marked files need {(held + needed) / 1e9:.1f} GB and the limit is {LIMIT_BYTES / 1e9:.0f} GB",
            filling_up=filling_up,
        )
    if free < needed + reserve:
        return KeptOutcome(
            "low_disk",
            f"{chosen} has {free / 1e9:.1f} GB free; the marked files need {needed / 1e9:.1f} GB "
            f"and {reserve / 1e9:.1f} GB must stay free for the other backups",
            filling_up=filling_up,
        )
    return None


def _month_bytes(marks: Mapping[str, Mark], sizes: Mapping[str, int]) -> float:
    """How much a month of marking adds: the files marked in the last 30 days, scaled up while the marks are younger."""

    now = _now()
    ages = {digest: _age_days(item.decided_at, now) for digest, item in marks.items()}
    known = {digest: age for digest, age in ages.items() if age is not None}
    span = min(MONTH_DAYS, max(MIN_RATE_DAYS, max(known.values(), default=0.0)))
    recent = sum(
        sizes.get(digest, 0)
        for digest, age in known.items()
        if marks[digest].mark and age <= MONTH_DAYS
    )
    return recent * MONTH_DAYS / span


def _age_days(decided_at: str, now: datetime) -> float | None:
    try:
        then = datetime.fromisoformat(decided_at)
    except ValueError:
        return None
    if then.tzinfo is not None:
        then = then.astimezone().replace(tzinfo=None)
    return (now - then).total_seconds() / 86_400


def _now() -> datetime:
    return datetime.now()


def _filling_up(free: int, month: float) -> str:
    """The warning before the share is full, or ""; it goes to the phone, so it names no path."""

    if free >= max(KEEP_FREE_BYTES, month):
        return ""
    text = f"The off-PC backup folder is filling up: {free / 1e9:.1f} GB free."
    if month > 0:
        days = free / month * MONTH_DAYS
        lasts = f"{days:.0f} days" if days < 60 else f"{days / MONTH_DAYS:.0f} months"
        text += f" Kept files add about {month / 1e9:.1f} GB a month, so it lasts about {lasts}."
    return text


def read_list(target: Path) -> dict[str, dict[str, Any]]:
    """The entries of ``kept-files.json`` by SHA-256; ``ValueError`` when it is damaged, so it is never written over."""

    path = target / LIST_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        raise ValueError(f"{path} cannot be read; see the runbook") from exc
    if not isinstance(data, dict) or data.get("schema") != LIST_SCHEMA:
        raise ValueError(f"{path} is not a list of kept files")
    entries = data.get("files")
    if not isinstance(entries, dict) or not all(
        isinstance(entry, dict)
        and (match := _FILE_NAME.fullmatch(str(entry.get("file"))))
        and match[1] == digest
        for digest, entry in entries.items()
    ):
        raise ValueError(f"{path} has a damaged entry")
    return entries


def find_kept(target: Path, text: str) -> list[tuple[str, dict[str, Any]]]:
    """The listed files whose old path or SHA-256 contains ``text``, in any letter case."""

    wanted = text.casefold()
    return [
        (digest, entry)
        for digest, entry in read_list(target).items()
        if wanted in digest or wanted in str(entry.get("path", "")).casefold()
    ]


def restore_kept(target: Path, digest: str, to: Path | None = None) -> Path:
    """Bring one file back to where it was, or to ``to``. The share is only read.

    ``FileExistsError`` when anything is at that place; ``OSError`` when the copy no longer matches its SHA-256. No file
    is left behind in either case.
    """

    entry = read_list(target)[digest]
    name = entry["file"]
    final = Path(to if to is not None else entry["path"])
    if not final.is_absolute():
        raise ValueError(f"{final} is not a full file path")
    if os.path.lexists(_long(final)):
        raise FileExistsError(f"{final} is already there; nothing was changed")
    source = _long(target / FILES_FOLDER_NAME / name[:2] / name)
    info = source.stat()  # before any folder is made here
    _long(final.parent).mkdir(parents=True, exist_ok=True)
    partial = _long(final.with_name(f"{digest[:16]}{PART_SUFFIX}"))
    checked = _long(final.with_name(f"{digest[:16]}.checked{PART_SUFFIX}"))
    try:
        _size, found = _copy_bytes(source, partial, lambda: False)
        if found != digest:
            raise OSError(f"{source} is damaged: its SHA-256 is {found}")
        _publish(partial, checked, digest, lambda: False, info.st_mtime_ns)
        _name_new(checked, _long(final))
    finally:
        _remove_file(partial)
        _remove_file(checked)
    return final


def _name_new(checked: Path, final: Path) -> None:
    """Give a file its name, and fail when that name was taken meanwhile (``os.replace`` would write over it)."""

    try:
        os.link(checked, final)
    except FileExistsError:
        raise
    except OSError as exc:  # a drive without hard links
        if os.path.lexists(final):
            raise FileExistsError(f"{final} is already there; nothing was changed") from exc
        os.rename(checked, final)


def _put_kept(source: Path, final: Path, stop: Callable[[], bool], mtime_ns: int) -> bool:
    """Copy one marked file, read it back and name it; False when its bytes are not the marked ones."""

    digest = final.name[:64]
    partial = _long(final.with_name(final.name + PART_SUFFIX))
    _long(final.parent).mkdir(exist_ok=True)
    try:
        _size, found = _copy_bytes(_long(source), partial, stop)
        if found != digest:
            return False
        if os.path.lexists(_long(final)):
            raise OSError(f"another {final.name} is already there")
        _publish(partial, _long(final), digest, stop, mtime_ns)
    finally:
        _remove_file(partial)
    return True


def _updated(
    listed: Mapping[str, dict[str, Any]], marks: Mapping[str, Mark]
) -> dict[str, dict[str, Any]]:
    """The list with today's marks: no entry goes, and one whose mark was taken back says so."""

    entries = {digest: dict(entry) for digest, entry in listed.items()}
    for digest, item in marks.items():
        old = entries.get(digest)
        if item.mark:
            entries[digest] = {
                "file": old["file"] if old else digest + _suffix(item.path),
                "path": item.path,
                "mark": item.mark,
                "marked_at": item.decided_at,
            }
        elif old and old.get("mark"):
            old.update(mark=UNMARKED, marked_at=item.decided_at)
    return entries


def _suffix(path: str) -> str:
    suffix = PureWindowsPath(path).suffix.lower()  # it reads both kinds of slash
    return suffix if _SUFFIX.fullmatch(suffix) else ""


def _list_bytes(entries: Mapping[str, Any]) -> bytes:
    document = {"schema": LIST_SCHEMA, "files": entries}
    return (json.dumps(document, indent=1) + "\n").encode("utf-8")


def _scan(files: Path) -> tuple[dict[str, int], list[Path]]:
    """The finished files on the share with their sizes, and this module's half-written ones."""

    there: dict[str, int] = {}
    parts: list[Path] = []
    for folder in _listing(files):
        if not _SUBFOLDER.fullmatch(folder.name) or not folder.is_dir():
            continue
        for item in _listing(folder.path):
            if _FILE_NAME.fullmatch(item.name):
                there[item.name] = item.stat().st_size
            elif _FILE_NAME.fullmatch(item.name.removesuffix(PART_SUFFIX)):
                parts.append(Path(item.path))
    return there, parts


def _listing(folder: str | Path) -> list[os.DirEntry[str]]:
    with suppress(FileNotFoundError), os.scandir(folder) as found:
        return list(found)
    return []


def _seen(path: Path, info: os.stat_result) -> tuple[str, int, int]:
    return (str(path), info.st_size, info.st_mtime_ns)
