"""LEARN-PHONE-OPEN: the open Learning experiments the phone can send to To rate, close, and reopen.

The Learning Digest's "Finish or close N open experiment(s)" card (``learning_digest._experiments``) lists experiments
whose jobs ended and that were left open. The phone shows that list and lets the owner finish them without the Learning
tab: an experiment that awaits ratings is sent to To rate (``src/app/phone_control/learning_open.py`` registers the
ordinary RG-170 sitting, answered through Learning's own ``record_rating``), and a finished one is closed.

This module is the pure Learning side, with no Tk, network or GPU, and no rating path of its own:

* Rating is offered only while an unrated picture's file still exists (``pictures_left``); otherwise only closing is.
* ``survey`` reads the saved sessions once and says, for each experiment the card offers, whether it still awaits
  ratings or finished, what the evidence is (a revision the phone names, so a stale tap is refused) and whether a
  sitting can be made for it. It uses the digest's own rule (``learning_digest.is_open_work``), so the phone's list is
  the card's list.
* ``close_one`` and ``close_finished`` write only the session's ``closure`` block through
  ``experiment_outcome.close_experiment`` (the Learning tab's Close button's own write), and ``reopen_one`` removes
  it through ``reopen_experiment``. No job, picture, rating, draft or repository is touched, and nothing is deleted.
  Each close is re-derived just before it is written: an experiment rated or changed since it was shown is skipped.
* A close made here carries the note ``CLOSE_NOTE``. The phone lists those closes (``closed_from_phone``) so each can
  be undone; it never reopens a close made at the desk.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from src.learning import experiment_abandon as abandon
from src.learning import phone_experiment as phone
from src.learning.experiment_outcome import (
    OUTCOME_AWAITING_RATINGS,
    ClosureRefused,
    ExperimentOutcome,
    close_experiment,
    closure_blocker,
    closure_of,
    derive_outcome,
    reopen_experiment,
)
from src.learning.learning_digest import ExperimentEntry, is_open_work
from src.learning.library_status import ratings_by_experiment

#: Every close made from the phone starts with this, so the phone can list (and only undo) its own.
MARK = "Closed from the phone"
CLOSE_NOTE = MARK + "."
CLOSE_NOTE_UNRATED = MARK + ", still unrated."
STATE_AWAITING = "awaiting"
STATE_FINISHED = "finished"
#: Unfinished, with a queued or running job in History: only "Close as abandoned" is offered.
STATE_RUNNING = "running"
#: The phone shows at most this many closed experiments to undo.
MAX_CLOSED = 10

GONE = "That experiment is not open any more, or its saved session is gone. Nothing was changed."
CHANGED = (
    "The ratings or results of that experiment changed since it was shown. "
    "Nothing was changed; look at the list again."
)
NOT_FROM_PHONE = "That experiment was not closed from the phone. Reopen it in the Learning tab, in the Experiment Library."
NOT_OFFERED = "That experiment is not one of the open experiments offered here."
PICTURES_GONE = "Its pictures are gone."


class OpenRefused(ValueError):
    """The act was not applied; the message is plain words for the phone and nothing was written."""


@dataclass(frozen=True)
class OpenItem:
    experiment_id: str
    name: str
    #: ``STATE_AWAITING`` (the study's own rule still needs ratings) or ``STATE_FINISHED`` (everything else).
    state: str
    #: The outcome in words, "Awaiting ratings (3 more needed)".
    label: str
    #: Generated, completed pictures with no saved rating.
    unrated: int
    #: The evidence the item was derived from (24 hex); an act names it and a changed one is refused.
    revision: str
    study: str
    #: A blind sitting can be made for it (an ordinary or local study with unrated picture files).
    rateable: bool
    #: Unrated pictures whose files still exist.
    left: int
    #: LEARNED-1: the saved plan never finished; the close offered is "Close as abandoned".
    abandon: bool = False


@dataclass(frozen=True)
class ClosedItem:
    experiment_id: str
    name: str
    closed_at: str


@dataclass(frozen=True)
class Survey:
    #: Awaiting ratings first, then by name, as the card lists them.
    items: tuple[OpenItem, ...]
    closed: tuple[ClosedItem, ...]


@dataclass(frozen=True)
class CloseResult:
    closed: tuple[str, ...]
    already: tuple[str, ...]
    skipped: tuple[tuple[str, str], ...]


def revision_of(outcome: ExperimentOutcome) -> str:
    """The 24 hex of the evidence fingerprint (``evd-`` and 24 hex)."""

    return outcome.fingerprint.removeprefix("evd-")[:24]


def plan_revision(items: Sequence[OpenItem]) -> str:
    """What a bulk act is about: the ids and evidence of the items it covers. Any change makes another revision."""

    covered = sorted((item.experiment_id, item.revision) for item in items)
    return hashlib.sha256(json.dumps(covered).encode()).hexdigest()[:24]


def pictures_left(payload: Mapping[str, Any], ratings: Mapping[str, Any]) -> int:
    """How many unrated pictures a sitting could still show: the sitting's own rule, their files existing."""

    return len(
        phone.sitting_pictures(
            payload,
            ratings,
            sys.maxsize,
            lambda ref: Path(ref).is_file(),
            completed_only=not phone.is_phone_test(payload),
        )
    )


