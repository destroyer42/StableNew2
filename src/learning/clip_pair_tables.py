"""LEARN-PAIR P1c: what the owner kept, by kind of picture and recipe element (the Clip pairs pane and digest findings).

Design: ``docs/work_packages/LEARN-PAIR_picture_to_clip_preference_design.md`` section 3.6, and LEARNING section 3.27.
Pure over ``ClipPair`` values (P1a's join), the owner's verdicts and the current CR-2 clip ratings. It reads nothing,
writes nothing and proposes nothing. The CR-5 rules are reused by name (``clip_review_tallies``: ``MIN_RATED``,
``MIN_GROUPS``, ``NOT_ENOUGH``, ``LIMITATION``):

* a cell reads "not enough yet (n rated)" under ``MIN_RATED`` rated pictures (or rated clips for CR-2 Motion);
* a clip's rating counts once, by its latest revision; blind sittings never enter (the evidence reader only returns
  sighted ratings) and are listed beside, never merged;
* Best of group is tallied only inside one group, between recipes that differed, from ``MIN_GROUPS`` groups up; a
  seed-only group and a group with no or an ambiguous Best are left out;
* Keep and CR-2 Motion are shown apart, and pairs, categories and verdicts are never averaged into one score;
* clips that could not be joined, clips with no motion words and pairs known only by path are counted, not hidden, and
  an ``unknown`` bucket is shown as it is.

Closed values and counts only: no prompt text is in this module's output. ``redacted`` removes the labels that can name
a LoRA or a user-made preset (SFW mode).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from src.learning.clip_pair_summary import ClipVerdicts
from src.learning.clip_pairs import UNJOINED_REASONS, ClipPair
from src.learning.clip_review_tallies import LIMITATION as CR5_LIMITATION
from src.learning.clip_review_tallies import MIN_GROUPS, MIN_RATED, NOT_ENOUGH
from src.learning.framing_rules import UNKNOWN
from src.review.clip_review import SavedClipRating
from src.video.motion_presets import preset_by_id

#: The one limitation line that goes with every finding and with the pane (design 3.6).
PAIR_LIMITATION = (
    "chosen by you while seeing the model, for different pictures; not a controlled comparison"
)
BLIND_NOTE = "A blind sitting on the same clips is its own finding (sitting:), listed beside this and never mixed in."
PROPOSES_NOTHING = "This proposes nothing and adds no rating. Reading it writes nothing."
REDACTED = "[Hidden in SFW mode]"

ELEMENT_PRESET = "preset"
ELEMENT_WORKFLOW = "workflow"
ELEMENT_LENGTH = "length"
ELEMENT_HELPERS = "helpers"
ELEMENTS: Mapping[str, str] = {
    ELEMENT_PRESET: "Motion preset",
    ELEMENT_WORKFLOW: "Engine and workflow",
    ELEMENT_LENGTH: "Length",
    ELEMENT_HELPERS: "Helper set",
}
#: The elements whose values can name something the owner added (a LoRA, a preset): hidden in SFW mode.
_SENSITIVE_ELEMENTS = frozenset({ELEMENT_HELPERS})

NO_HELPERS = "no helpers"
WORDS_ONLY = "motion words only"
NO_MOTION_RECORD = "no motion record (older job)"
NO_WORKFLOW = "(workflow not recorded)"
NO_LENGTH = "length not recorded"
#: Seconds: the upper bound of each band, then the label.
_BANDS = ((3.0, "under 3 s"), (5.0, "3 to under 5 s"), (8.0, "5 to under 8 s"))
_LONG = "8 s or more"

REASON_TEXT: Mapping[str, str] = {
    "picture_identity": "no record of which picture",
    "picture_missing": "picture file gone",
    "picture_changed": "picture file changed since",
    "picture_unrecorded": "picture carries no StableNew record",
    "job_not_found": "picture's job not found",
    "no_txt2img_prompt": "no prompt found behind the picture",
    "snapshot_unreadable": "job record unreadable",
    "not_a_still_source": "not made from one still picture",
}
assert set(REASON_TEXT) == set(UNJOINED_REASONS)


# -- one recipe, as closed values -------------------------------------------------------------------------------------


def length_band(pair: ClipPair) -> str:
    seconds = pair.seconds
    if seconds is None and pair.frame_count and pair.fps:
        seconds = pair.frame_count / pair.fps
    if seconds is None or seconds <= 0:
        return NO_LENGTH
    for limit, label in _BANDS:
        if seconds < limit:
            return label
    return _LONG


def preset_value(pair: ClipPair) -> str:
    if pair.preset_id:
        return pair.preset_id
    return WORDS_ONLY if pair.has_motion_words else NO_MOTION_RECORD


def helper_value(pair: ClipPair) -> str:
    return ", ".join(sorted(set(pair.helper_ids))) or NO_HELPERS


def recipe_of(pair: ClipPair) -> tuple[str, str, str, str]:
    """The four elements of the clip's recipe: preset, workflow, length band, helper set."""

    return (
        preset_value(pair),
        pair.workflow_id or NO_WORKFLOW,
        length_band(pair),
        helper_value(pair),
    )


