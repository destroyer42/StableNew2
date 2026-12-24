"""LEARN-PHONE-OPEN: finish the open Learning experiments from the phone (the ``learned`` control's open-work acts).

The Learned screen's "Finish or close N open experiment(s)" card lists experiments whose jobs ended and that were left
open. Five acts of the existing ``learned`` control (target the card, ``experiment`` the one acted on) finish them:

* ``rate`` (one experiment) and ``rate_all``: register an ordinary RG-170 ``scores`` sitting over the experiment's
  still-unrated pictures (``SittingBuilder``, the one LOOP-5a and P6 use: shuffled, the varied value kept off the
  phone), so it appears under More, To rate. Scores are applied by ``learning_rating`` through Learning's own
  ``LearningController.record_rating``; this module writes no rating and has no rating path of its own. A sitting
  whose pictures are all rated is followed by a new round over what is left (``learning.task_id_for(id, round)``).
* ``close`` and ``close_all``: write the session's ``closure`` block through ``experiment_outcome.close_experiment``
  (``src/learning/phone_open.py``). They are always confirmed (prepare, then confirm), never a ``queue`` step; closing
  one that still awaits ratings says it closes unrated.
* ``reopen``: take back a close made from the phone (``reopen_experiment``).

Every act names the evidence it was shown (``revision``), and one that changed since is refused in plain words.
Nothing is queued, generated or deleted, and no rating is computed here.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.app.phone_control import learning
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.review_gateway_protocol import ControlRequest
from src.learning import experiment_abandon as abandon
from src.learning import phone_experiment
from src.learning import phone_open as work
from src.learning.learning_digest import KIND_FINISH_OR_CLOSE, proposal_id_for
from src.utils import review_gateway_flags as gateway_flags
from src.video.video_eval_rating_task import RatingSpecError, is_rated, validate_spec

log = logging.getLogger(__name__)

#: The gateway feature the open-work block, its acts and the closed list need.
FEATURE = gateway_flags.LEARNING_OPEN
ACT_RATE = "rate"
ACT_RATE_ALL = "rate_all"
ACT_CLOSE = "close"
ACT_CLOSE_ALL = "close_all"
ACT_REOPEN = "reopen"
ACT_ABANDON = "abandon"  # LEARNED-1: close an open experiment as abandoned, finished or not
OPEN_ACTS = frozenset({ACT_RATE, ACT_RATE_ALL, ACT_CLOSE, ACT_CLOSE_ALL, ACT_REOPEN, ACT_ABANDON})
#: Never taken as a ``queue`` step (made while the PC was away): a close is always shown to the owner first.
CONFIRMED_ACTS = frozenset({ACT_CLOSE, ACT_CLOSE_ALL, ACT_ABANDON})

#: The phone's list of experiments; the rest are counted and left to the PC.
MAX_ITEMS = 60
RATE_OFFER = "offer"  # a sitting can be made for it now
RATE_SENT = "sent"  # its sitting is registered and not yet rated
RATE_PC = "pc"  # awaits ratings, but only the Learning tab can rate this kind of experiment
RATE_NONE = "none"
_SHOWN_NAMES = 5

SENT = "Sent to To rate. The pictures are prepared for the phone in a few minutes; then open it under More, To rate."
NO_PICTURES = (
    "There is no picture left to rate for that experiment (all are rated, or the files are gone)."
)
NOT_RATEABLE = "This kind of experiment is rated by its own review on the PC, in the Learning tab, not in To rate."


def _refused(why: str, code: str = "choice_unavailable") -> ActionRefused:
    return ActionRefused(code, result={"why": learning.plain(why, 300)})


@dataclass(frozen=True)
class OpenPlan:
    """What an open-work act would do: the phone's summary, what identifies it, and the write."""

    title: str
    lines: tuple[str, ...]
    identity: tuple[str, ...]
    apply: Callable[[str], Mapping[str, Any]]


@dataclass(frozen=True)
class Parts:
    store: Any
    records: Path
    folder: Path
    context: ControlContext