def pictures_note(unrated: int, left: int) -> str:
    """What to add to an experiment that awaits ratings when some or all of its unrated picture files are gone."""

    if not unrated or left >= unrated:
        return ""
    return f"{left} can be rated." if left else PICTURES_GONE


def _item(
    experiment_id: str,
    name: str,
    payload: Mapping[str, Any],
    ratings: Mapping[str, Any],
    outcome: ExperimentOutcome,
) -> OpenItem | None:
    """The open item for one saved experiment, or ``None`` when the card does not offer it."""

    entry = ExperimentEntry(experiment_id, name, outcome, not closure_blocker(payload))
    if not is_open_work(entry):
        return None
    awaiting = outcome.code == OUTCOME_AWAITING_RATINGS
    left = pictures_left(payload, ratings) if outcome.unrated else 0
    return OpenItem(
        experiment_id,
        name,
        STATE_AWAITING if awaiting else STATE_FINISHED,
        outcome.label,
        int(outcome.unrated or 0),
        revision_of(outcome),
        outcome.study,
        rateable=not phone.sitting_blocker(payload) and left > 0,
        left=left,
    )


def rate_revision(payload: Mapping[str, Any], outcome: ExperimentOutcome) -> str:
    """The revision a ``rate`` act names for this experiment ("" when no sitting may be made for it).

    Any ended, open experiment of a study the sitting scores, or a compatibility probe, that still has unrated pictures,
    whatever its outcome: the card's list is narrower (it leaves out envelope studies, offers only the ones awaiting
    ratings and does not send a probe).
    """

    if phone.row_blocker(payload) or not int(outcome.unrated or 0):
        return ""
    return revision_of(outcome)


def rate_item_of(store: Any, records_path: Path | None, experiment_id: str) -> OpenItem | None:
    """One experiment as a ``rate`` act sees it: ``item_of``'s item, or one only the Learning tests list offers."""

    payload = store.load_session(experiment_id)
    if not isinstance(payload, dict) or not payload.get("current_experiment"):
        return None
    ratings = ratings_by_experiment(records_path).get(experiment_id, {})
    outcome = derive_outcome(payload, ratings)
    name = _name(store, experiment_id)
    found = _item(experiment_id, name, payload, ratings, outcome)
    if not rate_revision(payload, outcome):
        return found
    if found is not None:
        return replace(
            found, rateable=found.left > 0
        )  # a probe: the list sends it, the card does not
    left = pictures_left(payload, ratings)
    return OpenItem(
        experiment_id,
        name,
        STATE_AWAITING if outcome.code == OUTCOME_AWAITING_RATINGS else STATE_FINISHED,
        outcome.label,
        int(outcome.unrated or 0),
        revision_of(outcome),
        outcome.study,
        rateable=left > 0,
        left=left,
    )


def _order(item: OpenItem) -> tuple[Any, ...]:
    return (item.state != STATE_AWAITING, item.name.lower(), item.experiment_id)


def closed_from_phone(payload: Mapping[str, Any]) -> str:
    """When this session was closed from the phone (``""`` when it is open or was closed at the desk)."""

    block = closure_of(payload)
    if block is not None and str(block.get("note") or "").startswith((MARK, abandon.ABANDON_MARK)):
        return str(block["closed_at"])
    return ""


def _reconciled_item(
    experiment_id: str,
    name: str,
    raw: Mapping[str, Any],
    ratings: Mapping[str, Any],
    lookup: abandon.HistoryLookup | None,
) -> OpenItem | None:
    """LEARNED-1: the item for one session with its plan read against History.

    A saved plan still "queued" whose jobs are gone is offered as ended with "Close as abandoned"; one with a live job
    is offered as running, with the same act only.
    """

    payload = abandon.reconcile_payload(raw, lookup)
    outcome = derive_outcome(payload, ratings)
    stuck = payload != raw
    found = _item(experiment_id, name, payload, ratings, outcome)
    if found is not None:
        return replace(found, abandon=True, rateable=False, left=0) if stuck else found
    if outcome.closed or lookup is None or not abandon.is_live(raw, lookup):
        return None
    live = derive_outcome(raw, ratings)
    return OpenItem(
        experiment_id,
        name,
        STATE_RUNNING,
        "Still generating",
        0,
        revision_of(live),
        live.study,
        rateable=False,
        left=0,
        abandon=True,
    )