_ELEMENT_INDEX = {ELEMENT_PRESET: 0, ELEMENT_WORKFLOW: 1, ELEMENT_LENGTH: 2, ELEMENT_HELPERS: 3}


def _sensitive(element: str, value: str) -> bool:
    if element in _SENSITIVE_ELEMENTS:
        return value != NO_HELPERS
    if element == ELEMENT_PRESET:
        return value not in (WORDS_ONLY, NO_MOTION_RECORD) and preset_by_id(value) is None
    return False


# -- the report ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PairCell:
    """One picture kind against one value of one recipe element."""

    element: str
    value: str
    #: Distinct pictures tried with this value, and those that have any verdict (Keep, Delete or a CR-2 rating).
    tried: int
    rated: int
    kept: int
    #: Clips with a CR-2 Motion rating, and the ones rated good (a clip counts once, by its latest revision).
    motion_rated: int
    motion_good: int

    @property
    def keep_text(self) -> str:
        if self.rated < MIN_RATED:
            return f"{NOT_ENOUGH} ({self.rated} rated)"
        return f"kept {self.kept} of {self.rated} pictures"

    @property
    def motion_text(self) -> str:
        if self.motion_rated < MIN_RATED:
            return f"{NOT_ENOUGH} ({self.motion_rated} rated)"
        return f"Motion good in {self.motion_good} of {self.motion_rated} rated"

    @property
    def shown(self) -> bool:
        return self.rated >= MIN_RATED or self.motion_rated >= MIN_RATED

    def label(self, *, redacted: bool = False) -> str:
        return REDACTED if redacted and _sensitive(self.element, self.value) else self.value


@dataclass(frozen=True)
class KindBlock:
    """One kind of picture (``framing / subject count / orientation``) with its cells."""

    label: str
    clips: int
    pictures: int
    cells: tuple[PairCell, ...]

    @property
    def unknown(self) -> bool:
        return UNKNOWN in self.label.split(" / ")


@dataclass(frozen=True)
class RecipePair:
    """Two recipes that were set against each other inside groups."""

    first: tuple[str, str, str, str]
    second: tuple[str, str, str, str]
    first_wins: int
    second_wins: int

    @property
    def groups(self) -> int:
        return self.first_wins + self.second_wins

    def text(self, *, redacted: bool = False) -> str:
        def name(recipe: tuple[str, str, str, str]) -> str:
            parts = [
                REDACTED if redacted and _sensitive(element, recipe[index]) else recipe[index]
                for element, index in _ELEMENT_INDEX.items()
            ]
            return " / ".join(parts)

        first, second = name(self.first), name(self.second)
        if self.first_wins == self.second_wins:
            return f"{first} and {second} each won {self.first_wins} of {self.groups} groups."
        if self.first_wins > self.second_wins:
            return f"{first} beat {second} in {self.first_wins} of {self.groups} groups."
        return f"{second} beat {first} in {self.second_wins} of {self.groups} groups."


