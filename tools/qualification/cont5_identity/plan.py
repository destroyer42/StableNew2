"""The CONT-5 plan: loading, its digest, the 12 clips and the input files (pure; no GPU, no network).

``plan.json`` is frozen and committed before the first GPU clip. The digest covers it and the source of the hold-frames node,
so a changed plan or node is refused by a run folder that already holds results. The CONT-3 evidence and the driving clips are
read only, and each file is checked against the plan's SHA-256 before use.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tools.qualification.cont3_svi_ref.plan import (
    SourceRefused,
    canonical_json,
    file_sha256,
)

__all__ = [
    "ARMS",
    "NODE_FILE",
    "PLAN_FILE",
    "PLAN_SCHEMA",
    "Clip",
    "SourceRefused",
    "case_of",
    "check_inputs",
    "clips_of",
    "file_sha256",
    "input_files",
    "load_plan",
    "node_sha256",
    "plan_digest",
]

PLAN_FILE = Path(__file__).with_name("plan.json")
NODE_FILE = (
    Path(__file__).resolve().parents[3]
    / "comfy_nodes"
    / "stablenew"
    / "stablenew_hold_frames.py"
)
PLAN_SCHEMA = "stablenew.cont5-identity-plan.v1"
ARMS = ("bernini_hold", "redraw", "motion")


def load_plan(path: Path = PLAN_FILE) -> dict[str, Any]:
    plan = json.loads(path.read_text(encoding="utf-8"))
    if plan.get("schema") != PLAN_SCHEMA:
        raise ValueError(f"{path} is not a {PLAN_SCHEMA}")
    return plan


def node_sha256(path: Path = NODE_FILE) -> str:
    """The node's source, read as text so a checkout's line endings do not change the digest."""

    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def plan_digest(plan: Mapping[str, Any]) -> str:
    covered = {"plan": dict(plan), "node_sha256": node_sha256()}
    return hashlib.sha256(canonical_json(covered).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Clip:
    clip_id: str
    case: str
    arm: str
    seed: int
    frames: int


def case_of(plan: Mapping[str, Any], case: str) -> dict[str, Any]:
    for item in plan["cases"]:
        if item["case"] == case:
            return dict(item)
    raise KeyError(f"the plan has no case {case!r}")


def clips_of(plan: Mapping[str, Any]) -> list[Clip]:
    """The 12 planned clips in the plan's run order."""

    out: list[Clip] = []
    for clip_id in plan["order"]:
        case, _sep, arm = clip_id.partition("__")
        if arm not in ARMS:
            raise ValueError(f"clip {clip_id!r} has no known arm")
        out.append(
            Clip(
                clip_id,
                case,
                arm,
                int(case_of(plan, case)["seed"]),
                int(plan["arms"][arm]["frames"]),
            )
        )
    return out


def input_files(
    plan: Mapping[str, Any], cont3_run: Path, driver_dir: Path
) -> dict[str, tuple[Path, str]]:
    """``label -> (path, SHA-256 in the plan)`` of every file the run reads from outside its own folder."""

    found: dict[str, tuple[Path, str]] = {}
    held = plan["arms"]["bernini_hold"]["held_lead"]
    for case in plan["cases"]:
        name = case["case"]
        handoff = cont3_run / "handoff" / name
        found[f"{name}/picture"] = (
            cont3_run / "sources" / f"{name}.png",
            case["picture_sha256"],
        )
        found[f"{name}/handoff"] = (handoff / "handoff.png", case["handoff"]["sha256"])
        for index, sha in zip(held, case["lead_sha256"], strict=True):
            found[f"{name}/lead{index}"] = (handoff / "lead" / f"{index:02d}.png", sha)
        parent = case["parent"]
        found[f"{name}/parent"] = (cont3_run / parent["path"], parent["sha256"])
    for name in sorted({case["driver"] for case in plan["cases"]}):
        driver = plan["drivers"][name]
        found[f"driver/{name}"] = (driver_dir / driver["file"], driver["sha256"])
    return found


def check_inputs(plan: Mapping[str, Any], cont3_run: Path, driver_dir: Path) -> dict[str, Path]:
    """Every input present and equal to the plan's SHA-256; raises ``SourceRefused`` listing every problem."""

    problems = []
    paths = {}
    for label, (path, sha) in input_files(plan, cont3_run, driver_dir).items():
        paths[label] = path
        if not path.is_file():
            problems.append(f"{label}: {path} is missing")
        elif file_sha256(path) != sha:
            problems.append(f"{label}: {path} has changed (SHA-256 differs from the plan)")
    index_file = cont3_run / "handoff" / "handoff.json"
    if not index_file.is_file():
        problems.append(f"{index_file} is missing")
    else:
        handoffs = json.loads(index_file.read_text(encoding="utf-8"))["handoffs"]
        for case in plan["cases"]:
            recorded = handoffs.get(case["case"], {}).get("index")
            if recorded != case["handoff"]["index"]:
                problems.append(
                    f"{case['case']}: handoff.json says index {recorded}, the plan {case['handoff']['index']}"
                )
    if problems:
        raise SourceRefused(problems)
    return paths
