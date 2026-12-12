"""The BERNINI-TRIAL plan: loading, its digest, the clip list, the prompts and the input files (pure; no GPU, no network).

``plan.json`` is frozen and committed before the first GPU clip. Its canonical-JSON SHA-256 is the plan digest, written into
every result row. The CONT-3 evidence is read only, and each file is checked against the plan's SHA-256 before use.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tools.qualification.cont3_svi_ref.plan import (
    SourceRefused,
    canonical_json,
    file_sha256,
    plan_digest,
)

__all__ = [
    "PLAN_FILE",
    "PLAN_SCHEMA",
    "Clip",
    "SourceRefused",
    "canonical_json",
    "case_of",
    "check_inputs",
    "clips_of",
    "file_sha256",
    "load_plan",
    "plan_digest",
    "prompt_for",
    "smoke_clip",
]

PLAN_FILE = Path(__file__).with_name("plan.json")
PLAN_SCHEMA = "stablenew.bernini-trial-plan.v1"
TASKS = ("rv2v", "r2v")


def load_plan(path: Path = PLAN_FILE) -> dict[str, Any]:
    plan = json.loads(path.read_text(encoding="utf-8"))
    if plan.get("schema") != PLAN_SCHEMA:
        raise ValueError(f"{path} is not a {PLAN_SCHEMA}")
    return plan


@dataclass(frozen=True)
class Clip:
    clip_id: str
    case: str
    task: str  # "rv2v" (repair) or "r2v" (new clip)
    seed: int
    frames: int
    smoke: bool = False


def case_of(plan: Mapping[str, Any], case: str) -> dict[str, Any]:
    for item in plan["cases"]:
        if item["case"] == case:
            return dict(item)
    raise KeyError(f"the plan has no case {case!r}")


def clip_id(case: str, task: str) -> str:
    return f"{case}__{task}"


def clips_of(plan: Mapping[str, Any]) -> list[Clip]:
    """The 8 planned clips in the plan's run order."""

    out: list[Clip] = []
    for cid in plan["order"]:
        case, _sep, task = cid.partition("__")
        if task not in TASKS:
            raise ValueError(f"clip {cid!r} has no known task")
        out.append(Clip(cid, case, task, int(case_of(plan, case)["seed"]), int(plan["frames"])))
    return out


def smoke_clip(plan: Mapping[str, Any]) -> Clip:
    spec = plan["smoke"]
    case, task = str(spec["case"]), str(spec["task"])
    return Clip(
        f"smoke__{case}__{task}",
        case,
        task,
        int(case_of(plan, case)["seed"]),
        int(spec["frames"]),
        smoke=True,
    )


def prompt_for(plan: Mapping[str, Any], clip: Clip) -> str:
    """System line + user text, joined with no separator (the template's StringConcatenate)."""

    spec = plan["prompt"]
    case = case_of(plan, clip.case)
    part_2 = spec["part_2"][clip.task].format(
        scene=case["scene"], detail=case["detail"], motion=spec["motion"]
    )
    return f"{spec['system_lines'][clip.task]}{spec['part_1'][clip.task]} {part_2}"


def input_files(plan: Mapping[str, Any], cont3_run: Path) -> dict[str, Path]:
    """``label -> path`` of every CONT-3 file the trial reads: each case's picture and drifted clip."""

    found: dict[str, Path] = {}
    for case in plan["cases"]:
        found[f"{case['case']}/picture"] = cont3_run / case["picture"]["path"]
        found[f"{case['case']}/drifted"] = cont3_run / case["drifted"]["path"]
    return found


def check_inputs(plan: Mapping[str, Any], cont3_run: Path) -> dict[str, Path]:
    """The input paths, each present and equal to the plan's SHA-256; raises ``SourceRefused`` listing every problem."""

    paths = input_files(plan, cont3_run)
    expected = {}
    for case in plan["cases"]:
        expected[f"{case['case']}/picture"] = case["picture"]["sha256"]
        expected[f"{case['case']}/drifted"] = case["drifted"]["sha256"]
    problems = []
    for label, path in paths.items():
        if not path.is_file():
            problems.append(f"{label}: {path} is missing")
        elif file_sha256(path) != expected[label]:
            problems.append(f"{label}: {path} has changed (SHA-256 differs from the plan)")
    if problems:
        raise SourceRefused(problems)
    return paths
