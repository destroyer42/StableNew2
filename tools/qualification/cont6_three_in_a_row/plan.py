"""The CONT-6 plan: loading, its digest, the jobs' cases and the files read from earlier tests (pure; no GPU).

``plan.json`` is frozen and committed before the first GPU clip. CONT-6 reuses CONT-5's graph builders and runner, which
read a plan of cases: ``view`` gives them one case per generated clip (and one per retry of a face edit).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from tools.qualification.cont5_identity import plan as cont5_plan

PLAN_FILE = Path(__file__).with_name("plan.json")
PLAN_SCHEMA = "stablenew.cont6-three-in-a-row.v1"
METHODS = ("today", "redraw", "bernini_hold")
SourceRefused = cont5_plan.SourceRefused
case_of = cont5_plan.case_of
file_sha256 = cont5_plan.file_sha256

__all__ = [
    "METHODS",
    "PLAN_FILE",
    "PLAN_SCHEMA",
    "SourceRefused",
    "case_of",
    "check_sources",
    "file_sha256",
    "hop_key",
    "load_plan",
    "part_b_keys",
    "part_b_parent",
    "pictures",
    "plan_digest",
    "retry_key",
    "view",
]


def load_plan(path: Path = PLAN_FILE) -> dict[str, Any]:
    plan = json.loads(path.read_text(encoding="utf-8"))
    if plan.get("schema") != PLAN_SCHEMA:
        raise ValueError(f"{path} is not a {PLAN_SCHEMA}")
    return plan


def plan_digest(plan: Mapping[str, Any]) -> str:
    """CONT-5's rule: the plan and the source of the hold-frames node."""

    return cont5_plan.plan_digest(plan)


def pictures(plan: Mapping[str, Any]) -> list[str]:
    return [case["case"] for case in plan["cases"]]


def hop_key(picture: str, method: str, hop: int) -> str:
    return f"{picture}__{method}__h{hop}"


def retry_key(key: str) -> str:
    """The case of a face edit's second try: the same inputs under another seed."""

    return f"{key}_e2"


def part_b_keys(plan: Mapping[str, Any]) -> dict[str, str]:
    """``b1`` the first motion clip; ``b2`` the other picture; ``b2c`` the same parent with the corrected reference."""

    first, second = (parent["case"] for parent in plan["part_b"]["parents"])
    return {"b1": f"{first}__b1", "b2": f"{second}__b2", "b2c": f"{first}__b2c"}


def part_b_parent(plan: Mapping[str, Any], which: str) -> dict[str, Any]:
    return dict(plan["part_b"]["parents"][1 if which == "b2" else 0])


def view(plan: Mapping[str, Any]) -> dict[str, Any]:
    """The plan as CONT-5's builders and runner read it: one case for every clip and face edit."""

    cases: list[dict[str, Any]] = []
    retry = int(plan["arms"]["redraw"]["edit_seed_offsets"][1])

    def add(key: str, seed: int, prompt: str, picture: str) -> None:
        driver = case_of(plan, picture)["driver"]
        cases.append({"case": key, "seed": int(seed), "prompt": prompt, "driver": driver})

    for case in plan["cases"]:
        for method in METHODS:
            for number, hop in enumerate(case["hops"], start=1):
                key = hop_key(case["case"], method, number)
                add(key, hop["seed"], hop["prompt"], case["case"])
                if method == "redraw":
                    add(retry_key(key), hop["seed"] + retry, hop["prompt"], case["case"])
    for which, key in part_b_keys(plan).items():
        parent = part_b_parent(plan, which)
        add(key, parent["seed"], parent["prompt"], parent["case"])
        if which == "b2c":
            add(retry_key(key), parent["seed"] + retry, parent["prompt"], parent["case"])
    return {**plan, "cases": cases}


def check_sources(
    plan: Mapping[str, Any],
    cont3_run: Path,
    cont5_run: Path,
    driver_dir: Path,
    face_model: Path,
) -> dict[str, Path]:
    """Every read-only input present and equal to the plan's SHA-256; raises ``SourceRefused`` listing every problem."""

    problems: list[str] = []
    paths: dict[str, Path] = {}
    try:
        paths.update(cont5_plan.check_inputs(plan, cont3_run, driver_dir))
    except SourceRefused as exc:
        problems += exc.problems
    wanted = {
        f"partb/{parent['case']}": (cont5_run / parent["run_file"], parent["sha256"])
        for parent in plan["part_b"]["parents"]
    }
    wanted["face_model"] = (face_model, plan["arms"]["redraw"]["face"]["sha256"])
    for label, (path, sha) in wanted.items():
        paths[label] = path
        if not path.is_file():
            problems.append(f"{label}: {path} is missing")
        elif file_sha256(path) != sha:
            problems.append(f"{label}: {path} has changed (SHA-256 differs from the plan)")
    if problems:
        raise SourceRefused(problems)
    return paths
