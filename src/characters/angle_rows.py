"""The angle pictures of a character as data (CTW-3): the angles, the checklist's facts and what can be pressed now.

Nothing here reads or writes a file. The walkthrough, the Character Training tab and the phone all draw ``actions``, so
they offer the same buttons in the same words.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import asdict, dataclass
from typing import Any

from src.characters.picture_rows import (
    FAILED,
    KEPT,
    KLEIN,
    LEFT,
    QWEN,
    TOOL_LABELS,
    count,
    items_of,
    state_of,
)
from src.characters.step_runs import StepRun
from src.generation_profiles.characters import Character, setup_missing, start_picture

STEP = "reference_sheet"
TRIES = 2
MORE = 4
ANGLES_NEEDED = 6
#: What a kept row says when its picture was gone before it could be stored as a view.
GONE = "gone"
OTHER_EDITOR = {KLEIN: QWEN, QWEN: KLEIN}

#: What can be pressed: a new set, the rest of a set, more of one angle, the failed ones again, another front picture.
MAKE, REST, MORE_OF, RETRY, REFERENCE = "make", "rest", "more", "retry", "reference"
#: Offered by a screen beside ``actions`` while a sitting waits; it queues nothing.
RATE = "rate"


@dataclass(frozen=True)
class Angle:
    angle_id: str
    label: str
    #: Inside a sentence: "4 more of the left side".
    named: str
    #: The head angle in the edit prompt.
    words: str
    #: The face match's group: a side view is never sorted by it.
    bucket: str


ANGLES = (
    Angle("front", "Front", "the front", "front view, face straight to the camera", "front"),
    Angle(
        "three_quarter_left",
        "Three-quarter left",
        "three-quarter left",
        "three-quarter view, head turned halfway to the left side of the picture",
        "three_quarter",
    ),
    Angle(
        "three_quarter_right",
        "Three-quarter right",
        "three-quarter right",
        "three-quarter view, head turned halfway to the right side of the picture",
        "three_quarter",
    ),
    Angle(
        "side_left",
        "Side left",
        "the left side",
        "side view in full profile, face pointing to the left side of the picture",
        "side",
    ),
    Angle(
        "side_right",
        "Side right",
        "the right side",
        "side view in full profile, face pointing to the right side of the picture",
        "side",
    ),
    Angle(
        "up",
        "Slightly up",
        "slightly up",
        "front view, chin raised a little, looking slightly up",
        "front",
    ),
    Angle(
        "down",
        "Slightly down",
        "slightly down",
        "front view, chin lowered a little, looking slightly down",
        "front",
    ),
)
BY_ID = {angle.angle_id: angle for angle in ANGLES}


@dataclass(frozen=True)
class Action:
    """One button. ``rows`` are the pictures it queues; a request names them, so it can only do what was shown."""

    act: str
    label: str
    text: str
    rows: tuple[str, ...] = ()
    angle: str = ""
    editor: str = ""

    def shown(self) -> dict[str, Any]:
        return {**asdict(self), "rows": list(self.rows)}


def rows_of(run: StepRun | None) -> Mapping[str, Mapping[str, Any]]:
    return run.rows if run is not None else {}


def angle_of(row_id: str) -> str:
    """Row ids are ``<angle>-<try>``."""

    return row_id.rpartition("-")[0]


def is_kept(row: Mapping[str, Any]) -> bool:
    return state_of(row) == KEPT and row.get("stored") != GONE


def approved(run: StepRun | None, character: Character) -> set[str]:
    """The angles with an approved picture: of the newest set once it has one, else the stored views."""

    kept = {angle_of(key) for key, row in rows_of(run).items() if is_kept(row)}
    return kept or {view.angle for view in character.views}


def gate_met(angles: Collection[str]) -> bool:
    return len(angles) >= ANGLES_NEEDED and all(ok for _label, ok in views_needed(angles))


def views_needed(angles: Collection[str]) -> tuple[tuple[str, bool], ...]:
    return (
        ("A three-quarter view from the left", "three_quarter_left" in angles),
        ("A three-quarter view from the right", "three_quarter_right" in angles),
        ("A side view", "side_left" in angles or "side_right" in angles),
    )


def table(run: StepRun) -> list[dict[str, Any]]:
    lines = []
    for angle in ANGLES:
        rows = {key: row for key, row in run.rows.items() if angle_of(key) == angle.angle_id}
        counts = count(rows)
        lines.append(
            {
                "label": angle.label,
                "made": counts.made,
                "kept": counts.kept,
                "rejected": counts.rejected,
            }
        )
    return lines


def new_front(run: StepRun | None, character: Character) -> bool:
    """Whether the character has another front picture than the one this set was made from."""

    front = start_picture(character)
    made_from = run.inputs.settings.get("front") if run is not None and run.rows else None
    return front is not None and made_from is not None and made_from != front.sha256


def _whole_set(label: str, why: str, editor: str) -> Action:
    rows = tuple(f"{angle.angle_id}-{n}" for angle in ANGLES for n in range(1, TRIES + 1))
    text = (
        f"{why}Queues {len(rows)} jobs with {TOOL_LABELS[editor]}: "
        f"{TRIES} tries of {len(ANGLES)} angles, from the front picture."
    )
    return Action(MAKE, label, text, rows, editor=editor)


def actions(run: StepRun | None, character: Character) -> list[Action]:
    """The buttons of this step now, the most useful one first. None while pictures are being made or rated."""

    if setup_missing(character):
        return []
    size = TRIES * len(ANGLES)
    if run is None or not run.rows:
        return [_whole_set(f"Make the {size} angle pictures", "", KLEIN)]
    counts = count(run.rows)
    if counts.queued or counts.sorting or counts.unrated:
        return []
    editor = run.inputs.recipe if run.inputs.recipe in OTHER_EDITOR else KLEIN
    if new_front(run, character):
        why = "The front picture was changed. "
        return [_whole_set("Make the angles from the new front picture", why, editor)]
    tool = TOOL_LABELS[editor]
    found = []
    left = tuple(key for key, row in run.rows.items() if state_of(row) == LEFT)
    if left:
        text = f"Queues {len(left)} jobs with {tool}."
        found.append(Action(REST, f"Make the {len(left)} angle pictures", text, left))
    failed = tuple(key for key, row in run.rows.items() if state_of(row) == FAILED)
    if failed:
        text = f"{len(failed)} pictures were not made. Queues {len(failed)} jobs with {tool}."
        found.append(Action(RETRY, f"Try the failed ones again ({len(failed)})", text, failed))
    kept = {angle_of(key) for key, row in run.rows.items() if is_kept(row)}
    if not kept and not left:
        other = OTHER_EDITOR[editor]
        why = "No picture was approved. "
        found.append(_whole_set(f"Try the other editor ({TOOL_LABELS[other]})", why, other))
        text = "A sharp front picture in even light gives better angles."
        found.append(Action(REFERENCE, "Choose a better front picture", text))
        return found
    busy = {angle_of(key) for key in (*left, *failed)}
    for angle in ANGLES:
        if angle.angle_id in kept | busy:
            continue
        have = sum(angle_of(key) == angle.angle_id for key in run.rows)
        rows = tuple(f"{angle.angle_id}-{have + n}" for n in range(1, MORE + 1))
        text = f"This angle has no approved picture. Queues {MORE} jobs with {tool}."
        label = f"Make {MORE} more of {angle.named}"
        found.append(Action(MORE_OF, label, text, rows, angle.angle_id))
    return found


def items(run: StepRun) -> dict[str, Mapping[str, Any]]:
    return {item["id"]: item for item in items_of(run.inputs.plan["items"], run.rows)}


__all__ = [
    "ANGLES",
    "ANGLES_NEEDED",
    "BY_ID",
    "GONE",
    "MAKE",
    "MORE",
    "MORE_OF",
    "OTHER_EDITOR",
    "REFERENCE",
    "REST",
    "RATE",
    "RETRY",
    "STEP",
    "TRIES",
    "Action",
    "Angle",
    "actions",
    "angle_of",
    "approved",
    "gate_met",
    "is_kept",
    "items",
    "new_front",
    "table",
    "views_needed",
]
