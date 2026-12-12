"""The CONT-4 pass rule (plan block ``pass_rule``, ``inconclusive``, ``otherwise``) applied to the owner's answers.

``tally_pairs`` and ``tally_singles`` read the rated sheet and answer file with their keys; ``check_verdict`` applies P1 and
G1 to G6. Reach answers are read by ``tally_reach`` for description only: ``check_verdict`` takes no reach argument, so they
cannot enter it. Nothing here writes a sheet; an agent never fills one.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from tools.qualification.cont3_svi_ref import verdict as base
from tools.qualification.cont3_svi_ref.verdict import PairTally

PASS, INCONCLUSIVE, NOT_SHOWN = base.PASS, base.INCONCLUSIVE, base.NOT_SHOWN
MIN_COMPLETE_PAIRS = 7
SINGLE_QUESTIONS = ("same_person", "natural")
VALUES = ("yes", "partly", "no")
A, B = "a", "b"


def tally_pairs(sheet: Path, key_file: Path) -> PairTally:
    """The five-question sheet: wins per arm per question; a pair is complete when all five are answered."""

    return base.tally_pairs(sheet, key_file)


def tally_singles(answers: Path, key_file: Path) -> dict[str, dict[str, dict[str, int]]]:
    """``arm -> question -> {yes, partly, no}`` from the single-clip sitting's answer file."""

    key = json.loads(key_file.read_text(encoding="utf-8"))["key"]
    counts: dict[str, dict[str, dict[str, int]]] = {}
    for answer in json.loads(answers.read_text(encoding="utf-8")).get("answers", []):
        arm = key[answer["item_id"]]["arm"]
        bucket = counts.setdefault(arm, {q: dict.fromkeys(VALUES, 0) for q in SINGLE_QUESTIONS})
        for question in SINGLE_QUESTIONS:
            value = answer["values"].get(question)
            if value is None:
                continue
            if value not in VALUES:
                raise ValueError(
                    f"{answer['item_id']} {question}: {value!r} is not yes, partly or no"
                )
            bucket[question][value] += 1
    return counts


def single_item_count(key_file: Path) -> int:
    return len(json.loads(key_file.read_text(encoding="utf-8"))["key"])


def single_answer_count(answers: Path) -> int:
    return len(json.loads(answers.read_text(encoding="utf-8")).get("answers", []))


def tally_reach(sheet: Path, key_file: Path) -> dict[str, dict[str, int]]:
    """Reach pairs, motion and keep only: ``question -> {a, b, same}``. Described, never part of the verdict."""

    import csv

    key = json.loads(key_file.read_text(encoding="utf-8"))["key"]
    result = {q: {A: 0, B: 0, "same": 0} for q in ("motion", "keep")}
    with sheet.open(newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            for question, bucket in result.items():
                value = (row.get(f"{question}_better") or "").strip()
                if value.lower() in ("tie", "same"):
                    bucket["same"] += 1
                elif value.upper() in ("A", "B"):
                    bucket[key[row["case_id"]][value.upper()]] += 1
    return result


@dataclass
class Verdict:
    outcome: str
    #: line name -> (holds, miss); ``miss`` is how many answers would have to change for it to hold (0 when it does).
    lines: dict[str, tuple[bool, int]] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)


def _single(
    singles: Mapping[str, Mapping[str, Mapping[str, int]]], arm: str, question: str, value: str
) -> int:
    return int(singles.get(arm, {}).get(question, {}).get(value, 0))


def check_verdict(
    pairs: PairTally, singles: Mapping[str, Mapping[str, Mapping[str, int]]]
) -> Verdict:
    """P1 and G1 to G6, then the three inconclusive cases, then PASS or NOT SHOWN (the plan block, word for word)."""

    wa, wb = pairs.w("same_person", A), pairs.w("same_person", B)
    yes_b = _single(singles, B, "same_person", "yes")
    no_b = _single(singles, B, "same_person", "no")
    natural_no_b = _single(singles, B, "natural", "no")
    p1_miss = max(0, 6 - wb, wa - 1)
    guards = {
        "G1 artifacts": max(0, pairs.w("artifacts", A) - pairs.w("artifacts", B) - 1),
        "G2 anatomy": max(0, pairs.w("anatomy", A) - pairs.w("anatomy", B) - 2),
        "G3 motion": max(0, pairs.w("motion", A) - pairs.w("motion", B) - 2),
        "G4 keep": max(0, pairs.w("keep", A) - pairs.w("keep", B)),
        # one "no" turned into a "yes" mends both halves, so the shortfall is the larger of the two
        "G5 same person, single": max(max(0, 5 - yes_b), max(0, no_b - 1)),
        "G6 natural, single": max(0, natural_no_b - 2),
    }
    verdict = Verdict(NOT_SHOWN, {"P1 same person": (p1_miss == 0, p1_miss)})
    verdict.lines.update({name: (miss == 0, miss) for name, miss in guards.items()})
    p1 = p1_miss == 0
    failing = [name for name, miss in guards.items() if miss]
    near_p1 = (wb == 5 and wa <= 1) or (wb >= 6 and wa == 2)
    if pairs.complete < MIN_COMPLETE_PAIRS:
        verdict.outcome = INCONCLUSIVE
        verdict.reasons.append(f"only {pairs.complete} complete pairs (need {MIN_COMPLETE_PAIRS})")
    elif p1 and not failing:
        verdict.outcome = PASS
    elif not failing and near_p1:
        verdict.outcome = INCONCLUSIVE
        verdict.reasons.append(
            f"same person misses by one answer (w(B) {wb}, w(A) {wa}); every guard holds"
        )
    elif p1 and len(failing) == 1 and guards[failing[0]] == 1:
        verdict.outcome = INCONCLUSIVE
        verdict.reasons.append(f"{failing[0]} misses by exactly one answer; same person holds")
    return verdict