def survey(
    store: Any, records_path: Path | None, lookup: abandon.HistoryLookup | None = None
) -> Survey:
    """Every saved experiment the card offers, and the ones closed from the phone. Reads each session once."""

    handles = list(store.list_handles())
    names = {handle.experiment_id: handle.display_name for handle in handles}
    payloads: dict[str, dict[str, Any]] = {}
    for handle in handles:
        payload = store.load_session(handle.experiment_id)
        if isinstance(payload, dict) and payload.get("current_experiment"):
            payloads[handle.experiment_id] = payload
    ratings = ratings_by_experiment(records_path)
    # Closed for certain (one whose saved session cannot be read is still offered): nothing in History reopens it.
    done = {
        identity
        for identity, payload in payloads.items()
        if closure_of(payload) is not None
        and derive_outcome(payload, ratings.get(identity, {})).closed
    }
    lookup = abandon.asked_once(
        lookup, [payload for identity, payload in payloads.items() if identity not in done]
    )
    items: list[OpenItem] = []
    closed: list[ClosedItem] = []
    for identity, payload in payloads.items():
        if identity not in done:
            saved = ratings.get(identity, {})
            found = _reconciled_item(identity, names[identity], payload, saved, lookup)
            if found is not None:
                items.append(found)
        when = closed_from_phone(payload)
        if when:
            closed.append(ClosedItem(identity, names[identity], when))
    closed.sort(key=lambda item: item.closed_at, reverse=True)
    return Survey(tuple(sorted(items, key=_order)), tuple(closed[:MAX_CLOSED]))


def item_of(
    store: Any,
    records_path: Path | None,
    experiment_id: str,
    lookup: abandon.HistoryLookup | None = None,
) -> OpenItem | None:
    """One experiment as it is now (``None`` when it is not offered: closed, running, unknown or an envelope study)."""

    payload = store.load_session(experiment_id)
    if not isinstance(payload, dict) or not payload.get("current_experiment"):
        return None
    ratings = ratings_by_experiment(records_path).get(experiment_id, {})
    return _reconciled_item(experiment_id, _name(store, experiment_id), payload, ratings, lookup)


def _name(store: Any, experiment_id: str) -> str:
    for handle in store.list_handles():
        if handle.experiment_id == experiment_id:
            return str(handle.display_name)
    return experiment_id


def close_one(
    store: Any,
    records_path: Path | None,
    experiment_id: str,
    revision: str,
    *,
    now: datetime | None = None,
    lookup: abandon.HistoryLookup | None = None,
) -> str:
    """Close one experiment as it stands. Returns ``"closed"``, or ``"already"`` for one this phone already closed.

    Raises ``OpenRefused`` with nothing written when the experiment is not offered, changed since it was shown, or
    cannot be closed.
    """

    payload = store.load_session(experiment_id)
    if not isinstance(payload, dict) or not payload.get("current_experiment"):
        raise OpenRefused(GONE)
    if closed_from_phone(payload):
        return "already"
    ratings = ratings_by_experiment(records_path).get(experiment_id, {})
    found = _reconciled_item(experiment_id, _name(store, experiment_id), payload, ratings, lookup)
    if found is None:
        raise OpenRefused(NOT_OFFERED)
    if found.revision != revision:
        raise OpenRefused(CHANGED)
    if found.abandon:
        return abandon_one(store, records_path, experiment_id, revision, lookup=lookup, now=now)
    note = CLOSE_NOTE_UNRATED if found.state == STATE_AWAITING else CLOSE_NOTE
    try:
        close_experiment(store, experiment_id, payload, ratings, note=note, now=now)
    except ClosureRefused as error:
        raise OpenRefused(str(error)) from error
    return "closed"


def abandon_one(
    store: Any,
    records_path: Path | None,
    experiment_id: str,
    revision: str,
    *,
    lookup: abandon.HistoryLookup | None = None,
    reason: str = abandon.DEFAULT_REASON,
    now: datetime | None = None,
) -> str:
    """LEARNED-1: close one open experiment as abandoned, whether or not its generation finished.

    Returns ``"closed"``, or ``"already"`` for one already closed as abandoned. ``OpenRefused`` (nothing written) when
    the experiment is gone, closed otherwise, or its evidence changed since it was shown.
    """

    payload = store.load_session(experiment_id)
    if not isinstance(payload, dict) or not payload.get("current_experiment"):
        raise OpenRefused(GONE)
    if abandon.is_abandoned(payload):
        return "already"
    if closure_of(payload) is not None:
        raise OpenRefused(GONE)
    ratings = ratings_by_experiment(records_path).get(experiment_id, {})
    found = _reconciled_item(experiment_id, _name(store, experiment_id), payload, ratings, lookup)
    if found is None:
        raise OpenRefused(NOT_OFFERED)
    if found.revision != revision:
        raise OpenRefused(CHANGED)
    try:
        abandon.abandon_experiment(
            store, experiment_id, payload, ratings, lookup, reason=reason, now=now
        )
    except ClosureRefused as error:
        raise OpenRefused(str(error)) from error
    return "closed"


