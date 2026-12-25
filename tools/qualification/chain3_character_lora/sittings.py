"""Post-run: the one blind sitting and the plan's verdict rule, on CONT-6's code (no GPU, no ComfyUI)."""

from __future__ import annotations

# Rating-set rules: this builder gives no prompt or on-purpose note; its items are built by the cont6 study.
# A new set from it adds both (and any input pictures) as tools/review_gateway_rating.py asks.
import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from tools.qualification.chain3_character_lora import plan as plan_mod
from tools.qualification.cont5_identity import run as cont5
from tools.qualification.cont6_three_in_a_row import sittings as cont6

SittingRefused = cont6.SittingRefused
register = cont6.register
read_part = cont6.read_part

#: Words of this test that would tell the rater how a clip was made, on top of CONT-5's and CONT-6's.
ALSO_FORBIDDEN = re.compile(r"lora|character|trigger|warm", re.IGNORECASE)


def segments_of(
    plan: Mapping[str, Any], results: Mapping[str, Any], pid: str, arm: str
) -> list[tuple[Path, int, int | None]] | None:
    """The three hops of one chain, each cut where the next one starts; ``None`` when the chain is not complete."""

    rows = [cont5.completed_row(results, plan_mod.hop_key(pid, arm, n)) for n in plan_mod.HOPS]
    if any(row is None for row in rows):
        return None
    ends = [int(row["parent"]["handoff_index"]) + 1 for row in rows[1:]]
    drop = int(plan["arms"][arm]["drop_first"])
    return [
        (Path(row["path"]), 0 if number == 0 else drop, end)
        for number, (row, end) in enumerate(zip(rows, [*ends, None], strict=True))
    ]


def units_of(
    plan: Mapping[str, Any], people: Sequence[Mapping[str, Any]], results: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """One item a person, in a shuffled order, with the person's complete chains in a shuffled order."""

    seed, task = int(plan["sitting"]["seed"]), plan["sitting"]["part_a"]["task_id"]
    items = []
    for pid in sorted((p["id"] for p in people), key=lambda p: cont6._neutral(seed, task, p)):
        arms = sorted(plan_mod.ARMS, key=lambda a: cont6._neutral(seed, task, f"{pid}__{a}"))
        clips = [
            {"segments": segments, "key": {"method": arm}}
            for arm in arms
            if (segments := segments_of(plan, results, pid, arm)) is not None
        ]
        if clips:
            items.append({"picture": pid, "clips": clips})
    return items


def build(
    plan: Mapping[str, Any],
    people: Sequence[Mapping[str, Any]],
    layout: cont5.Layout,
    results: Mapping[str, Any],
    *,
    encode: cont6.Encoder = cont6.encode_chain,
) -> dict[str, Any]:
    return cont6.build_part(
        plan, layout, "a", results, encode=encode, units=units_of(plan, people, results)
    )


def leak_problems(sitting_dir: Path, people: Sequence[Mapping[str, Any]]) -> list[str]:
    """CONT-6's check, and this test's words and the people's ids, in file names and in the spec."""

    problems = cont6.leak_problems(sitting_dir)
    names = "|".join(re.escape(p["id"]) for p in people)
    ids = re.compile(rf"(?<![a-z0-9])(?:{names})(?![a-z0-9])", re.IGNORECASE)
    spec = sitting_dir / "rating_set.json"
    data = json.loads(spec.read_text(encoding="utf-8")) if spec.is_file() else {}
    data.pop("root", None)
    texts = [p.relative_to(sitting_dir).as_posix() for p in sorted(sitting_dir.rglob("*"))]
    for text in [*texts, json.dumps(data)]:
        for pattern in (ALSO_FORBIDDEN, ids):
            if hit := pattern.search(text):
                problems.append(f"{hit.group(0)!r} can be read in the sitting")
    return problems


def verdict(plan: Mapping[str, Any], part: Mapping[str, Any] | None) -> dict[str, Any]:
    """The plan's verdict rule (pure). Every count is out of the plan's eight people, and says how many it rests on."""

    unanswered = ["there is no sitting"] if part is None else part["unanswered"]
    if part is None or unanswered:
        return {"result": "incomplete", "unanswered": unanswered, "qualified": False}
    rule, places = plan["verdict"], int(plan["people"])
    rated = {arm: [e for e in part["rated"] if e["method"] == arm] for arm in plan_mod.ARMS}
    arms: dict[str, Any] = {}
    statements = []
    for arm, entries in rated.items():
        counts = cont6._method_counts(entries, rule)
        people = len({e["case_id"] for e in entries})
        passed = (
            counts["identity_top"] >= int(rule["identity_top_min"])
            and counts["identity_below_floor"] == 0
            and counts["join_yes"] >= int(rule["join_yes_min"])
            and counts["movement_no"] == 0
        )
        result = "passes" if passed else "does not pass"
        if people < int(rule["min_people"]):
            result = f"not tested: {people} of {places} people is too few"
        arms[arm] = {**counts, "people": people, "result": result}
        statements.append(f"{plan['arms'][arm]['about']}: {result}; rests on {people} people")
    against = cont6._against_today(rated[plan_mod.LORA], rated[plan_mod.TODAY], rule)
    arms[plan_mod.LORA]["against_today"] = against
    compared = against["compared"]
    if compared < int(rule["min_people"]):
        found = f"not tested, {compared} of {places} people is too few"
    else:
        found = "better than today's" if against["better"] else "not shown to be better"
    statements.append(f"the LoRA against today's Continue: {found}; rests on {compared} people")
    if arms[plan_mod.TODAY]["result"] == "passes":
        statements.append("today's Continue passes: nothing needs building for identity")
    return {
        "arms": arms,
        "statements": statements,
        "clips": part["rated"],
        "unanswered": [],
        "qualified": False,
    }
