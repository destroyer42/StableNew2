"""The IDENT-SCREEN stage I plan: its digest, the jobs it names, the prompts and the files each arm loads.

``plan.json`` is the block the owner approves. It names the CL-S1 screen plan (``char_lib_cls1/plan.json``) by digest and
``load_plan`` expands it onto that base, the way the ID-COLOUR check plan does: the same 3 characters, 4 cases, seeds and pose
maps, plus the new arms, recipes, model files, prompt rules, sitting and pass rule. The plan digest is the canonical-JSON SHA-256
of the *expanded* plan, so it also covers everything taken from CL-S1. Nothing here touches a GPU, a runtime or the network.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tools.qualification.char_lib_cls1 import plan as cls1_plan

PLAN_FILE = Path(__file__).with_name("plan.json")
PLAN_SCHEMA = "stablenew.ident-screen-plan.v1"
#: What is taken from the CL-S1 plan unchanged (its arms, recipe and pass rule are dropped).
BASE_KEPT = ("content", "characters", "cases", "seeds", "poses")
#: The new arms, in run order: Qwen (one model load) first, then Klein.
ARMS = ("Q1", "Q2", "K2")
QWEN_ARMS = ("Q1", "Q2")

plan_digest = cls1_plan.plan_digest
canonical_json = cls1_plan.canonical_json


def load_plan(path: Path = PLAN_FILE) -> dict[str, Any]:
    """The plan expanded onto its CL-S1 base. Refuses a base that no longer has the digest the plan names."""

    block = json.loads(Path(path).read_text(encoding="utf-8"))
    if block.get("schema") != PLAN_SCHEMA:
        raise ValueError(f"{path} is not a {PLAN_SCHEMA}")
    base_ref = block["base"]
    base_path = (Path(path).parent / base_ref["file"]).resolve()
    base = cls1_plan.load_plan(base_path)
    if base.get("schema") != cls1_plan.PLAN_SCHEMA:
        raise ValueError(f"{base_ref['file']} is not a CL-S1 screen plan")
    if cls1_plan.plan_digest(base) != base_ref["digest"]:
        raise ValueError(
            f"{base_ref['file']} no longer has the digest {base_ref['digest']} that this plan was written against"
        )
    plan = {key: copy.deepcopy(base[key]) for key in BASE_KEPT}
    plan.update(copy.deepcopy(block))
    for arm in plan["arm_order"]:
        spec = plan["arms"][arm]
        unknown = [m for m in spec["models"] if m not in plan["models"]]
        if unknown:
            raise ValueError(f"arm {arm} names models the plan does not pin: {unknown}")
    return plan


def arms_of(plan: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(arm for arm in plan["arm_order"] if arm in plan["arms"])


def cells_of(plan: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The 12 ``(character, case)`` pictures of one arm, character by character, case by case (as CL-S1)."""

    return [(c["id"], k["case"]) for c in plan["characters"] for k in plan["cases"]]


@dataclass(frozen=True)
class Job:
    """One picture: an arm, a character and a case, with the case's CL-S1 seed."""

    arm: str
    character: str
    case: str
    seed: int

    @property
    def cell(self) -> str:
        return f"{self.character}-{self.case}"

    @property
    def job_id(self) -> str:
        return f"ident-{self.arm.lower()}-{self.character}-{self.case}"


def jobs_of(plan: Mapping[str, Any], arm: str) -> list[Job]:
    return [Job(arm, ch, case, int(plan["seeds"][ch][case])) for ch, case in cells_of(plan)]


def all_jobs(plan: Mapping[str, Any]) -> list[Job]:
    return [job for arm in arms_of(plan) for job in jobs_of(plan, arm)]


def job_count(plan: Mapping[str, Any]) -> int:
    return len(arms_of(plan)) * len(cells_of(plan))


def case_of(plan: Mapping[str, Any], case_id: str) -> Mapping[str, Any]:
    return next(c for c in plan["cases"] if c["case"] == case_id)


def uses_pose_picture(plan: Mapping[str, Any], arm: str) -> bool:
    return "pose" in plan["arms"][arm]["images"]


def prompt_for(plan: Mapping[str, Any], job: Job) -> str:
    """The arm's instruction: the CL-S1 Klein sentence for the case, with the second-picture sentence when the arm has one."""

    case = case_of(plan, job.case)
    rule = plan["prompt_rule"]["two_image" if uses_pose_picture(plan, job.arm) else "one_image"]
    return str(rule).format(klein=case["klein"], pose=case["pose"])


def reference_input_name(character: str) -> str:
    return f"ident_ref_{character}.png"


def pose_input_name(pose: str) -> str:
    return f"ident_pose_{pose}.png"


def input_names(plan: Mapping[str, Any], job: Job) -> list[str]:
    """The picture names the job's graph loads, image 1 first: the character, then the case's pose picture when the arm has one."""

    names = [reference_input_name(job.character)]
    if uses_pose_picture(plan, job.arm):
        names.append(pose_input_name(case_of(plan, job.case)["pose"]))
    return names


def estimate_minutes(plan: Mapping[str, Any]) -> tuple[int, int]:
    """GPU minutes (low, high): each arm's pictures plus one runtime start for the Qwen arms and one for Klein."""

    est = plan["estimate"]
    low = sum(est["arm_minutes"][a][0] for a in arms_of(plan)) + est["start_minutes"][0] * 2
    high = sum(est["arm_minutes"][a][1] for a in arms_of(plan)) + est["start_minutes"][1] * 2
    return low, high


def model_files(plan: Mapping[str, Any], arm: str) -> list[dict[str, Any]]:
    """The pinned model files the arm loads, each with its ComfyUI model folder (``role``), name, size and SHA-256."""

    return [dict(plan["models"][name], key=name) for name in plan["arms"][arm]["models"]]
