"""The CONT-3 pass rule (work package section 5) applied to the owner's answers; reads sheets, never writes them.

``tally_pairs`` counts ``w(X)`` per question from a rated ``pairwise.csv`` and its key (``Same`` counts for neither).
``screen_verdict`` applies P1 and G1 to G5: PASS, INCONCLUSIVE or NOT SHOWN. ``reference_matters`` is the follow-up B
against C rule. An agent never fills a sheet.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from tools.qualification.cont3_svi_ref.sittings import QUESTIONS, SAME_PERSON_VALUES

PASS, INCONCLUSIVE, NOT_SHOWN = "pass", "inconclusive", "not_shown"
MIN_COMPLETE_PAIRS = 7


@dataclass(frozen=True)
class PairTally:
    #: ``question -> {arm: wins}``; ``same`` counts the pairs answered Same.
    wins: dict[str, dict[str, int]]
    same: dict[str, int]
    complete: int
    pairs: int

    def w(self, question: str, arm: str) -> int:
        return self.wins[question].get(arm, 0)


def tally_pairs(sheet: Path, key_file: Path) -> PairTally:
    meta = json.loads(key_file.read_text(encoding="utf-8"))
    key = meta["key"]
    wins: dict[str, dict[str, int]] = {q: {} for q in QUESTIONS}
    same = dict.fromkeys(QUESTIONS, 0)
    complete = pairs = 0
    with sheet.open(newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            pairs += 1
            mapping = key[row["case_id"]]
            answered = 0
            for question in QUESTIONS:
                value = (row.get(f"{question}_better") or "").strip()
                if value.lower() in ("tie", "same"):
                    same[question] += 1
                    answered += 1
                elif value.upper() in ("A", "B"):
                    arm = mapping[value.upper()]
                    wins[question][arm] = wins[question].get(arm, 0) + 1
                    answered += 1
                elif value:
                    raise ValueError(f"{row.get('pair')} {question}: {value!r} is not A, B or Same")
            complete += answered == len(QUESTIONS)
    return PairTally(wins, same, complete, pairs)


def tally_same_person(answers: Path, key_file: Path) -> dict[str, dict[str, int]]:
    """``arm -> {yes, partly, no}`` from the single-clip sitting's answer file."""

    key = json.loads(key_file.read_text(encoding="utf-8"))["key"]
    counts: dict[str, dict[str, int]] = {}
    for answer in json.loads(answers.read_text(encoding="utf-8")).get("answers", []):
        arm = key[answer["item_id"]]["arm"]
        value = answer["values"]["still_same_person"]
        if value not in dict(SAME_PERSON_VALUES):
            raise ValueError(f"{answer['item_id']}: {value!r} is not yes, partly or no")
        bucket = counts.setdefault(arm, dict.fromkeys(dict(SAME_PERSON_VALUES), 0))
        bucket[value] += 1
    return counts


@dataclass
class Verdict:
    outcome: str
    lines: dict[str, tuple[bool, int]] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)


def screen_verdict(
    ab: PairTally, same_person: Mapping[str, Mapping[str, int]], *, a: str = "a", b: str = "b"
) -> Verdict:
    """P1, G1 to G5. Each guard line is ``(holds, miss)``: ``miss`` is how many answers short it is (0 when it holds)."""

    wa, wb = ab.w("same_person", a), ab.w("same_person", b)
    net = wb - wa
    no_a, no_b = same_person.get(a, {}).get("no", 0), same_person.get(b, {}).get("no", 0)
    yes_b = same_person.get(b, {}).get("yes", 0)
    guards = {
        "G1 artifacts": max(0, ab.w("artifacts", a) - ab.w("artifacts", b) - 1),
        "G2 anatomy": max(0, ab.w("anatomy", a) - ab.w("anatomy", b) - 2),
        "G3 motion": max(0, ab.w("motion", a) - ab.w("motion", b) - 2),
        "G4 keep": max(0, ab.w("keep", a) - ab.w("keep", b)),
        "G5 absolute": max(0, no_b - no_a) + max(0, 4 - yes_b),
    }
    verdict = Verdict(
        NOT_SHOWN, {"P1 same person": (wb >= 5 and net >= 4, max(0, 5 - wb, 4 - net))}
    )
    verdict.lines.update({name: (miss == 0, miss) for name, miss in guards.items()})
    p1 = verdict.lines["P1 same person"][0]
    failing = [name for name, miss in guards.items() if miss]
    if ab.complete < MIN_COMPLETE_PAIRS:
        verdict.outcome = INCONCLUSIVE
        verdict.reasons.append(f"only {ab.complete} complete pairs (need {MIN_COMPLETE_PAIRS})")
    elif not same_person.get(a) or not same_person.get(b):
        verdict.outcome = INCONCLUSIVE
        verdict.reasons.append("the single-clip sitting (G5) is not rated for both arms yet")
    elif p1 and not failing:
        verdict.outcome = PASS
    elif not failing and (net == 3 or (net >= 4 and wb < 5)):
        verdict.outcome = INCONCLUSIVE
        verdict.reasons.append(f"same person: w(B)={wb}, net {net}; every guard holds")
    elif p1 and len(failing) == 1 and guards[failing[0]] == 1:
        verdict.outcome = INCONCLUSIVE
        verdict.reasons.append(f"{failing[0]} misses by exactly one answer")
    return verdict


def reference_matters(bc: PairTally, *, b: str = "b", c: str = "c") -> bool:
    """The separate reference is shown to matter: same person w(B)-w(C) >= 3 and artifacts w(C)-w(B) <= 1."""

    return (
        bc.w("same_person", b) - bc.w("same_person", c) >= 3
        and bc.w("artifacts", c) - bc.w("artifacts", b) <= 1
    )
