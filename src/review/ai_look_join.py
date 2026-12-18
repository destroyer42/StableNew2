"""How often the worker's AI look agrees with the owner (SMART-REVIEW-200, slice SR200-5). Read-only.

Design: ``docs/work_packages/SMART-REVIEW-200_vision_review_preview.md`` section 5.3. An ``ai_look`` row
(``src/review/ai_looks.py``) and the owner's decision or saved inspection are joined by the picture's SHA-256, so a move
to ``_archive/`` does not break the join.

**Two questions, never mixed.** *Accuracy* uses held-back answers only: the owner rated those pictures without being able
to see the answer. Every other answer could be seen first, so it can only show *usefulness*: how often a named defect was
followed by a decision that says the same.

**What the owner's word means.** A saved inspection outranks a decision. A Delete names its reasons, and only those say
anything; a Delete for taste (``ugly``, ``duplicate``, ``prompt``, no reason) or a stage version set aside for another
says nothing about defects and is left out. A reasonless Keep, like a reasonless Delete, says nothing about defects.
A Keep with a named reason other than ``other`` is evidence that each defect category is absent, except one the owner
named on it. A Rework says what needs fixing and nothing about the rest.
"""

from __future__ import annotations

import math
import os
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from src.ai_assist.image_review import CATEGORIES, VERDICT_DEFECTIVE
from src.learning.decision_rates import decision_lane, decision_reasons
from src.learning.learning_record import is_set_aside
from src.review.ai_looks import (
    ARMS,
    OUTCOME_SUGGESTION,
    AiLook,
    read_looks,
)
from src.review.review_evidence import (
    DISPOSITION_CLEARED,
    DISPOSITION_HOLD,
    DISPOSITION_SOURCE,
    DISPOSITIONS,
    INSPECTION_CLEARED,
    INSPECTION_SOURCE,
    RATING_SOURCE,
    REVIEW_LANE,
    InspectionRecord,
    InspectionRecordError,
    _iter_rows,
    normalize_digest,
    parse_inspection_row,
)
from src.review.review_lists import REWORK_LANE

#: The table of design section 5.3. A reason that is not here (taste, prompt, the owner's own) names no defect.
REASON_CATEGORY: Mapping[str, str] = {
    "face": "Face",
    "eyes": "Face",
    "hands": "Hands",
    "anatomy": "Anatomy",
    "composition": "Composition",
    "artifacts": "Rendering artifact",
    "objects": "General / local issue",
    "background": "General / local issue",
}
_REWORK_CATEGORIES: Mapping[str, tuple[str, ...]] = {
    "fix_face": ("Face",),
    "fix_hands": ("Hands",),
    "fix_both": ("Face", "Hands"),
}
_ALL = frozenset(CATEGORIES)
#: The row of the per-category table for "does the picture have any defect".
ANY_DEFECT = "Any defect"
#: Keeping or cutting the look takes two weeks of looks. The rated rows OD-5 names as one option before setting
#: qualification gates are a separate matter: the report counts towards them and decides nothing with them.
RATED_TARGET = 200
DAYS_TARGET = 14


@dataclass(frozen=True, slots=True)
class OwnerWord:
    """What the owner said about a picture: the categories with a defect and the ones without. The rest is unknown."""

    defects: frozenset[str] = frozenset()
    absent: frozenset[str] = frozenset()

    @property
    def says_something(self) -> bool:
        return bool(self.defects or self.absent)

    def has(self, category: str) -> bool | None:
        if category == ANY_DEFECT:
            return True if self.defects else False if self.absent == _ALL else None
        return True if category in self.defects else False if category in self.absent else None


def word_of_inspection(record: InspectionRecord) -> OwnerWord:
    named = frozenset(finding.category for finding in record.findings) & _ALL
    return OwnerWord(named, _ALL - named)


def word_of_decision(metadata: Mapping[str, Any]) -> OwnerWord:
    """What one Keep, Delete or Rework row says about defects; an empty word is taste or "cannot tell"."""

    if is_set_aside(metadata):
        return OwnerWord()
    named = {
        REASON_CATEGORY[reason]
        for reason in decision_reasons(metadata)
        if reason in REASON_CATEGORY
    }
    verdict = metadata.get("review_disposition")
    if verdict == "discard":
        return OwnerWord(frozenset(named))
    if verdict == "rework" or decision_lane(metadata) == REWORK_LANE:
        lane = metadata.get(REVIEW_LANE)
        action = str(lane.get("action") or "") if isinstance(lane, Mapping) else ""
        named.update(_REWORK_CATEGORIES.get(action, ()))
        return OwnerWord(frozenset(named))
    if verdict == "retain" and set(decision_reasons(metadata)) - {"other"}:
        return OwnerWord(frozenset(named), _ALL - named)
    return OwnerWord()


def _moment(text: Any) -> datetime | None:
    """A recorded UTC time, with or without an offset; ``None`` when there is none."""

    try:
        found = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return found.replace(tzinfo=UTC) if found.tzinfo is None else found.astimezone(UTC)


