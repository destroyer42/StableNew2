"""RATING-LOOP-1: why a registered rating set is not on the phone yet, for ``tools/rating_inbox.py``.

One small note per waiting set in ``<folder>/waiting/``, written by the sync worker. It also names the phone copies
already made, so that finishing another set does not throw them away.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from src.utils.atomic_io import atomic_write_bytes


def note_waiting(
    folder: Path,
    task_id: str,
    reason: str,
    *,
    files_left: int = 0,
    renditions: Iterable[str] = (),
) -> None:
    """Never raises: a note that cannot be written must not stop the sets after this one."""

    path = folder / "waiting" / f"{task_id}.json"
    document = {"reason": reason, "files_left": files_left, "renditions": sorted(renditions)}
    encoded = json.dumps(document).encode("utf-8")
    try:
        if path.is_file() and path.read_bytes() == encoded:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(path, encoded)
    except OSError:
        return


def clear_waiting(folder: Path, task_id: str) -> None:
    try:
        (folder / "waiting" / f"{task_id}.json").unlink(missing_ok=True)
    except OSError:
        return


def clear_unregistered(folder: Path, registered: set[str]) -> None:
    for path in (folder / "waiting").glob("*.json"):
        if path.stem not in registered:
            clear_waiting(folder, path.stem)


def kept_renditions(folder: Path) -> set[str]:
    kept: set[str] = set()
    for path in (folder / "waiting").glob("*.json"):
        try:
            kept.update(json.loads(path.read_bytes()).get("renditions", []))
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    return kept
