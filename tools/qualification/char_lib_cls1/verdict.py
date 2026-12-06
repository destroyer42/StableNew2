"""The CL-S1 pass rule (design section 3.7) applied to the owner's answers; reads sittings, never writes them.

``y(X)`` is the number of "Same person: Yes" for arm X. An identity method is a candidate only if ``y >= 8``, ``y(X) - y(A0)
>= 4``, "Pose and setting" is Yes or Partly in at least 10 and "keep" is Yes in at least 6 (the thresholds are the plan's, so
the owner can change them at approval). The pick is the candidate with the most ``y``; ties go to the plan's ``tie_break_order``.
A method that is not a candidate but misses exactly one line by exactly one answer is inconclusive, as is a sitting not fully
answered; with no candidate and nothing near, the library runs on ``curate`` alone. An agent never fills a sheet.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

PICK, INCONCLUSIVE, NONE = "pick", "inconclusive", "none"


@dataclass
class ArmTally:
    same_person: dict[str, int] = field(default_factory=lambda: {"yes": 0, "partly": 0, "no": 0})
    pose_setting: dict[str, int] = field(default_factory=lambda: {"yes": 0, "partly": 0, "no": 0})
    keep: dict[str, int] = field(default_factory=lambda: {"yes": 0, "no": 0})
    answered: int = 0

    @property
    def y(self) -> int:
        return self.same_person["yes"]

    @property
    def pose_ok(self) -> int:
        return self.pose_setting["yes"] + self.pose_setting["partly"]


def tally(rows: Sequence[tuple[Mapping[str, Any], Mapping[str, str]]]) -> dict[str, ArmTally]:
    """``arm -> counts`` from ``(item key, answer values)`` pairs; an answer outside the options is an error."""

    result: dict[str, ArmTally] = {}
    for key, values in rows:
        counts = result.setdefault(str(key["arm"]), ArmTally())
        for question, bucket in (
            ("same_person", counts.same_person),
            ("pose_setting", counts.pose_setting),
            ("keep", counts.keep),
        ):
            value = values.get(question)
            if value not in bucket:
                raise ValueError(
                    f"{key.get('job_id')}: {question} {value!r} is not one of {sorted(bucket)}"
                )
            bucket[value] += 1
        counts.answered += 1
    return result


@dataclass
class Verdict:
    outcome: str
    pick: str | None = None
    #: arm -> {line name: (holds, answers short)}; the control arm has no lines.
    lines: dict[str, dict[str, tuple[bool, int]]] = field(default_factory=dict)
    candidates: list[str] = field(default_factory=list)
    near: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


def screen_verdict(
    tallies: Mapping[str, ArmTally],
    rule: Mapping[str, Any],
    *,
    arms: Sequence[str],
    per_arm: int,
) -> Verdict:
    """Apply the rule. ``arms`` are the plan's arms (the control first), ``per_arm`` the pictures each should have answered."""

    control = str(rule["control"])
    base = tallies.get(control, ArmTally())
    verdict = Verdict(INCONCLUSIVE)
    for arm in arms:
        if arm == control:
            continue
        t = tallies.get(arm, ArmTally())
        shortfalls = {
            "same person Yes": max(0, int(rule["same_person_yes_min"]) - t.y),
            "net over the control": max(0, int(rule["net_over_control_min"]) - (t.y - base.y)),
            "pose and setting Yes or Partly": max(0, int(rule["pose_setting_ok_min"]) - t.pose_ok),
            "keep Yes": max(0, int(rule["keep_yes_min"]) - t.keep["yes"]),
        }
        verdict.lines[arm] = {name: (miss == 0, miss) for name, miss in shortfalls.items()}
        missed = [miss for miss in shortfalls.values() if miss]
        if not missed:
            verdict.candidates.append(arm)
        elif len(missed) == 1 and missed[0] == 1:
            verdict.near.append(arm)
    short = [arm for arm in arms if tallies.get(arm, ArmTally()).answered < per_arm]
    if short:
        detail = ", ".join(
            f"{arm} {tallies.get(arm, ArmTally()).answered} of {per_arm}" for arm in short
        )
        verdict.reasons.append(f"the sitting is not fully answered ({detail})")
        return verdict
    if verdict.candidates:
        order = {arm: place for place, arm in enumerate(rule["tie_break_order"])}
        best = max(tallies[arm].y for arm in verdict.candidates)
        tied = [arm for arm in verdict.candidates if tallies[arm].y == best]
        verdict.pick = min(tied, key=lambda arm: order.get(arm, len(order)))
        verdict.outcome = PICK
        if len(tied) > 1:
            verdict.reasons.append(
                f"{', '.join(tied)} tie on {best} same-person Yes; the plan's tie-break order picks {verdict.pick}"
            )
    elif verdict.near:
        verdict.reasons.append(
            f"{', '.join(verdict.near)} miss exactly one line by exactly one answer; nothing is re-run without a new approval"
        )
    else:
        verdict.outcome = NONE
        verdict.reasons.append(str(rule["none"]))
    return verdict