def stuck_items(
    store: Any,
    records_path: Path | None,
    experiment_ids: Sequence[str],
    lookup: abandon.HistoryLookup | None,
) -> list[OpenItem]:
    """The listed experiments that never finished and have no live job (what the PC's Close as abandoned acts on)."""

    found = (item_of(store, records_path, identity, lookup) for identity in experiment_ids)
    return [
        item for item in found if item is not None and item.abandon and item.state != STATE_RUNNING
    ]


def abandon_stuck(
    store: Any,
    records_path: Path | None,
    experiment_ids: Sequence[str],
    lookup: abandon.HistoryLookup | None,
    *,
    now: datetime | None = None,
) -> CloseResult:
    """Close each never-finished experiment of ``experiment_ids`` as abandoned (the phone's act, same rules)."""

    closed: list[str] = []
    already: list[str] = []
    skipped: list[tuple[str, str]] = []
    for item in stuck_items(store, records_path, experiment_ids, lookup):
        try:
            result = abandon_one(
                store, records_path, item.experiment_id, item.revision, lookup=lookup, now=now
            )
        except OpenRefused as error:
            skipped.append((item.experiment_id, str(error)))
            continue
        (already if result == "already" else closed).append(item.experiment_id)
    return CloseResult(tuple(closed), tuple(already), tuple(skipped))


def close_finished(
    store: Any,
    records_path: Path | None,
    plan: Sequence[OpenItem],
    expected: str,
    *,
    now: datetime | None = None,
) -> CloseResult:
    """Close the finished items of ``plan``, only if ``expected`` is still the plan's revision.

    Each is read again just before its close: one rated or changed since the plan is skipped, one this phone already
    closed (a repeated request) is counted as done. Experiments that still await ratings are never closed here.
    """

    covered = [item for item in plan if item.state == STATE_FINISHED and not item.abandon]
    if expected != plan_revision(covered):
        raise OpenRefused(CHANGED)
    ratings = ratings_by_experiment(records_path)
    closed: list[str] = []
    already: list[str] = []
    skipped: list[tuple[str, str]] = []
    for item in covered:
        payload = store.load_session(item.experiment_id)
        if not isinstance(payload, dict):
            skipped.append((item.experiment_id, GONE))
            continue
        if closed_from_phone(payload):
            already.append(item.experiment_id)
            continue
        saved = ratings.get(item.experiment_id, {})
        outcome = derive_outcome(payload, saved)
        if outcome.closed or revision_of(outcome) != item.revision:
            skipped.append((item.experiment_id, CHANGED))
            continue
        try:
            close_experiment(store, item.experiment_id, payload, saved, note=CLOSE_NOTE, now=now)
        except (ClosureRefused, OSError) as error:
            skipped.append((item.experiment_id, str(error) or type(error).__name__))
            continue
        closed.append(item.experiment_id)
    return CloseResult(tuple(closed), tuple(already), tuple(skipped))


def reopen_one(store: Any, experiment_id: str) -> str:
    """Take back a close made from the phone (the closure block only). Returns ``"reopened"`` or ``"already"``.

    Raises ``OpenRefused`` for a close made anywhere else.
    """

    payload = store.load_session(experiment_id)
    if not isinstance(payload, dict):
        raise OpenRefused(GONE)
    if closure_of(payload) is None:
        return "already"
    if not closed_from_phone(payload):
        raise OpenRefused(NOT_FROM_PHONE)
    try:
        reopen_experiment(store, experiment_id)
    except ClosureRefused as error:
        raise OpenRefused(str(error)) from error
    return "reopened"


__all__ = [
    "CHANGED",
    "CLOSE_NOTE",
    "CLOSE_NOTE_UNRATED",
    "GONE",
    "MARK",
    "MAX_CLOSED",
    "NOT_FROM_PHONE",
    "NOT_OFFERED",
    "PICTURES_GONE",
    "STATE_AWAITING",
    "STATE_FINISHED",
    "STATE_RUNNING",
    "ClosedItem",
    "CloseResult",
    "OpenItem",
    "OpenRefused",
    "Survey",
    "close_finished",
    "abandon_one",
    "abandon_stuck",
    "close_one",
    "closed_from_phone",
    "item_of",
    "pictures_left",
    "pictures_note",
    "plan_revision",
    "reopen_one",
    "revision_of",
    "stuck_items",
    "survey",
]
