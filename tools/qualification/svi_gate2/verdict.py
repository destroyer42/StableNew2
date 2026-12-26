"""Gate 2's verdict rule for SVI 2.0 Pro against today's Continue (pure; written before the first clip).

The pass marks are CONT-6's, read from its frozen plan and not restated here.  The owner's addition: a challenger that
ties gate 2's identity answers but has fewer bad joins also passes.  Both rules read the owner's blind answers;
``tools.ident_score`` only sorts clips and never passes or fails anything.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

CONTROL, CHALLENGER = "today", "svi_pro"
#: Best first; the position is the rank.
IDENTITY = ("95_or_more", "85_to_94", "70_to_84", "under_70")
#: A join the owner did not call smooth.
BAD_JOINS = ("partly", "no")


def marks(answers: list[Mapping[str, str]], rule: Mapping[str, Any]) -> dict[str, Any]:
    """CONT-6's pass marks for one method over its four clips."""

    top = sum(a["identity"] == rule["identity_top"] for a in answers)
    forbidden = sum(a["identity"] in rule["identity_forbidden"] for a in answers)
    smooth = sum(a["joins"] == "yes" for a in answers)
    unnatural = sum(a["movement"] == "no" for a in answers)
    return {
        "top_identity": top,
        "forbidden_identity": forbidden,
        "smooth_joins": smooth,
        "bad_joins": sum(a["joins"] in BAD_JOINS for a in answers),
        "unnatural": unnatural,
        "passes": top >= rule["identity_top_min"]
        and forbidden == 0
        and smooth >= rule["join_yes_min"]
        and unnatural == 0,
    }


def gate2(
    pairs: Mapping[str, Mapping[str, Mapping[str, str]]], rule: Mapping[str, Any]
) -> dict[str, Any]:
    """``pairs`` is picture -> method -> answers.  Gate 2 needs every one of CONT-6's four pictures.

    Passes when the challenger (a) meets the pass marks and is better than today's Continue on identity (higher on at
    least three pictures, lower on none), or (b) is lower on no picture and has fewer bad joins (the owner's rule for a
    tie at the ceiling).
    """

    if len(pairs) != 4:
        raise ValueError(f"gate 2 needs the four CONT-6 pictures, not {len(pairs)}")
    control = [pair[CONTROL] for pair in pairs.values()]
    challenger = [pair[CHALLENGER] for pair in pairs.values()]
    ranks = [
        (IDENTITY.index(new["identity"]), IDENTITY.index(old["identity"]))
        for new, old in zip(challenger, control, strict=True)
    ]
    higher = sum(new < old for new, old in ranks)
    lower = sum(new > old for new, old in ranks)
    found = {CONTROL: marks(control, rule), CHALLENGER: marks(challenger, rule)}
    better = higher >= rule["better_min_higher"] and lower == 0
    by_marks = better and found[CHALLENGER]["passes"]
    by_tie = lower == 0 and found[CHALLENGER]["bad_joins"] < found[CONTROL]["bad_joins"]
    return {
        **found,
        "higher": higher,
        "lower": lower,
        "passed_by_marks": by_marks,
        "passed_by_tie_and_joins": by_tie,
        "gate_2": "pass" if by_marks or by_tie else "fail",
    }
