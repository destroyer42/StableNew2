"""CLIP-REVIEW CR-5: what the owner's clip ratings add up to, for the Learning digest and What You Keep.

Design: ``docs/work_packages/CLIP-REVIEW_design.md`` section 7. Pure over the current ratings
(``src.review.clip_review.read_clip_reviews``: one per clip, its latest revision). Nothing here writes, averages the
categories into one score, or proposes anything. A blind sitting that covers the same clips lives in
``sitting_outcomes`` and is listed beside this, never merged into it.

* Per engine and workflow, per category: ``good`` out of rated. Under ``MIN_RATED`` rated clips the category reads
  ``NOT_ENOUGH``. An unset category is not rated, never good. Action counts ``achieved`` as good and names the
  ``partially_achieved`` ones.
* Best of group: tallied only inside one group, between the workflows that differed. A group whose clips all share one
  engine and workflow (a seed-only group) is not tallied. A pair shows from ``MIN_GROUPS`` groups up.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from src.review.clip_review import SavedClipRating, read_clip_reviews

#: A category with fewer rated clips than this reads "not enough yet".
MIN_RATED = 20
#: A pair of workflows is shown once it was decided in at least this many groups.
MIN_GROUPS = 8
NOT_ENOUGH = "not enough yet"
LIMITATION = "rated while seeing the model; not a controlled comparison"
UNKNOWN_ENGINE = "(job not found)"
UNKNOWN_WORKFLOW = "-"

#: Display order and names of the categories (the closed set of ``clip_review.CATEGORY_VALUES``).
CATEGORY_LABELS: Mapping[str, str] = {
    "motion": "Motion",
    "action": "Action",
    "prompt": "Prompt",
    "identity": "Same person",
}
_GOOD = {"motion": "good", "action": "achieved", "prompt": "good", "identity": "good"}
_PARTLY = "partially_achieved"


@dataclass(frozen=True)
class CategoryTally:
    category: str
    rated: int = 0
    good: int = 0
    #: Action only: rated clips that were partly achieved.
    partly: int = 0

    @property
    def text(self) -> str:
        label = CATEGORY_LABELS[self.category]
        if self.rated < MIN_RATED:
            return f"{label}: {NOT_ENOUGH} ({self.rated} rated)"
        extra = f", {self.partly} partly" if self.partly else ""
        return f"{label}: {self.good} of {self.rated} good{extra}"


@dataclass(frozen=True)
class ClipRatingRow:
    engine: str
    workflow: str
    #: Clips with any rating, each counted once by its latest revision.
    clips: int
    categories: tuple[CategoryTally, ...]

    @property
    def text(self) -> str:
        return "; ".join(tally.text for tally in self.categories)


@dataclass(frozen=True)
class GroupPair:
    """Two engine/workflow pairs that were set against each other inside groups."""

    first: str
    second: str
    first_wins: int
    second_wins: int

    @property
    def groups(self) -> int:
        return self.first_wins + self.second_wins

    @property
    def text(self) -> str:
        if self.first_wins == self.second_wins:
            return f"{self.first} and {self.second} each won {self.first_wins} of {self.groups} groups."
        if self.first_wins > self.second_wins:
            winner, loser, wins = self.first, self.second, self.first_wins
        else:
            winner, loser, wins = self.second, self.first, self.second_wins
        return f"{winner} beat {loser} in {wins} of {self.groups} groups."


@dataclass(frozen=True)
class ClipReviewReport:
    rows: tuple[ClipRatingRow, ...] = ()
    #: Pairs decided in ``MIN_GROUPS`` groups or more.
    pairs: tuple[GroupPair, ...] = ()
    #: Groups with a Best and at least two different workflows, and the seed-only ones left out.
    groups_tallied: int = 0
    seed_only_groups: int = 0

    def row(self, engine: str, workflow: str) -> ClipRatingRow | None:
        for found in self.rows:
            if (found.engine, found.workflow) == (engine, workflow):
                return found
        return None


def _key(row: SavedClipRating) -> tuple[str, str]:
    return row.engine or UNKNOWN_ENGINE, row.workflow_id or UNKNOWN_WORKFLOW


def label_of(key: tuple[str, str]) -> str:
    return f"{key[0]} / {key[1]}"


def _rows(ratings: Iterable[SavedClipRating]) -> tuple[ClipRatingRow, ...]:
    by_key: dict[tuple[str, str], list[SavedClipRating]] = {}
    for rating in ratings:
        if rating.categories:
            by_key.setdefault(_key(rating), []).append(rating)
    out = []
    for key, members in by_key.items():
        tallies = []
        for category in CATEGORY_LABELS:
            values = [m.categories[category] for m in members if category in m.categories]
            tallies.append(
                CategoryTally(
                    category,
                    len(values),
                    sum(1 for value in values if value == _GOOD[category]),
                    sum(1 for value in values if value == _PARTLY),
                )
            )
        out.append(ClipRatingRow(key[0], key[1], len(members), tuple(tallies)))
    return tuple(sorted(out, key=lambda r: (-r.clips, r.engine, r.workflow)))


def _pairs(
    ratings: Iterable[SavedClipRating],
) -> tuple[tuple[GroupPair, ...], int, int]:
    groups: dict[str, list[SavedClipRating]] = {}
    for rating in ratings:
        if rating.group:
            groups.setdefault(rating.group, []).append(rating)
    wins: dict[tuple[tuple[str, str], tuple[str, str]], list[int]] = {}
    tallied = seed_only = 0
    for members in groups.values():
        keys = {_key(m) for m in members}
        if len(keys) < 2:
            seed_only += 1
            continue
        best = [m for m in members if m.best is True]
        if len(best) != 1:
            continue  # no Best, or an ambiguous one: nothing was decided between them
        winner = _key(best[0])
        tallied += 1
        for other in keys - {winner}:
            first, second = sorted((winner, other))
            wins.setdefault((first, second), [0, 0])[0 if winner == first else 1] += 1
    pairs = [
        GroupPair(label_of(first), label_of(second), counts[0], counts[1])
        for (first, second), counts in wins.items()
        if sum(counts) >= MIN_GROUPS
    ]
    pairs.sort(key=lambda p: (-p.groups, p.first, p.second))
    return tuple(pairs), tallied, seed_only


def build_clip_review_report(ratings: Iterable[SavedClipRating]) -> ClipReviewReport:
    """Pure. ``ratings`` must already be one per clip (``read_clip_reviews``)."""

    held = list(ratings)
    pairs, tallied, seed_only = _pairs(held)
    return ClipReviewReport(_rows(held), pairs, tallied, seed_only)


def load_clip_review_report(records_path: str) -> ClipReviewReport:
    """Read the evidence file (read-only) and tally it. Raises ``OSError`` when it cannot be read."""

    return build_clip_review_report(read_clip_reviews(records_path).values())


__all__ = [
    "LIMITATION",
    "MIN_GROUPS",
    "MIN_RATED",
    "NOT_ENOUGH",
    "CategoryTally",
    "ClipRatingRow",
    "ClipReviewReport",
    "GroupPair",
    "build_clip_review_report",
    "label_of",
    "load_clip_review_report",
]