def parts(context: ControlContext) -> Parts:
    tab = getattr(getattr(context.app, "main_window", None), "learning_tab", None)
    store = getattr(tab, "experiment_store", None) or getattr(
        getattr(tab, "qualification_batch", None), "store", None
    )
    records = learning._records_path(context, tab) if tab is not None else context.records_path
    folder = learning.rating_folder(context)
    if store is None or records is None or folder is None:
        raise ActionRefused("control_unavailable")
    return Parts(store, Path(records), folder, context)


# -- the sittings --------------------------------------------------------------------------------------------------


def _status(folder: Path, task_id: str) -> str:
    try:
        document = json.loads((folder / "state" / f"{task_id}.json").read_bytes())
    except (OSError, ValueError):
        return ""
    return str(document.get("status") or "") if isinstance(document, dict) else ""


def open_task(found: Parts, experiment_id: str) -> str:
    """The experiment's newest sitting while the phone can still rate it (``""``: none, done or withdrawn).

    The sync worker marks a sitting done when it applies it; a sitting rated at the desk, or just now, is also done
    before it has noticed, so the Learning records are looked at for one that is not marked."""

    task_id, _round = learning.latest_task(found.folder, experiment_id)
    if not task_id or _status(found.folder, task_id) in ("done", "withdrawn"):
        return ""
    return "" if _sitting_done(found.folder, task_id, found.records) else task_id


def rate_state(item: work.OpenItem, task: str) -> str:
    if task:
        return RATE_SENT
    if item.state != work.STATE_AWAITING:
        return RATE_NONE
    if item.rateable:
        return RATE_OFFER
    if item.unrated and not item.left:
        return RATE_NONE  # its pictures are gone: closing is all that is left
    # A compatibility probe is sent from its Learning tests row, so the card does not say where it is rated.
    return RATE_NONE if item.study == "compatibility_probe" else RATE_PC


def _sitting_done(folder: Path, task_id: str, records: Path) -> bool:
    """The sitting is rated, at the desk or here: every picture has a Learning rating, or a probe its verdict."""

    try:
        spec = validate_spec(json.loads((folder / f"{task_id}.json").read_bytes()))
        return is_rated(spec)
    except (OSError, ValueError, RecursionError, RatingSpecError):
        return False


def register(found: Parts, item: work.OpenItem) -> tuple[str, bool]:
    """Register the sitting of one awaiting experiment: ``(task id, made now)``.

    A sitting still to be rated is left as it is. One that is fully rated is followed by the next round over the
    pictures it left. Raises ``ActionRefused`` when no picture is left to rate.
    """

    from src.learning import phone_experiment as phone

    task_id, number = learning.latest_task(found.folder, item.experiment_id)
    if task_id and not _sitting_done(found.folder, task_id, found.records):
        return task_id, False
    following = number + 1
    if following >= learning.MAX_ROUNDS:
        raise _refused(NO_PICTURES)
    payload = found.store.load_session(item.experiment_id)
    if not isinstance(payload, dict):
        raise _refused(work.GONE)
    new_id = learning.task_id_for(item.experiment_id, following)
    builder = learning.SittingBuilder(
        found.context, found.folder, Path(found.store.root), found.records
    )
    try:
        made = builder.register(payload, new_id, own=phone.is_phone_test(payload))
    except (RatingSpecError, OSError, ValueError) as error:
        log.warning(
            "A Learning sitting was not registered from the phone (%s)", type(error).__name__
        )
        raise _refused(NO_PICTURES) from error
    if not made:
        raise _refused(NO_PICTURES)
    return new_id, True


# -- the section's block -------------------------------------------------------------------------------------------


def entry(item: work.OpenItem, found: Parts) -> dict[str, Any]:
    task = open_task(found, item.experiment_id)
    note = work.pictures_note(item.unrated, item.left) if item.state == work.STATE_AWAITING else ""
    label = f"{item.label}. {note}" if note else item.label
    return {
        "id": item.experiment_id,
        "name": learning.plain(item.name, 120),
        "state": item.state,
        "label": learning.plain(label, 120),
        "unrated": item.unrated,
        "revision": item.revision,
        "rate": rate_state(item, task),
        "task": task,
        "abandon": item.abandon,
    }