@dataclass(frozen=True)
class ClipPairReport:
    clips: int = 0
    joined: int = 0
    unjoined_reasons: Mapping[str, int] = field(default_factory=dict)
    #: Joined by path only: shown, never used as evidence.
    unverified_path: int = 0
    no_motion_words: int = 0
    #: Joined and verified, but not a single clip from one still picture (so not evidence).
    joined_not_evidence: int = 0
    evidence_clips: int = 0
    evidence_pictures: int = 0
    unknown_framing_clips: int = 0
    kinds: tuple[KindBlock, ...] = ()
    groups: tuple[RecipePair, ...] = ()
    groups_tallied: int = 0
    seed_only_groups: int = 0

    @property
    def unjoined(self) -> int:
        return self.clips - self.joined

    def summary_lines(self) -> tuple[str, ...]:
        """The honest holes and the rules, as plain sentences."""

        lines = []
        if self.clips:
            reasons = ", ".join(
                f"{REASON_TEXT.get(reason, reason)} {count}"
                for reason, count in self.unjoined_reasons.items()
                if count
            )
            lines.append(
                f"{self.unjoined} of {self.clips} clips could not be joined to their picture"
                + (f" ({reasons})." if reasons else ".")
            )
            lines.append(
                f"{self.no_motion_words} clips have no motion words recorded (older jobs)."
            )
            lines.append(f"{self.unverified_path} pairs are by path, not verified.")
            lines.append(
                f"Used here: {self.evidence_clips} clips from {self.evidence_pictures} pictures"
                + (
                    f"; {self.joined_not_evidence} more joined but are not single clips from one still."
                    if self.joined_not_evidence
                    else "."
                )
            )
            lines.append(
                f"Picture kind unknown for framing: {self.unknown_framing_clips} of {self.evidence_clips} clips"
                " (shown as unknown, never guessed)."
            )
        else:
            lines.append("No finished clips were found yet.")
        lines.append(f"Limitation: {PAIR_LIMITATION}.")
        lines.append(BLIND_NOTE)
        lines.append(PROPOSES_NOTHING)
        return tuple(lines)


# -- tallying --------------------------------------------------------------------------------------------------------


def current_ratings(ratings: Iterable[SavedClipRating]) -> dict[str, SavedClipRating]:
    """One rating per clip job: its latest revision (a row that names no job cannot be paired). A rating that
    was taken away is none."""

    latest: dict[str, SavedClipRating] = {}
    for rating in ratings:
        if not rating.job_id:
            continue
        held = latest.get(rating.job_id)
        if held is None or rating.revision >= held.revision:
            latest[rating.job_id] = rating
    return {job: rating for job, rating in latest.items() if rating.categories or rating.group}


class _Acc:
    __slots__ = ("kept", "motion", "motion_good", "rated", "tried")

    def __init__(self) -> None:
        self.tried: set[str] = set()
        self.rated: set[str] = set()
        self.kept: set[str] = set()
        self.motion = 0
        self.motion_good = 0


def _groups(
    pairs_by_job: Mapping[str, ClipPair], ratings: Mapping[str, SavedClipRating]
) -> tuple[tuple[RecipePair, ...], int, int]:
    groups: dict[str, list[tuple[SavedClipRating, tuple[str, str, str, str]]]] = defaultdict(list)
    for job_id, rating in ratings.items():
        pair = pairs_by_job.get(job_id)
        if rating.group and pair is not None:
            groups[rating.group].append((rating, recipe_of(pair)))
    wins: dict[tuple[tuple[str, ...], tuple[str, ...]], list[int]] = {}
    tallied = seed_only = 0
    for members in groups.values():
        recipes = {recipe for _rating, recipe in members}
        if len(recipes) < 2:
            seed_only += 1
            continue
        best = [recipe for rating, recipe in members if rating.best is True]
        if len(best) != 1:
            continue
        winner = best[0]
        tallied += 1
        for other in recipes - {winner}:
            first, second = sorted((winner, other))
            wins.setdefault((first, second), [0, 0])[0 if winner == first else 1] += 1
    found = [
        RecipePair(first, second, counts[0], counts[1])  # type: ignore[arg-type]
        for (first, second), counts in wins.items()
        if sum(counts) >= MIN_GROUPS
    ]
    found.sort(key=lambda pair: (-pair.groups, pair.first, pair.second))
    return tuple(found), tallied, seed_only


