"""The CONT-4 plan block, its digest, the 40 jobs it names and the CONT-3 evidence they start from.

``plan.json`` is the block the owner approves (its canonical-JSON SHA-256 is the plan digest); the CONT-4 work package holds
the same block between its ``cont4-plan`` markers and a test keeps the two equal. The plan names pictures, hand-off frames and
lead frames only by (a prefix of) their SHA-256: a missing or changed file refuses the run, and wherever a full value exists
(the crop in the CONT-3 plan, the hand-off in the CONT-3 run record) the full value is checked too.

Nothing here touches a GPU, a runtime, the network or the CONT-3 evidence beyond reading it.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

from tools.qualification.cont3_svi_ref import plan as base_mod
from tools.qualification.cont3_svi_ref.plan import (
    SourceRefused,
    canonical_json,
    file_sha256,
    parse_workflow,
    plan_digest,
)

PLAN_FILE = Path(__file__).with_name("plan.json")
PLAN_SCHEMA = "stablenew.cont4-screen-plan.v1"
#: The two arms by the lower-case id the sittings and keys use (the plan's ``A`` and ``B``).
ARMS = ("a", "b")
#: Phase 1 is hop 1 and reach (both start from the CONT-3 hand-off frame); phase 2 is hop 2 from each arm's own hop 1.
PHASES = ("phase1", "phase2")
PHASE_STAGES = {"phase1": ("hop1", "reach"), "phase2": ("hop2",)}
#: GPU minutes (low, high) for all 40 jobs, with the engine reloads (work package section 7: "about 70 to 90 minutes").
ESTIMATE_MINUTES = (70, 90)
LEAD_FRAMES = 16
JOB_TIMEOUT_MINUTES = 75

__all__ = [
    "ARMS",
    "ESTIMATE_MINUTES",
    "JOB_TIMEOUT_MINUTES",
    "LEAD_FRAMES",
    "PHASES",
    "PHASE_STAGES",
    "Evidence",
    "Job",
    "SourceRefused",
    "build_jobs",
    "canonical_json",
    "counts",
    "estimate_for",
    "file_sha256",
    "lead_digest",
    "load_base_plan",
    "load_evidence",
    "load_plan",
    "phase_jobs",
    "plan_digest",
    "stage_pictures",
]


def load_plan(path: Path = PLAN_FILE) -> dict[str, Any]:
    plan = json.loads(path.read_text(encoding="utf-8"))
    if plan.get("schema") != PLAN_SCHEMA:
        raise ValueError(f"{path} is not a {PLAN_SCHEMA}")
    return plan


def load_base_plan(plan: Mapping[str, Any]) -> dict[str, Any]:
    """The CONT-3 plan this one reuses (scenes, full crop hashes); refuses unless it is the one the block names."""

    base = base_mod.load_plan()
    wanted = str(plan["base_plan"]).rsplit(" ", 1)[-1]
    if base_mod.plan_digest(base) != wanted:
        raise SourceRefused(
            [
                f"the CONT-3 plan is not the one this plan reuses (digest {wanted}); nothing is generated"
            ]
        )
    return base


# ------------------------------------------------------------------ the jobs


@dataclass(frozen=True)
class Job:
    """One clip to make. ``end_case`` is the case whose crop is the end picture (arm B only; arm A has none)."""

    stage: str
    arm: str
    case: str
    workflow: str
    version: str
    seed: int
    prompt: str
    frames: int
    end_case: str | None

    @property
    def key(self) -> str:
        return f"{self.stage}:{self.arm}:{self.case}"


def _arm_workflows(plan: Mapping[str, Any]) -> dict[str, tuple[str, str]]:
    return {arm: parse_workflow(plan["arms"][arm.upper()]["workflow"]) for arm in ARMS}


def build_jobs(plan: Mapping[str, Any], base: Mapping[str, Any]) -> list[Job]:
    """All 40 jobs in run order: per arm, hop 1 then reach (phase 1), then per arm hop 2 (phase 2).

    Seeds are the plan's rows; the prompt is the case's CONT-3 scene, a space and the stage's motion. Arm A has no end
    picture; arm B ends on the case's own crop. Reach runs on the rows that name a reach seed.
    """

    scenes = {item["case"]: item["scene"] for item in base["cases"]}
    workflows = _arm_workflows(plan)
    jobs: list[Job] = []
    for stage in ("hop1", "reach", "hop2"):
        column = {"hop1": 1, "hop2": 2, "reach": 3}[stage]
        for arm in ARMS:
            for row in plan["cases"]:
                case, seed = row[0], row[column]
                if seed is None:
                    continue
                workflow_id, version = workflows[arm]
                jobs.append(
                    Job(
                        stage=stage,
                        arm=arm,
                        case=case,
                        workflow=workflow_id,
                        version=version,
                        seed=int(seed),
                        prompt=f"{scenes[case]} {plan['motions'][stage]}",
                        frames=int(plan["frames"]),
                        end_case=case if arm == "b" else None,
                    )
                )
    phase = {
        stage: number for number, stages in enumerate(PHASE_STAGES.values()) for stage in stages
    }
    order = {"hop1": 0, "reach": 1, "hop2": 2}
    jobs.sort(key=lambda job: (phase[job.stage], ARMS.index(job.arm), order[job.stage]))
    return jobs


def phase_jobs(jobs: Sequence[Job], phase: str) -> list[Job]:
    return [job for job in jobs if job.stage in PHASE_STAGES[phase]]


def counts(jobs: Sequence[Job]) -> dict[str, int]:
    result: dict[str, int] = {}
    for job in jobs:
        result[job.stage] = result.get(job.stage, 0) + 1
    return result


def estimate_for(jobs: Sequence[Job], subset: Sequence[Job]) -> tuple[int, int]:
    """The plan's estimate shared out by clip count: a phase is that fraction of the total, rounded up."""

    low, high = ESTIMATE_MINUTES
    share = len(subset) / max(len(jobs), 1)
    return -(-int(low * share * 100) // 100), -(-int(high * share * 100) // 100)


# ------------------------------------------------------------------ the evidence


def lead_digest(frame_shas: Sequence[str]) -> str:
    """SHA-256 of the lead frames' hex SHA-256 values joined in order, with nothing between them."""

    return hashlib.sha256("".join(frame_shas).encode("ascii")).hexdigest()


@dataclass(frozen=True)
class Evidence:
    case: str
    crop: Path
    handoff: Path
    lead: tuple[Path, ...]
    crop_sha256: str
    handoff_sha256: str


def _size_problem(path: Path, size: Sequence[int]) -> str:
    try:
        with Image.open(path) as image:
            if image.size != (int(size[0]), int(size[1])):
                return f"{path.name} is {image.size[0]}x{image.size[1]}, the plan says {size[0]}x{size[1]}"
    except OSError as exc:
        return f"{path} cannot be read as a picture ({exc.__class__.__name__})"
    return ""


def load_evidence(
    plan: Mapping[str, Any], base: Mapping[str, Any], run_dir: Path
) -> dict[str, Evidence]:
    """Find and check the CONT-3 crops, hand-off frames and lead frames under ``run_dir`` (read only).

    Everything is found by the run folder's own layout and then checked by SHA-256, never by name alone. Raises
    ``SourceRefused`` listing every problem; nothing is copied or written.
    """

    problems: list[str] = []
    found: dict[str, Evidence] = {}
    full_crops = {item["case"]: item["crop_480x832_sha256"] for item in base["cases"]}
    record_path = run_dir / "handoff" / "handoff.json"
    try:
        recorded = json.loads(record_path.read_text(encoding="utf-8"))["handoffs"]
    except (OSError, ValueError, KeyError):
        recorded = {}
        problems.append(f"the CONT-3 run record {record_path} is missing or unreadable")
    for row in plan["cases"]:
        case, crop_prefix, handoff_prefix, lead_prefix = row[0], row[4], row[5], row[6]
        before = len(problems)
        crop = run_dir / "sources" / f"{case}.png"
        handoff = run_dir / "handoff" / case / "handoff.png"
        lead = tuple(
            run_dir / "handoff" / case / "lead" / f"{n:02d}.png" for n in range(LEAD_FRAMES)
        )
        if case not in full_crops:
            problems.append(f"{case}: not in the CONT-3 plan")
            continue
        crop_sha = handoff_sha = ""
        if not crop.is_file():
            problems.append(f"{case}: the crop {crop} is missing")
        else:
            crop_sha = file_sha256(crop)
            if crop_sha != full_crops[case] or not crop_sha.startswith(crop_prefix):
                problems.append(f"{case}: the crop has changed (its SHA-256 is {crop_sha[:12]})")
            problems.extend(filter(None, [_size_problem(crop, plan["size"])]))
        if not handoff.is_file():
            problems.append(f"{case}: the hand-off frame {handoff} is missing")
        else:
            handoff_sha = file_sha256(handoff)
            full = str((recorded.get(case) or {}).get("sha256") or "")
            if not full or handoff_sha != full or not handoff_sha.startswith(handoff_prefix):
                problems.append(
                    f"{case}: the hand-off frame has changed (its SHA-256 is {handoff_sha[:12]})"
                )
            problems.extend(filter(None, [_size_problem(handoff, plan["size"])]))
        absent = [path.name for path in lead if not path.is_file()]
        if absent:
            problems.append(f"{case}: {len(absent)} of {LEAD_FRAMES} lead frames are missing")
        else:
            shas = [file_sha256(path) for path in lead]
            if not lead_digest(shas).startswith(lead_prefix):
                problems.append(f"{case}: the lead frames have changed")
            if shas[-1] != handoff_sha:
                problems.append(f"{case}: the last lead frame is not the hand-off frame")
        if len(problems) == before:
            found[case] = Evidence(case, crop, handoff, lead, crop_sha, handoff_sha)
    if problems:
        raise SourceRefused(problems)
    return found


def stage_pictures(
    jobs: Sequence[Job], evidence: Mapping[str, Evidence], folder: Path
) -> dict[str, Path]:
    """Copy each case's start (the CONT-3 hand-off) and end (its crop) picture under ``folder`` with neutral names.

    The app reads batch pictures only under its allowed source roots, and the CONT-3 run folder is never written, so the
    pictures a batch names are copies. Returns ``{"start:<case>" | "end:<case>": path}``.
    """

    folder.mkdir(parents=True, exist_ok=True)
    pictures: dict[str, Path] = {}
    for case in sorted({job.case for job in jobs}):
        start = folder / f"{case}_start.png"
        end = folder / f"{case}_end.png"
        shutil.copyfile(evidence[case].handoff, start)
        shutil.copyfile(evidence[case].crop, end)
        pictures[f"start:{case}"] = start
        pictures[f"end:{case}"] = end
    return pictures
