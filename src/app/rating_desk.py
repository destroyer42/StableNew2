"""PC-CATCH-UP: To Rate on the PC - the open sets the phone shows, answered at the desk with the same questions.

A set is judged from the copies made for the phone: they have a meaningless name and no metadata, so a blind sitting
stays blind here too. Answers go through the same ``apply_answers`` as a phone's submission. What was answered is noted
in ``<folder>/desk/``; the phone sync worker reads the note and shows the set as done on the phone at its next step.

Everything here reads or writes files: not on the Tk thread. ``SetAnswers`` alone is plain memory.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.app.review_gateway_protocol import utc_now, utc_text
from src.utils.atomic_io import atomic_write_bytes
from src.video.movement_setup import FORM as SETUP_FORM
from src.video.video_eval_rating_task import (
    RatingConflict,
    RatingSpec,
    apply_answers,
    follow_up_spec,
    is_rated,
    load_rating_specs,
    register_rating_task,
)

log = logging.getLogger(__name__)

RENDITION = "r1"
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})
#: Where an open set is answered: in the PC's window, in Today's ten, or (a drawing) on the phone only.
HERE, DAILY, PHONE = "here", "daily", "phone"
TIE, NONE_KEPT = "tie", "none"
#: The phone's answers arrive on the sync worker, the PC's own on another thread: one is judged and written at a time.
APPLYING = threading.Lock()
Unit = tuple[str, str]


def copy_name(source: Path) -> str:
    """The name of the phone's copy of ``source``; it changes when the file does."""

    info = source.stat()
    named = f"{RENDITION}|{source}|{info.st_size}|{info.st_mtime_ns}".encode()
    suffix = ".webp" if source.suffix.lower() in IMAGE_SUFFIXES else ".mp4"
    return hashlib.sha256(named).hexdigest() + suffix


