"""Again with changes on a Storyboard take (PHONE-AGAIN-TAKES-2): one core for the phone and the desktop.

Tk-free.  The phone's Again sheet (``phone_control/clips._again_take``) and the desktop's *Re-run with tweaks* on a take
both resolve the operator's edits here (:func:`take_change`) and queue the remake through the same
``branch_take``: one more take of the same shot from the same start frame, never over the original.  A remake is
paired with the take it remakes, so the two are shown side by side and the owner keeps the original, the new take,
both or neither (:func:`mark_for_choice` -> the take marks).
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from src.controller.continue_clip import (
    ClipContinuation,
    branch_take,
    branched_take,
    find_clip_in_storyboards,
    inspect_continuation,
)
from src.controller.storyboard_submission_service import StoryboardSubmissionService
from src.state import remake_pairs
from src.video.motion_intent import compose_prompt, frames_for_duration
from src.video.sequence_plan import ROOT_PARENT
from src.video.storyboard_requests import ContinueResult
from src.video.storyboard_tree import StoryboardTree

log = logging.getLogger(__name__)

#: What may change on a take (the rest of a clip's settings need a single clip).
TAKE_CHANGE_KEYS = frozenset({"prompt", "motion", "negative", "duration_seconds", "seed"})
LENGTH_REFUSED = (
    "This take's length is set by its engine or driving clip; it cannot be changed here."
)

#: The four ways the owner can settle an original and its remake, and what each does to the two takes' marks:
#: ``(original's mark, remake's mark)``.  ``None`` leaves the original as it is (it was never marked).
CHOICES: dict[str, tuple[str, str]] = {
    "original": ("kept", "dropped"),
    "remake": ("dropped", "kept"),
    "both": ("kept", "kept"),
    "neither": ("dropped", "dropped"),
}


class TakeAgainRefused(ValueError):
    """The remake cannot be made as asked; the message says why, in words for the operator."""


@dataclass(frozen=True)
class TakeChange:
    """What an Again on a take changes: ``prompt`` (whole, motion words included), ``motion``, ``negative``,
    ``frame_count``, ``seed`` (text; ``None`` draws a new one) and ``lines`` (what a summary says was changed)."""

    prompt: str | None = None
    motion: str | None = None
    negative: str | None = None
    frame_count: int | None = None
    seed: str | None = None
    lines: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        found: dict[str, Any] = {}
        if self.prompt is not None:
            found["prompt"] = self.prompt
            found["motion"] = self.motion
        if self.negative is not None:
            found["negative"] = self.negative
        if self.frame_count is not None:
            found["frame_count"] = self.frame_count
        found["lines"] = list(self.lines)
        return found


def take_change(
    clip: ClipContinuation, take: Any, values: Mapping[str, Any], *, seed: str | None = None
) -> TakeChange:
    """The remake the operator's ``values`` (keys of :data:`TAKE_CHANGE_KEYS`, already checked) ask for.

    Raises :class:`TakeAgainRefused` for a length a motion-driven or engine-fixed take cannot change.
    """

    prompt = motion = negative = None
    frame_count = None
    lines: list[str] = []
    scene = values.get("prompt") or clip.prompt
    phrase = values["motion"] if "motion" in values else clip.motion_phrase
    if values.get("prompt") or "motion" in values:
        prompt = compose_prompt(scene, phrase)
        motion = phrase
        lines.append(
            "Changed: "
            + (
                "prompt and motion words."
                if values.get("prompt") and "motion" in values
                else "prompt."
                if values.get("prompt")
                else "motion words."
            )
        )
    if values.get("negative"):
        negative = str(values["negative"])
        lines.append("Changed: negative prompt.")
    if "duration_seconds" in values:
        if clip.policy is None or take.motion is not None:
            raise TakeAgainRefused(LENGTH_REFUSED)
        frame_count = frames_for_duration(float(values["duration_seconds"]), clip.policy).frames
        lines.append(f"Length: {values['duration_seconds']:g} s.")
    return TakeChange(prompt, motion, negative, frame_count, seed, tuple(lines))


def remake_take(
    service: StoryboardSubmissionService,
    clip: ClipContinuation,
    change: TakeChange,
    *,
    admit: Callable[[list[Any]], Sequence[str]] | None = None,
    experimental_opt_in: bool = False,
) -> ContinueResult:
    """Queue the remake: a sibling take of the one that made ``clip`` with ``change`` applied."""

    return branch_take(
        service,
        clip,
        motion_phrase=str(change.motion or ""),
        seed=str(change.seed or ""),
        prompt=change.prompt,
        negative_prompt=change.negative,
        frame_count=change.frame_count,
        experimental_opt_in=experimental_opt_in,
        admit=admit,
    )


def take_of_job(
    service: StoryboardSubmissionService, job_id: str
) -> tuple[StoryboardTree, str] | None:
    """``(tree, take id)`` of the take whose current attempt is job ``job_id``; ``None`` for a root or no take."""

    found = find_clip_in_storyboards(service, job_id)
    if found is None or found[1] == ROOT_PARENT:
        return None
    return found


def remake_of(service: StoryboardSubmissionService, job_id: str) -> ClipContinuation | None:
    """The continuation of a take's clip (what an Again starts from), ``None`` when the clip is no take."""

    if take_of_job(service, job_id) is None:
        return None
    clip = inspect_continuation(service, job_id)
    branched_take(service, clip)
    return clip