def card_block(survey: work.Survey, found: Parts) -> dict[str, Any]:
    """The finish-or-close card's ``open`` member: its experiments and the two bulk acts' revisions."""

    entries = [entry(item, found) for item in survey.items]
    offer = [
        item for item, row in zip(survey.items, entries, strict=True) if row["rate"] == RATE_OFFER
    ]
    finished = [
        item for item in survey.items if item.state == work.STATE_FINISHED and not item.abandon
    ]
    return {
        "awaiting": sum(item.state == work.STATE_AWAITING for item in survey.items),
        "finished": len(finished),
        "offer": len(offer),
        "rate_revision": work.plan_revision(offer),
        "close_revision": work.plan_revision(finished),
        "items": entries[:MAX_ITEMS],
        "more": max(len(entries) - MAX_ITEMS, 0),
    }


def closed_block(survey: work.Survey) -> list[dict[str, Any]]:
    return [
        {
            "id": item.experiment_id,
            "proposal": proposal_id_for(KIND_FINISH_OR_CLOSE),
            "name": learning.plain(item.name, 120),
            "date": item.closed_at[:10],
        }
        for item in survey.closed
    ]


# -- the acts ------------------------------------------------------------------------------------------------------


def _names(items: Sequence[work.OpenItem]) -> list[str]:
    shown = [f"{item.name}: {item.label}." for item in items[:_SHOWN_NAMES]]
    if len(items) > _SHOWN_NAMES:
        shown.append(f"And {len(items) - _SHOWN_NAMES} more.")
    return shown


def _history() -> abandon.HistoryLookup | None:
    return abandon.default_lookup()


def _item_of(store: Any, records: Path | None, experiment_id: str) -> work.OpenItem | None:
    return work.item_of(store, records, experiment_id, _history())


def _one(
    found: Parts,
    experiment_id: str,
    revision: str,
    lookup: Callable[..., work.OpenItem | None] = _item_of,
) -> work.OpenItem:
    item = lookup(found.store, found.records, experiment_id)
    if item is None:
        raise _refused(work.GONE)
    if item.revision != revision:
        raise _refused(work.CHANGED)
    return item


def plan(context: ControlContext, request: ControlRequest, written: Callable[[], None]) -> OpenPlan:
    """The act ``request`` names, checked against the experiments as they are now. Raises ``ActionRefused``."""

    params = request.params
    act = str(params.get("act"))
    if str(request.target.get("proposal") or "") != proposal_id_for(KIND_FINISH_OR_CLOSE):
        raise _refused("That card does not list open experiments.", "operation_unsupported")
    if act in CONFIRMED_ACTS and request.step == "queue":
        raise _refused(
            "Closing is confirmed on the PC's summary; it cannot wait for the PC.",
            "operation_unsupported",
        )
    found = parts(context)
    experiment = str(params.get("experiment") or "")
    revision = str(params.get("revision") or "")
    try:
        if act == ACT_REOPEN:
            return _reopen(found, experiment, written)
        if act in (ACT_RATE, ACT_CLOSE, ACT_ABANDON):
            if not experiment:
                raise ActionRefused("setting_invalid")
            if act in (ACT_CLOSE, ACT_ABANDON) and _closed_here(found, experiment):
                return _already_closed(experiment)
            if act == ACT_RATE:
                return _rate(found, _one(found, experiment, revision, work.rate_item_of), written)
            item = _one(found, experiment, revision)
            if act == ACT_ABANDON or item.abandon:
                return _abandon(found, item, written)
            return _close(found, item, written)
        if act in (ACT_RATE_ALL, ACT_CLOSE_ALL):
            return _bulk(found, act, revision, written)
    except ActionRefused:
        written()  # the phone's list is out of date: send what is true now
        raise
    raise ActionRefused("setting_invalid")


def _closed_here(found: Parts, experiment_id: str) -> bool:
    payload = found.store.load_session(experiment_id)
    return isinstance(payload, dict) and bool(work.closed_from_phone(payload))