def _json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_bytes())
    except (OSError, ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


# --- what is open ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class OpenSet:
    spec: RatingSpec
    where: str


def _where(spec: RatingSpec) -> str:
    if spec.partial:
        return DAILY
    return PHONE if spec.data.get("form") == SETUP_FORM else HERE


def open_sets(folder: Path) -> list[OpenSet]:
    """The sets the phone shows as open, newest first as there."""

    found = [
        OpenSet(spec, _where(spec))
        for _path, spec, _error in load_rating_specs(folder)
        if spec is not None
        and _json(folder / "state" / f"{spec.task_id}.json").get("status") == "open"
        and not is_rated(spec)
    ]
    return sorted(found, key=lambda one: str(one.spec.data["created_at"]), reverse=True)


# --- the answers being given ----------------------------------------------------------------------------------------


class SetAnswers:
    """The answers of one sitting, by the phone's rules (``controls.js``, ``grid.js``); ``apply_answers`` checks again."""

    def __init__(self, spec: RatingSpec, draft: Mapping[str, Any] | None = None) -> None:
        self.spec = spec
        self.values: dict[Unit, dict[str, str]] = {unit: {} for unit in spec.units()}
        self.notes: dict[Unit, str] = dict.fromkeys(self.values, "")
        self.orders: dict[tuple[str, str], list[str]] = {}
        self._clips = {i["item_id"]: [c["clip_id"] for c in i.get("clips", [])] for i in spec.items}
        self._restore(draft or {})

    def criteria(self, unit: Unit) -> list[dict[str, Any]]:
        """What is asked of this unit: a clip-scoped ranking asks its order of the item, the rest of a picture."""

        if not self.spec.clip_scoped:
            return self.spec.criteria
        return [c for c in self.spec.criteria if (c.get("scope") == "clip") == bool(unit[1])]

    def options(self, item_id: str, criterion: Mapping[str, Any]) -> list[tuple[str, str]]:
        """``(value, label)`` of a criterion that is answered with one choice."""

        if criterion["type"] == "score":
            return [(str(score), str(score)) for score in range(1, 6)]
        if criterion["type"] == "enum":
            return [(o["value"], o["label"]) for o in criterion["options"]]
        item = next(i for i in self.spec.items if i["item_id"] == item_id)
        first, *others = [(c["clip_id"], c["label"]) for c in item["clips"]]
        return [first, (TIE, "Same"), *others]

    def give(self, unit: Unit, criterion_id: str, value: str) -> None:
        """``value`` empty takes the answer back."""

        values = self.values[unit]
        if value:
            values[criterion_id] = value
        else:
            values.pop(criterion_id, None)
        if self.spec.clip_scoped and unit[1]:
            if "reject" in values:
                values.pop("adherence", None)  # a rejected picture has no mark
            self._settle(unit[0], "rank")

    def kept(self, item_id: str) -> list[str]:
        clips = self._clips[item_id]
        if not self.spec.clip_scoped:
            return clips
        return [clip for clip in clips if "reject" not in self.values[(item_id, clip)]]

    def tap(self, item_id: str, criterion_id: str, clip_id: str) -> None:
        """Give a picture the next place, or take its place back; the last one left takes the last place."""

        order, kept = self.orders.setdefault((item_id, criterion_id), []), self.kept(item_id)
        if clip_id in order:
            order.remove(clip_id)
        elif clip_id in kept:
            order.append(clip_id)
            left = [clip for clip in kept if clip not in order]
            if len(left) == 1:
                order.append(left[0])
        self._settle(item_id, criterion_id)

    def tie(self, item_id: str, criterion_id: str) -> None:
        """All the same; not offered where pictures can be rejected, as on the phone."""

        self.orders[(item_id, criterion_id)] = []
        values = self.values[(item_id, "")]
        self.give((item_id, ""), criterion_id, "" if values.get(criterion_id) == TIE else TIE)

    def _settle(self, item_id: str, criterion_id: str) -> None:
        kept = self.kept(item_id)
        order = [c for c in self.orders.get((item_id, criterion_id), []) if c in kept]
        if self.spec.clip_scoped and len(kept) == 1:
            order = list(kept)
        self.orders[(item_id, criterion_id)] = order
        value = ">".join(order) if len(order) == len(kept) else ""
        if not kept:
            value = NONE_KEPT
        values = self.values[(item_id, "")]
        values.pop(criterion_id, None)
        if value:
            values[criterion_id] = value

    def complete(self, item_id: str) -> bool:
        if not self.spec.clip_scoped:
            required = self.spec.required()
            units = [unit for unit in self.values if unit[0] == item_id]
            return all(name in self.values[unit] for unit in units for name in required)
        if "rank" not in self.values[(item_id, "")]:
            return False
        item = next(i for i in self.spec.items if i["item_id"] == item_id)
        marked = any(c["criterion_id"] == "adherence" for c in self.spec.criteria)
        if not (marked and item.get("checklist")):
            return True
        return all("adherence" in self.values[(item_id, clip)] for clip in self.kept(item_id))

    def answered(self) -> int:
        return sum(self.complete(item["item_id"]) for item in self.spec.items)

    def payload(self) -> list[dict[str, Any]]:
        """What ``apply_answers`` takes; a unit with nothing said is left out."""

        return [
            {"item_id": unit[0], "clip_id": unit[1], "values": dict(values), "notes": note[:1000]}
            for unit, values in self.values.items()
            if (note := self.notes[unit].strip()) or values
        ]

    def draft(self) -> dict[str, Any]:
        orders = [[*where, order] for where, order in self.orders.items() if order]
        return {"answers": self.payload(), "orders": orders}

    def _restore(self, draft: Mapping[str, Any]) -> None:
        """Only what this set still asks; anything else in a draft is dropped."""

        types = {c["criterion_id"]: c["type"] for c in self.spec.criteria}
        try:
            for answer in draft.get("answers", []):
                unit = (answer["item_id"], answer["clip_id"])
                if unit not in self.values:
                    continue
                self.notes[unit] = str(answer["notes"])
                for criterion in self.criteria(unit):
                    name = criterion["criterion_id"]
                    value = answer["values"].get(name)
                    if types[name] == "rank":
                        allowed = [] if self.spec.clip_scoped else [TIE]
                    else:
                        allowed = [option for option, _label in self.options(unit[0], criterion)]
                    if value in allowed:
                        self.give(unit, name, value)
            for item_id, name, order in draft.get("orders", []):
                if (item_id, "") in self.values and types.get(name) == "rank":
                    self.orders[(item_id, name)] = list(dict.fromkeys(order))
                    self._settle(item_id, name)
        except (AttributeError, KeyError, TypeError, ValueError):
            log.warning("A half-answered rating set could not be read back whole")


# --- one set --------------------------------------------------------------------------------------------------------


def _draft_path(folder: Path, task_id: str) -> Path:
    return folder / "desk" / "drafts" / f"{task_id}.json"


def _open_set(folder: Path, task_id: str) -> RatingSpec:
    """The set as it is registered now. Raises ``RatingConflict`` when it is not open any more."""

    specs = {spec.task_id: spec for _path, spec, _error in load_rating_specs(folder) if spec}
    spec = specs.get(task_id)
    if spec is None:
        raise RatingConflict("unknown_task")
    if is_rated(spec) or _json(folder / "state" / f"{task_id}.json").get("status") != "open":
        raise RatingConflict("already_rated")
    return spec


def begin(folder: Path, task_id: str) -> SetAnswers:
    """The set with what was answered here before and not sent in."""

    return SetAnswers(_open_set(folder, task_id), _json(_draft_path(folder, task_id)))


def keep_draft(folder: Path, task_id: str, draft: Mapping[str, Any]) -> None:
    if note_mark(folder, task_id):
        return  # answered meanwhile
    path = _draft_path(folder, task_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(path, json.dumps(draft).encode("utf-8"))


def item_copies(folder: Path, spec: RatingSpec, item: Mapping[str, Any]) -> dict[str, Path | None]:
    """The phone's copy of each clip by clip id, the start picture under ``""``; ``None`` where there is none."""

    wanted = {clip["clip_id"]: clip["path"] for clip in item.get("clips", [])}
    if item.get("reference"):
        wanted = {"": item["reference"], **wanted}
    found: dict[str, Path | None] = {}
    for clip_id, value in wanted.items():
        try:
            path = folder / "cache" / copy_name(spec.path(value))
            found[clip_id] = path if path.is_file() else None
        except OSError:
            found[clip_id] = None
    return found


def register_follow_up(spec: RatingSpec, reveal: Sequence[Mapping[str, Any]], folder: Path) -> None:
    """The question that comes after the reveal, if the set has one. A failure is logged: the answers are written."""

    follow = follow_up_spec(spec, reveal)
    if follow is None:
        return
    try:
        register_rating_task(follow, folder)
    except (OSError, ValueError):
        log.warning("The follow-up question for %s could not be registered", spec.task_id)


def submit(folder: Path, task_id: str, answers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Write the answers into the set's own files and return the reveal tables.

    Raises ``RatingConflict`` with nothing written, or ``OSError``, after which the same answers can be sent again.
    """

    with APPLYING:
        spec = _open_set(folder, task_id)
        reveal = apply_answers(spec, answers)
    register_follow_up(spec, reveal, folder)
    note = {
        "submission_id": str(uuid.uuid4()),
        "at": utc_text(utc_now()),
        "answers": answers,
        "reveal": reveal,
    }
    try:
        _draft_path(folder, task_id).unlink(missing_ok=True)
        atomic_write_bytes(_note_path(folder, task_id), json.dumps(note, indent=1).encode("utf-8"))
    except OSError:
        # The answers are written: the phone then learns of it at the next full send, some minutes later.
        log.warning("The note that %s was rated on the PC could not be written", task_id)
    return reveal


# --- for the phone sync worker --------------------------------------------------------------------------------------


def _note_path(folder: Path, task_id: str) -> Path:
    return folder / "desk" / f"{task_id}.json"


def note_mark(folder: Path, task_id: str) -> bytes:
    """Changes when the set was answered at the desk, so the worker does not wait for its next full send."""

    try:
        return str(_note_path(folder, task_id).stat().st_mtime_ns).encode()
    except OSError:
        return b""


def noted_submissions(folder: Path, task_id: str, known: Mapping[str, Any]) -> dict[str, Any]:
    """The set's submissions with the desk's own, so its answers count as unread and are read as a phone's are."""

    note = _json(_note_path(folder, task_id))
    if not {"submission_id", "at", "answers"} <= note.keys():
        return dict(known)
    outcome = {
        "reason": "",
        "reveal": note.get("reveal", []),
        "at": note["at"],
        "answers": note["answers"],
        "desk": True,
    }
    return {**known, str(note["submission_id"]): outcome}


__all__ = [
    "APPLYING",
    "DAILY",
    "HERE",
    "IMAGE_SUFFIXES",
    "OpenSet",
    "PHONE",
    "SetAnswers",
    "TIE",
    "begin",
    "copy_name",
    "item_copies",
    "keep_draft",
    "note_mark",
    "noted_submissions",
    "open_sets",
    "register_follow_up",
    "submit",
]
