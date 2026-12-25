"""The training pictures' rows as data (CHAR-TRAIN-3B1): one row for each picture of the plan, in the run's own record.

A row holds what happened to one planned picture: its tool, batch, job, file and hash, and the owner's answer. Its state
is worked out here from that and from job history; ``status`` is never saved. Nothing here reads or writes a file.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

BATCH = 25
KEEPS_NEEDED = 50
#: Training early is allowed from here, with a warning.
KEEPS_EARLY = 25
#: The tools a row can be made with. A second edit tool is one more line here and in ``picture_jobs.BUILDERS``.
KLEIN = "klein_edit"
QWEN = "qwen_edit"
TOOL_LABELS = {KLEIN: "Klein edit", QWEN: "Qwen edit"}

OFF = "off"
LEFT = "left"
QUEUED = "queued"
MADE = "made"
KEPT = "kept"
REJECTED = "rejected"
FAILED = "failed"

FRAMING_LABELS = {"close_up": "Close-up", "waist_up": "Waist-up", "body": "Body"}
VIEW_LABELS = {"front": "front", "three_quarter": "three-quarter", "side": "side"}
REASONS = {
    "face_off": "Face off",
    "bad_hands": "Bad hands",
    "blurry": "Blurry",
    "odd_body": "Odd body",
    "duplicate": "Duplicate",
}
#: A job is written to history moments after its row is reserved for it.
_JUST_QUEUED_SECONDS = 120
_FAILED_WORDS = {
    "failed": "The job failed.",
    "cancelled": "The job was cancelled.",
    "missing": "The job is no longer in job history.",
}

Row = Mapping[str, Any]


def state_of(row: Row) -> str:
    if row.get("off"):
        return OFF
    if row.get("verdict"):
        return KEPT if row["verdict"] == "keep" else REJECTED
    if row.get("file"):
        return MADE
    if not row.get("job"):
        return LEFT
    if row.get("error") or row.get("status") in _FAILED_WORDS:
        return FAILED
    return QUEUED


def failed_words(row: Row) -> str:
    return str(row.get("error") or _FAILED_WORDS.get(str(row.get("status")), "The job failed."))


def _seconds_between(earlier: Any, later: str) -> float:
    try:
        return (
            datetime.fromisoformat(later) - datetime.fromisoformat(str(earlier))
        ).total_seconds()
    except (TypeError, ValueError):
        return float(_JUST_QUEUED_SECONDS)


def with_status(rows: Mapping[str, Row], known: Mapping[str, str], now: str) -> dict[str, Row]:
    """The rows with ``status`` from job history. A job it does not know is missing, unless it was queued just now."""

    found: dict[str, Row] = {}
    for row_id, row in rows.items():
        if row.get("job") and not row.get("file"):
            status = known.get(str(row["job"]))
            if status is None:
                young = 0 <= _seconds_between(row.get("at"), now) < _JUST_QUEUED_SECONDS
                status = "queued" if young else "missing"
            row = {**row, "status": status}
        found[row_id] = row
    return found


@dataclass(frozen=True)
class Counts:
    planned: int = 0
    off: int = 0
    left: int = 0
    queued: int = 0
    #: Made and not put in To Rate yet, and waiting there for an answer.
    sorting: int = 0
    unrated: int = 0
    kept: int = 0
    rejected: int = 0
    failed: int = 0

    @property
    def made(self) -> int:
        return self.sorting + self.unrated + self.kept + self.rejected


def count(rows: Mapping[str, Row]) -> Counts:
    found = Counter(state_of(row) for row in rows.values())
    waiting = sum(1 for row in rows.values() if state_of(row) == MADE and row.get("task"))
    return Counts(
        len(rows),
        found[OFF],
        found[LEFT],
        found[QUEUED],
        found[MADE] - waiting,
        waiting,
        found[KEPT],
        found[REJECTED],
        found[FAILED],
    )


def items_of(
    items: Sequence[Mapping[str, Any]], rows: Mapping[str, Row]
) -> list[Mapping[str, Any]]:
    """The plan's pictures and those added later. A row's own ``item`` is what was really asked for (``picture_set``)."""

    planned = {item["id"] for item in items}
    found = [rows.get(item["id"], {}).get("item") or item for item in items]
    return [*found, *(row["item"] for key, row in rows.items() if key not in planned)]


def order(items: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The plan's pictures so that every batch has about the plan's mix of framings and head angles."""

    size = Counter((item["framing"], item["bucket"]) for item in items)
    seen: Counter[tuple[str, str]] = Counter()
    placed = []
    for index, item in enumerate(items):
        cell = (item["framing"], item["bucket"])
        placed.append(((seen[cell] + 0.5) / size[cell], index, item))
        seen[cell] += 1
    return [item for _place, _index, item in sorted(placed, key=lambda one: one[:2])]


def in_state(
    items: Sequence[Mapping[str, Any]], rows: Mapping[str, Row], *states: str
) -> list[Mapping[str, Any]]:
    return [item for item in order(items) if state_of(rows.get(item["id"], {})) in states]


def row_text(item: Mapping[str, Any]) -> str:
    view = f"{FRAMING_LABELS[item['framing']]}, {VIEW_LABELS[item['bucket']]}"
    return f"{view}: {item['clothes']}, {item['setting']}"


def table(items: Sequence[Mapping[str, Any]], rows: Mapping[str, Row]) -> list[dict[str, Any]]:
    """One line for each framing: the head angles planned, and how many were made, kept and rejected."""

    lines = []
    for framing, label in FRAMING_LABELS.items():
        group = [item for item in items if item["framing"] == framing]
        on = [item for item in group if state_of(rows.get(item["id"], {})) != OFF]
        views = Counter(item["bucket"] for item in on)
        counts = count({item["id"]: rows.get(item["id"], {}) for item in on})
        lines.append(
            {
                "label": label,
                "planned": len(on),
                "front": views["front"],
                "three_quarter": views["three_quarter"],
                "side": views["side"],
                "made": counts.made,
                "kept": counts.kept,
                "rejected": counts.rejected,
            }
        )
    return lines
