"""The stage I pass rule (design section 8, owner decision OD-ID3) applied to the owner's answers and the measurements.

``y(X)`` is the number of "Same person: Yes" for arm X of 12. An arm is a candidate only if every line holds:

* ``y(X) >= 8`` and ``y(X) >= y(A3)`` (A3 rated again in the same sitting);
* "Pose and setting" is Yes or Partly in at least 10 and "keep" is Yes in at least 6;
* the median change of the Lab chroma p95 against the A0 picture of the same cell is at most half of A3's median change
  (A3 changes of zero or less allow no increase at all);
* the median warm picture time is at most 180 s.

The pick is the candidate with the most keep Yes, then the most y, ties to the faster arm. An arm that is not a candidate but
holds both measured lines and misses exactly one answer line by exactly one answer is inconclusive, as is a sitting not fully
answered or an arm whose measurement is missing. With no candidate and nothing near, InstantID stays. An agent never fills a
sheet; the thresholds are the plan's.
"""

from __future__ import annotations

import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tools.qualification.char_lib_cls1 import idcheck
from tools.qualification.char_lib_cls1 import retry as cls1_retry
from tools.qualification.char_lib_cls1.verdict import INCONCLUSIVE, NONE, PICK, ArmTally, tally
from tools.qualification.ident_screen import plan as plan_mod

__all__ = [
    "INCONCLUSIVE",
    "NONE",
    "PICK",
    "ArmMeasures",
    "ArmTally",
    "Verdict",
    "measures",
    "stage_verdict",
    "tally",
]


@dataclass
class ArmMeasures:
    """What the run measured for one arm (``None`` when it could not be)."""

    chroma_change: float | None = None
    warm_seconds: float | None = None
    pictures: int = 0


@dataclass
class Verdict:
    outcome: str
    pick: str | None = None
    #: arm -> {line name: (holds, short by)}; a measured line's shortfall is 0 or 1 (miss).
    lines: dict[str, dict[str, tuple[bool, float]]] = field(default_factory=dict)
    candidates: list[str] = field(default_factory=list)
    near: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


def _rows(workdir: Path, screen_dir: Path, arm: str) -> list[dict[str, Any]]:
    folder = workdir if arm in ("Q1", "Q2", "K2") else screen_dir
    return [
        row
        for row in cls1_retry.merged_rows(folder, arm)
        if row.get("status") == "completed" and row.get("path") and Path(row["path"]).is_file()
    ]


def measures(
    plan: Mapping[str, Any], workdir: Path, screen_dir: Path, arms: Sequence[str]
) -> dict[str, ArmMeasures]:
    """Chroma change against A0 (same cell) and warm picture time for each arm in ``arms`` (read-only)."""

    control = {
        (r["character"], r["case"]): idcheck.measure(Path(r["path"]))["chroma_p95"]
        for r in _rows(workdir, screen_dir, str(plan["pass_rule"]["chroma_control"]))
    }
    result: dict[str, ArmMeasures] = {}
    for arm in arms:
        rows = _rows(workdir, screen_dir, arm)
        changes = [
            idcheck.measure(Path(r["path"]))["chroma_p95"] - control[(r["character"], r["case"])]
            for r in rows
            if (r["character"], r["case"]) in control
        ]
        warm = [float(r["wall_seconds"]) for r in rows if r.get("warm") and r.get("wall_seconds")]
        result[arm] = ArmMeasures(
            chroma_change=statistics.median(changes) if changes else None,
            warm_seconds=statistics.median(warm) if warm else None,
            pictures=len(rows),
        )
    return result


def stage_verdict(
    tallies: Mapping[str, ArmTally],
    measured: Mapping[str, ArmMeasures],
    rule: Mapping[str, Any],
    *,
    arms: Sequence[str],
    baseline_arms: Sequence[str],
    per_arm: int,
    skipped: Mapping[str, str] | None = None,
) -> Verdict:
    """Apply the rule to the arms that ran (``arms``); ``baseline_arms`` must be answered in full too (A3 is the yardstick).

    ``skipped`` maps an arm the run did not do (a file the runtime cannot see) to the reason; it is reported, never judged.
    """

    verdict = Verdict(INCONCLUSIVE)
    for arm, why in (skipped or {}).items():
        verdict.reasons.append(f"{arm} was not run: {why}")
    base_name = str(rule["at_least_baseline"])
    base = tallies.get(base_name, ArmTally())
    base_change = measured.get(base_name, ArmMeasures()).chroma_change
    unmeasured: list[str] = []
    for arm in arms:
        t, m = tallies.get(arm, ArmTally()), measured.get(arm, ArmMeasures())
        answer_short = {
            "same person Yes": max(0, int(rule["same_person_yes_min"]) - t.y),
            f"at least {base_name}": max(0, base.y - t.y),
            "pose and setting Yes or Partly": max(0, int(rule["pose_setting_ok_min"]) - t.pose_ok),
            "keep Yes": max(0, int(rule["keep_yes_min"]) - t.keep["yes"]),
        }
        lines: dict[str, tuple[bool, float]] = {
            name: (miss == 0, miss) for name, miss in answer_short.items()
        }
        measured_ok = True
        if m.chroma_change is None or base_change is None:
            unmeasured.append(f"{arm} chroma")
            measured_ok = False
        else:
            limit = float(rule["chroma_max_fraction_of_baseline"]) * max(base_change, 0.0)
            holds = m.chroma_change <= limit
            lines["chroma change vs A0"] = (holds, 0 if holds else m.chroma_change - limit)
            measured_ok &= holds
        if m.warm_seconds is None:
            unmeasured.append(f"{arm} warm time")
            measured_ok = False
        else:
            holds = m.warm_seconds <= float(rule["median_warm_seconds_max"])
            lines["median warm seconds"] = (
                holds,
                0 if holds else m.warm_seconds - float(rule["median_warm_seconds_max"]),
            )
            measured_ok &= holds
        verdict.lines[arm] = lines
        missed = [miss for miss in answer_short.values() if miss]
        if not missed and measured_ok:
            verdict.candidates.append(arm)
        elif len(missed) == 1 and missed[0] == 1 and measured_ok:
            verdict.near.append(arm)
    short = [
        name for name in (*arms, *baseline_arms) if tallies.get(name, ArmTally()).answered < per_arm
    ]
    if short:
        detail = ", ".join(
            f"{name} {tallies.get(name, ArmTally()).answered} of {per_arm}" for name in short
        )
        verdict.reasons.append(f"the sitting is not fully answered ({detail})")
        return verdict
    if unmeasured:
        verdict.reasons.append(f"not measured: {', '.join(unmeasured)}")
        return verdict
    if verdict.candidates:
        best = max(verdict.candidates, key=lambda a: (tallies[a].keep["yes"], tallies[a].y))
        top = (tallies[best].keep["yes"], tallies[best].y)
        tied = [a for a in verdict.candidates if (tallies[a].keep["yes"], tallies[a].y) == top]
        verdict.pick = min(tied, key=lambda a: measured[a].warm_seconds or float("inf"))
        verdict.outcome = PICK
        if len(tied) > 1:
            verdict.reasons.append(
                f"{', '.join(tied)} tie on keep and same-person Yes; the faster arm {verdict.pick} is picked"
            )
    elif verdict.near:
        verdict.reasons.append(
            f"{', '.join(verdict.near)} miss exactly one line by exactly one answer; nothing is re-run without a new approval"
        )
    else:
        verdict.outcome = NONE
        verdict.reasons.append(str(rule["none"]))
    return verdict


def per_arm_count(plan: Mapping[str, Any]) -> int:
    return len(plan_mod.cells_of(plan))