@dataclass(slots=True)
class _Owner:
    """The owner's rows for one picture, in the order they were saved."""

    decisions: list[Mapping[str, Any]] = field(default_factory=list)
    inspection: InspectionRecord | None = None
    current_decision: Mapping[str, Any] | None = None
    #: A star rating was saved before the first decision, so a held-back answer was no longer hidden by then.
    stars_first: bool = False


def _read_owner(records_path: Path, wanted: frozenset[str]) -> dict[str, _Owner]:
    found: dict[str, _Owner] = {}
    for row in _iter_rows(records_path, strict_io=True):
        metadata = row["metadata"]
        source = metadata.get("source")
        if source not in (RATING_SOURCE, DISPOSITION_SOURCE, INSPECTION_SOURCE):
            continue
        digest = normalize_digest(metadata.get("artifact_sha256"))
        if digest not in wanted:
            continue
        owner = found.setdefault(digest, _Owner())
        if source == RATING_SOURCE:
            owner.stars_first = owner.stars_first or not owner.decisions
        elif source == DISPOSITION_SOURCE:
            if metadata.get("review_disposition") in (
                *DISPOSITIONS,
                DISPOSITION_CLEARED,
                DISPOSITION_HOLD,
            ):
                owner.current_decision = metadata
            if metadata.get("review_disposition") in DISPOSITIONS:
                owner.decisions.append(metadata)
        else:
            # The latest row stands, as in ``EvidenceIndex``: an undone or unreadable one leaves no inspection.
            try:
                record = parse_inspection_row(row)
                owner.inspection = None if record.verdict == INSPECTION_CLEARED else record
            except InspectionRecordError:
                owner.inspection = None
    return found


@dataclass(slots=True)
class CategoryScore:
    """Answers about one category where the owner's word settles it."""

    both_defect: int = 0
    only_ai: int = 0
    only_owner: int = 0
    both_clear: int = 0

    def add(self, ai: bool, owner: bool) -> None:
        if ai:
            self.both_defect += owner
            self.only_ai += not owner
        else:
            self.only_owner += owner
            self.both_clear += not owner

    @property
    def compared(self) -> int:
        return self.both_defect + self.only_ai + self.only_owner + self.both_clear

    @property
    def agreed(self) -> int:
        return self.both_defect + self.both_clear

    @property
    def ai_named(self) -> int:
        return self.both_defect + self.only_ai

    @property
    def owner_named(self) -> int:
        return self.both_defect + self.only_owner


@dataclass(slots=True)
class FlagRate:
    """Descriptive verdict rate among answered pictures with a current Keep or Delete, regardless of reasons."""

    pictures: int = 0
    flagged: int = 0


@dataclass(slots=True)
class ArmReport:
    """One model's answers. ``accuracy`` holds held-back pictures only; the ``shown`` numbers hold the others only."""

    arm: str
    outcomes: Counter[str] = field(default_factory=Counter)
    latencies_ms: list[int] = field(default_factory=list)
    accuracy: dict[str, CategoryScore] = field(
        default_factory=lambda: {name: CategoryScore() for name in (ANY_DEFECT, *CATEGORIES)}
    )
    #: Current final dispositions, split by visibility to expose the shown-answer confound.
    flag_rates: dict[str, dict[str, FlagRate]] = field(
        default_factory=lambda: {
            cohort: {disposition: FlagRate() for disposition in ("retain", "discard")}
            for cohort in ("all", "held_back", "shown")
        }
    )
    held_back: int = 0
    held_back_compared: int = 0
    held_back_unrated: int = 0
    #: Rated, but the owner's word says nothing about defects (taste, set aside, or a fix that names no category).
    held_back_taste: int = 0
    #: Star-rated before the decision: the answer was already readable, so the picture cannot measure accuracy.
    held_back_seen: int = 0
    #: Compared against an inspection, which is normally saved after the rating that ends the holding back.
    held_back_inspected: int = 0
    #: Defects named on pictures that were not held back, in pictures the owner decided after the look.
    shown_named: Counter[str] = field(default_factory=Counter)
    shown_followed: Counter[str] = field(default_factory=Counter)
    shown_pictures: int = 0
    shown_pictures_followed: int = 0

    @property
    def asked(self) -> int:
        return self.outcomes.total()

    def latency(self, percent: int) -> int | None:
        """Nearest-rank percentile of the answers that came back, in milliseconds."""

        if not self.latencies_ms:
            return None
        ordered = sorted(self.latencies_ms)
        return ordered[max(0, math.ceil(percent / 100 * len(ordered)) - 1)]