def build_clip_pair_report(
    pairs: Sequence[ClipPair],
    verdicts: ClipVerdicts,
    ratings: Iterable[SavedClipRating] = (),
) -> ClipPairReport:
    """Pure. ``ratings`` are the sighted CR-2 rows (``read_clip_reviews`` values); each clip counts once."""

    current = current_ratings(ratings)
    joined = [pair for pair in pairs if pair.joined]
    evidence = [
        pair for pair in joined if pair.teaches and pair.picture is not None and pair.picture_key
    ]
    cells: dict[tuple[str, str, str], _Acc] = defaultdict(_Acc)
    clips_of: Counter[str] = Counter()
    pictures_of: dict[str, set[str]] = defaultdict(set)
    for pair in evidence:
        assert pair.picture is not None
        label = pair.picture.label
        clips_of[label] += 1
        pictures_of[label].add(pair.picture_key)
        rating = current.get(pair.clip_job_id)
        motion = rating.categories.get("motion") if rating is not None else None
        any_verdict = verdicts.any(pair.clip_job_id) or rating is not None
        for element, value in zip(ELEMENTS, recipe_of(pair), strict=True):
            acc = cells[(label, element, value)]
            acc.tried.add(pair.picture_key)
            if any_verdict:
                acc.rated.add(pair.picture_key)
            if pair.clip_job_id in verdicts.kept:
                acc.kept.add(pair.picture_key)
            if motion:
                acc.motion += 1
                acc.motion_good += motion == "good"
    by_kind: dict[str, list[PairCell]] = defaultdict(list)
    for (label, element, value), acc in cells.items():
        by_kind[label].append(
            PairCell(
                element,
                value,
                len(acc.tried),
                len(acc.rated),
                len(acc.kept),
                acc.motion,
                acc.motion_good,
            )
        )
    order = {element: index for index, element in enumerate(ELEMENTS)}
    kinds = tuple(
        KindBlock(
            label,
            clips_of[label],
            len(pictures_of[label]),
            tuple(sorted(found, key=lambda c: (order[c.element], -c.tried, c.value))),
        )
        for label, found in sorted(
            by_kind.items(), key=lambda item: (-len(pictures_of[item[0]]), item[0])
        )
    )
    groups, tallied, seed_only = _groups({pair.clip_job_id: pair for pair in pairs}, current)
    return ClipPairReport(
        clips=len(pairs),
        joined=len(joined),
        unjoined_reasons={
            reason: sum(pair.reason == reason for pair in pairs if not pair.joined)
            for reason in UNJOINED_REASONS
        },
        unverified_path=sum(not pair.verified for pair in joined),
        no_motion_words=sum(not pair.has_motion_words for pair in pairs),
        joined_not_evidence=sum(pair.verified and not pair.teaches for pair in joined),
        evidence_clips=len(evidence),
        evidence_pictures=len({pair.picture_key for pair in evidence}),
        unknown_framing_clips=sum(
            pair.picture is not None and pair.picture.framing == UNKNOWN for pair in evidence
        ),
        kinds=kinds,
        groups=groups,
        groups_tallied=tallied,
        seed_only_groups=seed_only,
    )


__all__ = [
    "BLIND_NOTE",
    "CR5_LIMITATION",
    "ELEMENTS",
    "PAIR_LIMITATION",
    "PROPOSES_NOTHING",
    "REDACTED",
    "REASON_TEXT",
    "ClipPairReport",
    "KindBlock",
    "PairCell",
    "RecipePair",
    "build_clip_pair_report",
    "current_ratings",
    "length_band",
    "recipe_of",
]
