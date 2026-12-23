"""CHAR-TRAIN-2B: the characters and their six training steps, read only, for the phone's ``characters`` section.

The PC's Character Training tab (CHAR-TRAIN-2A) reads the same ``CharacterShelf`` and ``StepRunStore``; this module only
words what they say. It writes nothing and starts nothing. A gateway that does not list ``characters`` gets nothing.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any, Final

from src.app.phone_control.plan import Section
from src.characters.step_runs import (
    DONE,
    FAILED,
    NOT_STARTED,
    RUNNING,
    WAITING,
    JobLookup,
    StepRunStore,
    StepView,
)
from src.generation_profiles.characters import (
    HIDDEN_NAME,
    CharacterShelf,
    hidden_in_sfw,
    start_picture,
)
from src.generation_profiles.store import ProfileStoreError

log = logging.getLogger(__name__)

#: The gateway feature the section needs.
FEATURE: Final = "characters"
STARTS_FEATURE: Final = "character_starts"
MAX_CHARACTERS: Final = 50
_LABELS: Final[Mapping[str, str]] = {
    NOT_STARTED: "Not started",
    RUNNING: "Running",
    WAITING: "Waiting for you",
    DONE: "Done",
    FAILED: "Failed",
    "cancelled": "Cancelled",
}


def _step(view: StepView) -> dict[str, Any]:
    unavailable = view.state == NOT_STARTED and bool(view.step.unavailable)
    return {
        "id": view.step.step_id,
        "title": view.step.title,
        "state": view.state,
        "label": "Not available yet" if unavailable else _LABELS.get(view.state, view.state),
        "detail": ("" if unavailable else view.detail)[:300],
        "available": not unavailable,
        "reason": view.step.unavailable[:200] if unavailable else "",
    }


def character_state(views: Sequence[StepView]) -> str:
    """One plain line for the list."""

    states = [view.state for view in views]
    if WAITING in states:
        return "Waiting for you"
    if RUNNING in states:
        return "Running"
    if FAILED in states:
        return "Needs a look"
    if all(state == DONE for state in states):
        return "All done"
    if states and states[0] != DONE:
        return "Set up"
    for view in views:
        if view.state != DONE:
            return f"Next: {view.step.title}"[:80]
    return "Set up"


def characters_body(
    shelf: CharacterShelf, lookup: JobLookup | None = None, mode: Any = None
) -> dict[str, Any]:
    """The ``characters`` section body. A character that cannot be read is left out, not guessed at."""

    runs = StepRunStore(shelf)
    found: list[dict[str, Any]] = []
    for character in shelf.list_latest()[:MAX_CHARACTERS]:
        try:
            views = runs.overview(character, lookup)
        except (ProfileStoreError, OSError) as exc:
            log.warning("characters section: %s left out: %s", character.character_id, exc)
            continue
        hidden = hidden_in_sfw(character, mode)
        found.append(
            {
                "id": character.character_id,
                "name": HIDDEN_NAME if hidden else (character.name or character.character_id)[:80],
                "done": sum(1 for view in views if view.state == DONE),
                "total": len(views),
                "state": character_state(views),
                "steps": [] if hidden else [_step(view) for view in views],
            }
        )
    return {"characters": found}


def character_starts_section(shelf: CharacterShelf | None = None, *, mode: Any = None) -> Section:
    """REFPACK-MOTION-LIB: each character's start picture by digest; the phone finds the reviewed picture with it."""

    found = [
        {
            "id": character.character_id,
            "name": (character.name or character.character_id)[:80],
            "sha256": reference.sha256,
        }
        for character in (shelf or CharacterShelf()).list_latest()[:MAX_CHARACTERS]
        if not hidden_in_sfw(character, mode)
        and (reference := start_picture(character)) is not None
    ]
    return Section("character_starts", {"starts": found})


def _lookup(repository: Any) -> JobLookup | None:
    """Job history as the step runs read it, from the job repository the phone stack already holds."""

    read = getattr(repository, "get_job_entries", None) or getattr(
        getattr(repository, "history_store", None), "get_job_entries", None
    )
    if not callable(read):
        return None

    def lookup(job_ids: Sequence[str]) -> Mapping[str, str]:
        return {job_id: entry.status.value for job_id, entry in read(list(job_ids)).items()}

    return lookup


def characters_section(
    shelf: CharacterShelf | None = None, *, repository: Any = None, mode: Any = None
) -> Section:
    return Section(
        "characters", characters_body(shelf or CharacterShelf(), _lookup(repository), mode)
    )


__all__ = [
    "FEATURE",
    "MAX_CHARACTERS",
    "STARTS_FEATURE",
    "character_starts_section",
    "character_state",
    "characters_body",
    "characters_section",
]
