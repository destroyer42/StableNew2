"""``state.jsonl``: what happened to every cell of one plan digest, as an append-only log.

One JSON object per line, keyed by ``sha256(digest | cell | tier)``; the last line of a key is its state.

* ``pending``: planned, nothing handed to the inbox.
* ``written``: a batch file was handed over (the line names the batch id and job id); the app may not have taken it yet.
* ``running``: the app's repository says the job is running.  If the app (or this tool) dies there, the outcome is
  **state unknown**: the cell is not run again, and later runs list it, until the owner releases it.
* ``done``: the job finished (the result record holds ``ran_pass`` / ``ran_fail`` from the checks).
* ``failed``: the job failed or was cancelled, or a ``running`` cell was released; ``--retry-missing`` runs it again.
* ``refused``: the product refused it before any job (a finding, not retried).
* ``gap``: the inbox cannot express it; it belongs to the app-closed lane.

A torn last line (a crash during an append) is ignored; any other unreadable line stops the command
(``jsonl.DamagedFileError``) and the file stays as it is.  Nothing here rewrites history.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tools.matrix import jsonl

PENDING, WRITTEN, RUNNING, DONE, FAILED, REFUSED, GAP = (
    "pending",
    "written",
    "running",
    "done",
    "failed",
    "refused",
    "gap",
)
STATUSES = (PENDING, WRITTEN, RUNNING, DONE, FAILED, REFUSED, GAP)


class StateError(ValueError):
    """A state line that cannot be accepted (an unknown status, no key)."""


def cell_key(digest: str, cell: str, tier: str) -> str:
    return hashlib.sha256(f"{digest}|{cell}|{tier}".encode()).hexdigest()


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class StateFile:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def lines(self) -> list[dict[str, Any]]:
        return jsonl.read_lines(
            self.path, lambda line: bool(line.get("key")) and line.get("status") in STATUSES
        )

    def latest(self) -> dict[str, dict[str, Any]]:
        current: dict[str, dict[str, Any]] = {}
        for line in self.lines():
            current[line["key"]] = line
        return current

    def status(self, key: str) -> str:
        return self.latest().get(key, {}).get("status", PENDING)

    def unknown(self) -> list[dict[str, Any]]:
        """Cells whose last line is ``running``: started, no outcome.  Not run again until released."""

        return [line for line in self.latest().values() if line["status"] == RUNNING]

    def append(self, key: str, status: str, **fields: Any) -> dict[str, Any]:
        if status not in STATUSES:
            raise StateError(f"unknown status {status!r}; the statuses are {', '.join(STATUSES)}")
        if not key:
            raise StateError("a state line needs the cell key")
        record = {"key": key, "status": status, "at": now(), **fields}
        jsonl.append_line(self.path, record)
        return record

    def plan_cells(self, cells: Iterable[Mapping[str, Any]]) -> int:
        """A ``pending`` line for every cell (``key`` plus its fields) with no line yet; returns how many."""

        known = self.latest()
        added = 0
        for cell in cells:
            if cell["key"] not in known:
                self.append(cell["key"], PENDING, **{k: v for k, v in cell.items() if k != "key"})
                added += 1
        return added

    def release_unknown(self, note: str) -> list[str]:
        """The owner's decision for cells left ``running``: they become ``failed`` so ``--retry-missing`` may run them."""

        released = []
        for line in self.unknown():
            fields = {k: v for k, v in line.items() if k not in ("key", "status", "at")}
            self.append(line["key"], FAILED, **{**fields, "error": note, "released_from": RUNNING})
            released.append(line["key"])
        return released
