"""A checked-in ceiling on skipped tests per reason group, and the proof that FFmpeg skips still ran (AUDIT-05).

``census_shards.py verify`` calls this so a broken display or a missing tool cannot turn hundreds of tests into green
skips. ``tools/ci/skip_baseline.json`` lists the groups; a reason belongs to the first group whose ``pattern`` (a
case-insensitive regular expression) it matches, and a reason matching none has a ceiling of zero. A count may fall.
It may rise only by editing that file. The ceilings describe the hosted Linux census, so only CI passes them.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import NamedTuple

BASELINE = Path(__file__).resolve().parent / "skip_baseline.json"
FFMPEG_GROUP = "ffmpeg"
UNLISTED = "(no group)"


class Group(NamedTuple):
    name: str
    ceiling: int
    pattern: re.Pattern[str]


def load(path: Path = BASELINE) -> list[Group]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [
        Group(g["name"], int(g["ceiling"]), re.compile(g["pattern"], re.IGNORECASE))
        for g in data["groups"]
    ]


def group_of(reason: str, groups: Sequence[Group]) -> str:
    return next((g.name for g in groups if g.pattern.search(reason)), UNLISTED)


def counts(reasons: Iterable[tuple[str, int]], groups: Sequence[Group]) -> dict[str, int]:
    found = {g.name: 0 for g in groups} | {UNLISTED: 0}
    for reason, count in reasons:
        found[group_of(reason, groups)] += count
    return found


def ceiling_problems(reasons: Sequence[tuple[str, int]], groups: Sequence[Group]) -> list[str]:
    """One problem per group over its ceiling, naming the reasons in it."""

    ceilings = {g.name: g.ceiling for g in groups} | {UNLISTED: 0}
    problems = []
    for name, count in counts(reasons, groups).items():
        if count <= ceilings[name]:
            continue
        named = "; ".join(f"{n} x {r}" for r, n in reasons if group_of(r, groups) == name)
        problems.append(
            f"skip ceiling: {count} skipped in group '{name}', ceiling {ceilings[name]} "
            f"(raise it in tools/ci/{BASELINE.name} only if the rise is intended): {named[:600]}"
        )
    return problems


def outcomes(xml_path: Path) -> dict[tuple[str, str], str]:
    """``(classname, name) -> ""`` for a test that ran, or its skip reason."""

    found = {}
    for case in ET.parse(xml_path).getroot().iter("testcase"):
        skip = case.find("skipped")
        reason = "" if skip is None else (skip.get("message") or "(no reason)")
        found[(case.get("classname") or "", case.get("name") or "")] = reason
    return found


def lane_problems(census_xml: Path, lane_xml: Path, groups: Sequence[Group]) -> list[str]:
    """Every test the census skipped for want of FFmpeg must have run in the FFmpeg lane."""

    if not lane_xml.is_file():
        return [f"FFmpeg lane: no JUnit result at {lane_xml}"]
    lane = outcomes(lane_xml)
    missed = sorted(
        "::".join(key)
        for key, reason in outcomes(census_xml).items()
        if reason
        and group_of(reason, groups) == FFMPEG_GROUP
        and (key not in lane or group_of(lane[key], groups) == FFMPEG_GROUP)
    )
    if not missed:
        return []
    return [f"FFmpeg lane: {len(missed)} tests skipped for FFmpeg never ran there: {missed[:5]}"]