def mark_for_choice(choice: str) -> tuple[str, str]:
    """``(original's mark, remake's mark)`` for ``original``, ``remake``, ``both`` or ``neither``."""

    try:
        return CHOICES[choice]
    except KeyError as error:
        raise TakeAgainRefused("Choose the original, the new take, both or neither.") from error


def mark_take(service: StoryboardSubmissionService, job_id: str, mark: str) -> bool:
    """Save ``mark`` (none, kept or dropped) on the take whose clip is job ``job_id``. ``False``: it is no take."""

    found = take_of_job(service, job_id)
    if found is None:
        return False
    tree, take_id = found
    service.store.save(tree.with_mark(take_id, mark))
    return True


def remember_remake(storyboard_id: str, original_take: str, remake_take: str) -> None:
    """Pair a remake the desktop queued with its original until the owner settles them (the phone pairs through its
    ledger).  The pairs are saved, so a restart keeps them (:mod:`src.state.remake_pairs`)."""

    remake_pairs.default_store().add(storyboard_id, original_take, remake_take)


def pending_remakes(storyboard_id: str) -> tuple[tuple[str, str], ...]:
    return tuple(
        (original, remake)
        for found, original, remake in remake_pairs.default_store().all()
        if found == storyboard_id
    )


def forget_remake(storyboard_id: str, original_take: str, remake_take: str) -> None:
    remake_pairs.default_store().forget(storyboard_id, original_take, remake_take)


def _pair_is_gone(service: StoryboardSubmissionService, pair: tuple[str, str, str]) -> bool:
    """The Storyboard or one of the two takes no longer exists, or none of a take's jobs does."""

    storyboard_id, *take_ids = pair
    root = service.store.root
    if not (root / f"{storyboard_id}.json").exists():
        return root.is_dir()  # a folder that is not there (a drive away) proves nothing
    takes = {take.take_id: take for take in service.store.load(storyboard_id).takes}
    if any(take_id not in takes for take_id in take_ids):
        return True
    repository = service.job_repository()
    return any(
        takes[take_id].attempts
        and all(repository.get_job(job_id) is None for job_id in takes[take_id].attempts)
        for take_id in take_ids
    )


def prune_remakes(service: StoryboardSubmissionService) -> None:
    """Forget the pairs nobody can settle any more.  A pair that cannot be checked is kept."""

    store = remake_pairs.default_store()
    for pair in store.all():
        try:
            gone = _pair_is_gone(service, pair)
        except (OSError, ValueError, KeyError, RuntimeError, sqlite3.Error) as error:
            log.debug("A remade take was not checked (%s)", type(error).__name__)
            continue
        if gone:
            store.forget(*pair)


def settle_takes(
    tree: StoryboardTree, original_take: str, remake_take: str, choice: str
) -> StoryboardTree:
    """``tree`` with the two takes marked for the owner's ``choice`` (the desktop compare window)."""

    original, remake = mark_for_choice(choice)
    return tree.with_mark(original_take, original).with_mark(remake_take, remake)


def settle(
    service: StoryboardSubmissionService, original_job: str, remake_job: str, choice: str
) -> None:
    """Apply the owner's ``choice`` to the two takes' marks (the desktop's compare window and tests; the phone settles
    each of the two clips as its decision arrives, with :func:`mark_take`)."""

    original, remake = mark_for_choice(choice)
    mark_take(service, original_job, original)
    mark_take(service, remake_job, remake)


__all__ = [
    "CHOICES",
    "LENGTH_REFUSED",
    "TAKE_CHANGE_KEYS",
    "TakeAgainRefused",
    "TakeChange",
    "mark_for_choice",
    "forget_remake",
    "mark_take",
    "pending_remakes",
    "prune_remakes",
    "remember_remake",
    "remake_of",
    "remake_take",
    "settle",
    "settle_takes",
    "take_change",
    "take_of_job",
]