@dataclass(frozen=True, slots=True)
class LookSummary:
    """The arms, the UTC dates of the looks counted, and the held-back pictures the owner has rated (each picture once)."""

    arms: list[ArmReport]
    first: date | None = None
    last: date | None = None
    days_with_looks: int = 0
    held_back_rated: int = 0
    held_back_compared: int = 0

    @property
    def days_covered(self) -> int:
        """Calendar days from the first look to the last, both counted."""

        return (self.last - self.first).days + 1 if self.first and self.last else 0

    @property
    def enough(self) -> bool:
        return self.days_covered >= DAYS_TARGET


def _score_held_back(report: ArmReport, look: AiLook, owner: _Owner | None) -> str:
    """Count one held-back answer and say what became of it."""

    report.held_back += 1
    if owner is None or (not owner.decisions and owner.inspection is None):
        report.held_back_unrated += 1
        return "unrated"
    if owner.stars_first:
        report.held_back_seen += 1
        return "seen"
    # The first decision: a later one may have been made with the answer in view.
    word = (
        word_of_inspection(owner.inspection)
        if owner.inspection is not None
        else word_of_decision(owner.decisions[0])
    )
    if not word.says_something:
        report.held_back_taste += 1
        return "taste"
    report.held_back_compared += 1
    report.held_back_inspected += owner.inspection is not None
    named = {category for category, _region in look.findings}
    for category, score in report.accuracy.items():
        truth = word.has(category)
        if truth is not None:
            ai = look.verdict == VERDICT_DEFECTIVE if category == ANY_DEFECT else category in named
            score.add(ai, truth)
    return "compared"


def _score_shown(report: ArmReport, look: AiLook, owner: _Owner | None) -> None:
    named = {category for category, _region in look.findings}
    looked = _moment(look.looked_at)
    if not named or owner is None or looked is None:
        return
    # A decision made before the look was not helped by it.
    words = [
        word_of_decision(row)
        for row in owner.decisions
        if (decided := _moment(row.get("decided_at"))) is not None and decided > looked
    ][:1]
    inspection = owner.inspection
    if inspection is not None:
        reviewed = _moment(inspection.reviewed_at)
        if reviewed is not None and reviewed > looked:
            words.append(word_of_inspection(inspection))
    words = [word for word in words if word.says_something]
    if not words:
        return
    followed = named & frozenset().union(*(word.defects for word in words))
    report.shown_pictures += 1
    report.shown_pictures_followed += bool(followed)
    report.shown_named.update(named)
    report.shown_followed.update(followed)


def build_summary(
    records_path: str | os.PathLike[str], since: date | None = None, until: date | None = None
) -> LookSummary:
    """The looks made from ``since`` to ``until`` (UTC dates, both included), with one report per model arm in ``ARMS``
    order. The owner's rows are read whole. Raises ``OSError`` when the records exist but cannot be read."""

    path = Path(records_path)
    looks: list[AiLook] = []
    days: set[date] = set()
    for look in read_looks(path).values():
        moment = _moment(look.looked_at)
        if moment is None:
            continue
        day = moment.date()
        if (since is None or day >= since) and (until is None or day <= until):
            looks.append(look)
            days.add(day)
    owners = _read_owner(path, frozenset(look.file_sha256 for look in looks))
    reports = {arm: ArmReport(arm) for arm in ARMS}
    rated: set[str] = set()
    compared: set[str] = set()
    for look in looks:
        report = reports[look.arm]
        report.outcomes[look.outcome] += 1
        if look.outcome != OUTCOME_SUGGESTION:
            continue
        report.latencies_ms.append(look.latency_ms)
        owner = owners.get(look.file_sha256)
        # Latest saved decision is the current disposition, including a clear/hold/rework undo.
        # This is association, not accuracy or evidence that the answer caused the decision.
        if owner is not None and owner.current_decision is not None:
            decision = owner.current_decision
            disposition = decision.get("review_disposition")
            if (
                disposition in ("retain", "discard")
                and decision_lane(decision) != REWORK_LANE
                and not is_set_aside(decision)
            ):
                for cohort in ("all", "held_back" if look.held_back else "shown"):
                    rate = report.flag_rates[cohort][disposition]
                    rate.pictures += 1
                    rate.flagged += look.verdict == VERDICT_DEFECTIVE
        if not look.held_back:
            _score_shown(report, look, owner)
            continue
        became = _score_held_back(report, look, owner)
        if became != "unrated":
            rated.add(look.file_sha256)
        if became == "compared":
            compared.add(look.file_sha256)
    return LookSummary(
        list(reports.values()),
        min(days, default=None),
        max(days, default=None),
        len(days),
        len(rated),
        len(compared),
    )


def build_reports(records_path: str | os.PathLike[str]) -> list[ArmReport]:
    """The arm reports of every look on record."""

    return build_summary(records_path).arms


__all__: Sequence[str] = (
    "ANY_DEFECT",
    "DAYS_TARGET",
    "RATED_TARGET",
    "REASON_CATEGORY",
    "ArmReport",
    "CategoryScore",
    "FlagRate",
    "LookSummary",
    "OwnerWord",
    "build_reports",
    "build_summary",
    "word_of_decision",
    "word_of_inspection",
)
