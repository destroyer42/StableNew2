"""DATA-HOLES: checkpoints that never worked are hidden from pickers, by a recorded list and one folder rule.

A checkpoint is hidden when the recorded list names it or it sits in a "Not Working" folder, unless the operator put it
in the list's ``shown`` entries or switched "Show hidden" on. The list is recorded from job history
(``tools/record_hidden_checkpoints.py``): a checkpoint with no completed job and at least three failed ones that were
not only connection or runtime-identity trouble. Test-sweep checkpoints that did complete are working and stay.

This hides names in pickers only. Nothing is removed or refused: a stored job, recipe or replay that names a hidden
checkpoint runs as before, and a picker keeps showing the one it already has selected. Names are matched by
``checkpoint_key`` (the file's base name), like every other history join. The file lives with the per-user settings.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_bytes
from src.utils.checkpoint_identity import checkpoint_key
from src.utils.settings_storage import resolve_settings_dir

log = logging.getLogger(__name__)

SCHEMA = "stablenew.hidden-checkpoints.v1"
FILE_NAME = "hidden_checkpoints.json"
MIN_FAILURES = 3
FOLDER_REASON = "in a Not Working folder"
_NOT_WORKING = re.compile(r"(?:^|[\\/])not[ _]working(?:[\\/_]|$)", re.IGNORECASE)
#: Failures that say nothing about the checkpoint itself.
_ENVIRONMENT = re.compile(
    r"identity mismatch|connection|connect to|timed out|timeout|exited while", re.IGNORECASE
)
_NAME_ATTRIBUTES = ("name", "display_name", "title")


@dataclass(frozen=True)
class HiddenList:
    #: checkpoint key -> why it was recorded.
    hidden: Mapping[str, str] = field(default_factory=dict)
    #: Keys the operator asked to see again; they win over the list and the folder rule.
    shown: frozenset[str] = frozenset()
    show_hidden: bool = False


def hidden_list_path(settings_dir: str | Path | None = None) -> Path:
    return resolve_settings_dir(settings_dir) / FILE_NAME


_cache: dict[Path, tuple[tuple[int, int], HiddenList]] = {}


def load_hidden(path: Path | None = None) -> HiddenList:
    """The recorded list (empty when there is none or it cannot be read). Re-read only when the file changed."""

    path = path or hidden_list_path()
    try:
        stat = path.stat()
    except OSError:
        return HiddenList()
    stamp = (stat.st_mtime_ns, stat.st_size)
    if (cached := _cache.get(path)) and cached[0] == stamp:
        return cached[1]
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("schema") != SCHEMA:
            raise ValueError("unknown schema")
        found = HiddenList(
            {str(key): str(reason) for key, reason in dict(payload.get("hidden") or {}).items()},
            frozenset(map(str, payload.get("shown") or ())),
            payload.get("show_hidden") is True,
        )
    except (OSError, ValueError, TypeError, AttributeError) as error:
        log.warning("The hidden checkpoint list could not be read (%s)", type(error).__name__)
        return HiddenList()
    _cache[path] = (stamp, found)
    return found


def save_hidden(found: HiddenList, path: Path | None = None) -> None:
    path = path or hidden_list_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": SCHEMA,
        "show_hidden": found.show_hidden,
        "hidden": dict(sorted(found.hidden.items())),
        "shown": sorted(found.shown),
    }
    atomic_write_bytes(path, (json.dumps(payload, indent=2) + "\n").encode("utf-8"))
    _cache.pop(path, None)


def set_show_hidden(value: bool, path: Path | None = None) -> HiddenList:
    found = replace(load_hidden(path), show_hidden=bool(value))
    save_hidden(found, path)
    return found


def _names(entry: Any) -> tuple[str, ...]:
    if isinstance(entry, str):
        return (entry,)
    return tuple(str(value) for name in _NAME_ATTRIBUTES if (value := getattr(entry, name, None)))


def hidden_reason(entry: Any, found: HiddenList) -> str:
    """Why this checkpoint (a name or a picker entry) is hidden, whatever ``show_hidden`` says; ``""`` if it is not."""

    names = _names(entry)
    keys = [key for name in names if (key := checkpoint_key(name))]
    if any(key in found.shown for key in keys):
        return ""
    for key in keys:
        if key in found.hidden:
            return found.hidden[key]
    return FOLDER_REASON if any(_NOT_WORKING.search(name) for name in names) else ""


def is_hidden(entry: Any, found: HiddenList | None = None) -> bool:
    """Whether a picker leaves this checkpoint out now."""

    found = found if found is not None else load_hidden()
    return not found.show_hidden and bool(hidden_reason(entry, found))


def visible_checkpoints(
    entries: Iterable[Any], *, keep: Collection[str] = (), found: HiddenList | None = None
) -> list[Any]:
    """``entries`` without the hidden ones; one named in ``keep`` (the current selection) stays."""

    found = found if found is not None else load_hidden()
    kept = {key for name in keep if (key := checkpoint_key(name))}
    return [
        entry
        for entry in entries
        if not is_hidden(entry, found) or any(checkpoint_key(n) in kept for n in _names(entry))
    ]


def never_worked(summaries: Mapping[str, Any]) -> dict[str, str]:
    """``{checkpoint key: reason}`` from ``model_run_history`` summaries."""

    result: dict[str, str] = {}
    for key, summary in summaries.items():
        if summary.completed or summary.failed < MIN_FAILURES:
            continue
        messages = [message for message, _count in summary.errors]
        if messages and all(_ENVIRONMENT.search(message) for message in messages):
            continue
        result[key] = f"never completed: {summary.failed} failed jobs"
    return result


__all__ = [
    "FILE_NAME",
    "FOLDER_REASON",
    "MIN_FAILURES",
    "HiddenList",
    "hidden_list_path",
    "hidden_reason",
    "is_hidden",
    "load_hidden",
    "never_worked",
    "save_hidden",
    "set_show_hidden",
    "visible_checkpoints",
]
