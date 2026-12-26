"""The screen's cases and its ordered jobs (pure; no GPU)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tools.qualification.cont6_three_in_a_row import plan as cont6_plan
from tools.qualification.svi_gate2.verdict import CHALLENGER, CONTROL

PLAN_FILE = Path(__file__).with_name("plan.json")
MAIN, HARD = "cont6", "hard"
PARENT, LATENT, HOP = "parent", "latent", "hop"


@dataclass(frozen=True)
class Job:
    job_id: str
    kind: str  # parent (hard cases only), latent (parent's latents), hop
    case: str
    group: str
    arm: str = ""
    hop: int = 0
    seed: int = 0
    prompt: str = ""


def load(path: Path = PLAN_FILE) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def cases(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    """CONT-6's four cases as they are, then the hard group."""

    main = [{**case, "group": MAIN} for case in cont6_plan.load_plan()["cases"]]
    return main + [{**case, "group": HARD} for case in plan["hard_cases"]]


def job_id(case: str, arm: str, hop: int) -> str:
    return f"{case}__{arm}__h{hop}"


def jobs(plan: Mapping[str, Any]) -> list[Job]:
    """Case by case; inside a case the two methods take turns, hop by hop."""

    found: list[Job] = []
    for case in cases(plan):
        name, group = case["case"], case["group"]
        if group == HARD:
            found.append(
                Job(f"{name}__parent", PARENT, name, group, **case["parent"]),
            )
        found.append(Job(f"{name}__latent", LATENT, name, group))
        for number, hop in enumerate(case["hops"], start=1):
            for arm in (CONTROL, CHALLENGER):
                found.append(
                    Job(
                        job_id(name, arm, number),
                        HOP,
                        name,
                        group,
                        arm,
                        number,
                        int(hop["seed"]),
                        hop["prompt"],
                    )
                )
    return found