def _already_closed(experiment_id: str) -> OpenPlan:
    """A close repeated after the first one was done (a restart before it was answered) changes nothing."""

    def apply(_receipt: str) -> Mapping[str, Any]:
        return {"act": ACT_CLOSE, "message": "It was already closed."}

    return OpenPlan(
        "Close this experiment",
        ("It is already closed.",),
        (ACT_CLOSE, experiment_id, "closed"),
        apply,
    )


def _rate(found: Parts, item: work.OpenItem, written: Callable[[], None]) -> OpenPlan:
    if not item.unrated:
        raise _refused("That experiment is not waiting for ratings.", "operation_unsupported")
    if not item.left:
        raise _refused(NO_PICTURES)
    if not item.rateable:
        raise _refused(NOT_RATEABLE, "operation_unsupported")

    def apply(_receipt: str) -> Mapping[str, Any]:
        try:
            _task, made = register(found, item)
        finally:
            written()
        return {
            "act": ACT_RATE,
            "message": learning.plain(SENT if made else "It is already in To rate.", 300),
        }

    lines = (
        (
            f"Sends {item.name} to To rate: a review of its pictures, grouped by recipe.",
            "Your answers are saved as the checkpoint's probe verdict and replace an earlier one.",
        )
        if item.study == "compatibility_probe"
        else (
            f"Sends {item.name} to To rate: a blind sitting over its pictures without a rating.",
            "You are not told which value made which picture. Scores are saved as Learning ratings.",
        )
    )
    return OpenPlan(
        "Rate on the phone", lines, (ACT_RATE, item.experiment_id, item.revision), apply
    )


def _close(found: Parts, item: work.OpenItem, written: Callable[[], None]) -> OpenPlan:
    unrated = item.state == work.STATE_AWAITING

    def apply(_receipt: str) -> Mapping[str, Any]:
        try:
            result = work.close_one(
                found.store, found.records, item.experiment_id, item.revision, lookup=_history()
            )
        except work.OpenRefused as error:
            raise _refused(str(error)) from error
        finally:
            written()
        done = "It was already closed." if result == "already" else f"Closed {item.name}."
        return {
            "act": ACT_CLOSE,
            "message": learning.plain(f"{done} Undo is under Closed from the phone.", 300),
        }

    if unrated:
        lines = [
            f"{item.name} still awaits ratings: {item.unrated} picture(s) have no rating.",
            "Closing it now records it as insufficient evidence, closed by operator, unrated.",
        ]
        title = "Close without rating"
    else:
        lines = [f"Closes {item.name} as it stands: {item.label}."]
        title = "Close this experiment"
    lines.append(
        "No picture, rating or job is changed and nothing is deleted. Undo is under Closed from the phone."
    )
    return OpenPlan(title, tuple(lines), (ACT_CLOSE, item.experiment_id, item.revision), apply)


def _abandon(found: Parts, item: work.OpenItem, written: Callable[[], None]) -> OpenPlan:
    """LEARNED-1: close as abandoned. Needs no finished generation; records the decision with its reason."""

    def apply(_receipt: str) -> Mapping[str, Any]:
        try:
            result = work.abandon_one(
                found.store, found.records, item.experiment_id, item.revision, lookup=_history()
            )
        except work.OpenRefused as error:
            raise _refused(str(error)) from error
        finally:
            written()
        done = (
            "It was already closed." if result == "already" else f"Closed {item.name} as abandoned."
        )
        return {
            "act": ACT_ABANDON,
            "message": learning.plain(f"{done} Undo is under Closed from the phone.", 300),
        }

    lines = [
        f"Closes {item.name} as abandoned: {item.label}.",
        f"Recorded as a decision: {abandon.DEFAULT_REASON}.",
        "No picture, rating or job is changed and nothing is deleted. Undo is under Closed from the phone.",
    ]
    return OpenPlan(
        "Close as abandoned", tuple(lines), (ACT_ABANDON, item.experiment_id, item.revision), apply
    )


