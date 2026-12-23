"""TO-RATE-FLOW: rating sets registered ahead of time, opened by themselves one after another.

A prepared set is an ordinary registration (``video_eval_rating_task.py``) with a marker beside it,
``<folder>/prepared/<task_id>.json``: its place in the order and the digest of each of its files. While the marker is
there the set is not sent. Opening it is removing the marker, which happens once, so a restart cannot open it twice.
A registration without a marker is open at once.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_bytes
from src.video.video_eval_rating_task import (
    RatingConflict,
    RatingSpec,
    RatingSpecError,
    check_clip_identity,
    check_files,
    file_digest,
    is_rated,
)

log = logging.getLogger(__name__)

#: A prepared set opens while fewer registered sets than this are open. The daily ten is not one of them.
OPEN_SETS_LIMIT = 3

FILES_GONE = "files_gone"
FILES_CHANGED = "files_changed"
NOT_VALID = "not_valid"
#: Why a prepared set was skipped, in plain words.
SKIPPED = {
    FILES_GONE: "its files are gone",
    FILES_CHANGED: "its files changed after it was prepared",
    NOT_VALID: "its key or eval files do not match it",
}
#: Waiting notes (``src/app/rating_waiting.py``) of sets that do not reach the phone by themselves: they take no place.
_STUCK = frozenset({"not_published", "refused", "gateway_old", FILES_GONE})


@dataclass(frozen=True)
class Prepared:
    task_id: str
    order: int
    registered_at: str = ""
    files: Mapping[str, str] | None = None
    skipped: str = ""


def _path(folder: Path, task_id: str) -> Path:
    return folder / "prepared" / f"{task_id}.json"


def _load(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _read(folder: Path, task_id: str) -> Prepared:
    raw = _load(_path(folder, task_id))
    order, files, skipped = raw.get("order"), raw.get("files"), raw.get("skipped", "")
    if type(order) is not int or not isinstance(files, dict) or skipped not in {"", *SKIPPED}:
        # Never opened by mistake: a marker that cannot be read holds its set back and says so.
        return Prepared(task_id, order if type(order) is int else 0, skipped=NOT_VALID)
    return Prepared(task_id, order, str(raw.get("registered_at", "")), files, skipped)


def _write(folder: Path, marker: Prepared) -> None:
    path = _path(folder, marker.task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "order": marker.order,
        "registered_at": marker.registered_at,
        "files": dict(marker.files or {}),
        "skipped": marker.skipped,
    }
    atomic_write_bytes(path, json.dumps(document, indent=1).encode("utf-8"))


def is_prepared(folder: str | Path, task_id: str) -> bool:
    return _path(Path(folder), task_id).is_file()


def unmark(folder: str | Path, task_id: str) -> None:
    _path(Path(folder), task_id).unlink(missing_ok=True)


def prepared_sets(folder: str | Path) -> list[Prepared]:
    """The registered prepared sets, skipped ones too, in the order they open."""

    folder = Path(folder)
    found = [
        _read(folder, path.stem)
        for path in (folder / "prepared").glob("*.json")
        if (folder / path.name).is_file()  # a marker without its registration is nothing
    ]
    return sorted(found, key=lambda one: (one.order, one.registered_at, one.task_id))


def _files(spec: RatingSpec) -> dict[str, Path]:
    """What must not change while the set waits: the media and the key. Not the sheet, which the answers go into."""

    values = [spec.data["result"].get("key")]
    for item in spec.items:
        values += [item.get("reference"), *(clip["path"] for clip in item.get("clips", []))]
    return {value: spec.path(value) for value in values if value}


def mark(spec: RatingSpec, folder: str | Path, order: int | None = None) -> Prepared:
    """Hold ``spec`` back at ``order`` (lower opens first). Without one it keeps its place, or goes last."""

    folder = Path(folder)
    others = prepared_sets(folder)
    if order is None:
        own = next((one.order for one in others if one.task_id == spec.task_id), None)
        order = own if own is not None else max((one.order for one in others), default=0) + 1
    marker = Prepared(
        spec.task_id,
        order,
        datetime.now(UTC).isoformat(),
        {name: file_digest(path) for name, path in _files(spec).items()},
    )
    _write(folder, marker)
    return marker


def _gone(spec: RatingSpec) -> bool:
    return not all(path.is_file() for path in _files(spec).values())


def _problem(spec: RatingSpec, marker: Prepared) -> str:
    """Why this set cannot open; "" when it can. ``OSError``: a file cannot be read just now."""

    if _gone(spec):
        return FILES_GONE
    try:
        if is_rated(spec):
            return (
                ""  # judged at the desk meanwhile: once open it is recorded as done and never shown
            )
        check_files(spec)
        check_clip_identity(spec)
    except (RatingConflict, RatingSpecError):
        return NOT_VALID
    if {name: file_digest(path) for name, path in _files(spec).items()} != marker.files:
        return FILES_CHANGED
    return ""


def _takes_a_place(folder: Path, task_id: str) -> bool:
    from src.learning.daily_ten import TASK_PREFIX

    if task_id.startswith(TASK_PREFIX):
        return False
    status = _load(folder / "state" / f"{task_id}.json").get("status")
    if status in ("open", "done"):
        return bool(status == "open")
    return _load(folder / "waiting" / f"{task_id}.json").get("reason") not in _STUCK


def open_next(
    folder: Path, specs: Mapping[str, RatingSpec], cancelled: Callable[[], bool]
) -> list[str]:
    """Open prepared sets, in order, while there is a place. Returns the ids opened."""

    waiting = [one for one in prepared_sets(folder) if one.task_id in specs]
    if not waiting:
        return []
    held = {one.task_id for one in waiting}
    places = OPEN_SETS_LIMIT - sum(
        _takes_a_place(folder, task_id) for task_id in specs if task_id not in held
    )
    opened: list[str] = []
    for marker in waiting:
        if len(opened) >= places or cancelled():
            break
        spec = specs[marker.task_id]
        # Files that came back (a drive that was off) are looked at again; the other reasons need a new registration.
        if marker.skipped and (marker.skipped != FILES_GONE or _gone(spec)):
            continue
        try:
            problem = _problem(spec, marker)
            if problem:
                log.warning("Prepared rating set %s skipped: %s", spec.task_id, SKIPPED[problem])
                _write(folder, replace(marker, skipped=problem))
                continue
            unmark(folder, spec.task_id)
        except (OSError, ValueError) as error:  # in use just now: asked again next time
            log.warning(
                "Prepared rating set %s is not opened yet (%s)", spec.task_id, type(error).__name__
            )
            continue
        log.info("Prepared rating set %s is open", spec.task_id)
        opened.append(spec.task_id)
    return opened


__all__ = [
    "OPEN_SETS_LIMIT",
    "SKIPPED",
    "Prepared",
    "is_prepared",
    "mark",
    "open_next",
    "prepared_sets",
    "unmark",
]