def _bulk(found: Parts, act: str, revision: str, written: Callable[[], None]) -> OpenPlan:
    survey = work.survey(found.store, found.records, _history())
    if act == ACT_RATE_ALL:
        chosen = [
            item
            for item in survey.items
            if rate_state(item, open_task(found, item.experiment_id)) == RATE_OFFER
        ]
    else:
        chosen = [
            item for item in survey.items if item.state == work.STATE_FINISHED and not item.abandon
        ]
    if not chosen:
        raise _refused("There is nothing left to do for these experiments.")
    if work.plan_revision(chosen) != revision:
        raise _refused(work.CHANGED)
    if act == ACT_RATE_ALL:
        return _rate_all(found, chosen, revision, written)
    return _close_all(found, chosen, revision, written)


def _rate_all(
    found: Parts, chosen: Sequence[work.OpenItem], revision: str, written: Callable[[], None]
) -> OpenPlan:
    def apply(_receipt: str) -> Mapping[str, Any]:
        sent = 0
        left: list[str] = []
        try:
            for item in chosen:
                try:
                    register(found, item)
                    sent += 1
                except ActionRefused:
                    left.append(item.name)
        finally:
            written()
        if not sent:
            raise _refused(NO_PICTURES)  # nothing was sent, so this is not done
        text = f"Sent {sent} experiment(s) to To rate. They are prepared for the phone in a few minutes."
        if left:
            text += f" {len(left)} had no picture left to rate."
        return {"act": ACT_RATE_ALL, "message": learning.plain(text, 300)}

    lines = (
        f"Sends {len(chosen)} experiment(s) to To rate, each a blind sitting of at most "
        f"{phone_experiment.SITTING_PICTURES} pictures without a rating.",
        *_names(chosen),
        "You are not told which value made which picture. Scores are saved as Learning ratings.",
        "Nothing is queued or generated.",
    )
    return OpenPlan(f"Send {len(chosen)} to To rate", lines, (ACT_RATE_ALL, revision), apply)


def _close_all(
    found: Parts, chosen: Sequence[work.OpenItem], revision: str, written: Callable[[], None]
) -> OpenPlan:
    def apply(_receipt: str) -> Mapping[str, Any]:
        try:
            result = work.close_finished(found.store, found.records, chosen, revision)
        except work.OpenRefused as error:
            raise _refused(str(error)) from error
        finally:
            written()
        text = f"Closed {len(result.closed) + len(result.already)} finished experiment(s)."
        if result.skipped:
            text += f" {len(result.skipped)} changed since the list and were left open."
        return {
            "act": ACT_CLOSE_ALL,
            "message": learning.plain(f"{text} Undo is under Closed from the phone.", 300),
        }

    lines = (
        f"Closes {len(chosen)} finished experiment(s) as they stand.",
        *_names(chosen),
        "Experiments that still await ratings are not closed.",
        "No picture, rating or job is changed and nothing is deleted. Undo is under Closed from the phone.",
    )
    return OpenPlan(f"Close {len(chosen)} finished", lines, (ACT_CLOSE_ALL, revision), apply)


def _reopen(found: Parts, experiment_id: str, written: Callable[[], None]) -> OpenPlan:
    if not experiment_id:
        raise ActionRefused("setting_invalid")
    payload = found.store.load_session(experiment_id)
    if not isinstance(payload, dict) or not work.closed_from_phone(payload):
        raise _refused(work.NOT_FROM_PHONE if isinstance(payload, dict) else work.GONE)

    def apply(_receipt: str) -> Mapping[str, Any]:
        try:
            result = work.reopen_one(found.store, experiment_id)
        except work.OpenRefused as error:
            raise _refused(str(error)) from error
        finally:
            written()
        text = "It is open again." if result == "reopened" else "It was already open."
        return {"act": ACT_REOPEN, "message": text}

    lines = ("Opens the experiment again; its ratings and pictures were never changed.",)
    return OpenPlan("Undo the close", lines, (ACT_REOPEN, experiment_id), apply)


__all__ = [
    "ACT_CLOSE",
    "ACT_CLOSE_ALL",
    "ACT_RATE",
    "ACT_RATE_ALL",
    "ACT_REOPEN",
    "FEATURE",
    "OPEN_ACTS",
    "OpenPlan",
    "card_block",
    "closed_block",
    "entry",
    "open_task",
    "parts",
    "plan",
    "rate_state",
    "register",
]
