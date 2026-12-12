"""The IDENT-SCREEN stage V-A plan: its digest, the 12 clips it names and the pinned pictures they start from.

``clips_plan.json`` names the stage I plan (``plan.json``) by digest; ``load_plan`` takes the CL-S1 seed of each character and
case from it, so the plan digest (canonical-JSON SHA-256 of the *expanded* plan) covers the seeds too. Reading the plan and
its digest touches only repository files. ``load_evidence`` is the one place that looks at this PC's run folders, and it only
reads them. Nothing here touches a GPU, a runtime or the network.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

from tools.qualification.char_lib_cls1 import plan as cls1_plan
from tools.qualification.char_lib_cls1 import retry as cls1_retry
from tools.qualification.ident_screen import plan as stage1_plan

PLAN_FILE = Path(__file__).with_name("clips_plan.json")
PLAN_SCHEMA = "stablenew.ident-clips-plan.v1"
#: Stage I job ids of each frame source's pictures (the CL-S1 harness names the InstantID ones).
JOB_PREFIX = {"Q1": "ident-q1", "A3": "cls1-a3"}

plan_digest = cls1_plan.plan_digest
SourceRefused = cls1_plan.SourceRefused


def load_plan(path: Path = PLAN_FILE) -> dict[str, Any]:
    """The plan with its seeds taken from the stage I plan. Refuses a base that no longer has the digest the plan names."""

    block = json.loads(Path(path).read_text(encoding="utf-8"))
    if block.get("schema") != PLAN_SCHEMA:
        raise ValueError(f"{path} is not a {PLAN_SCHEMA}")
    base = stage1_plan.load_plan((Path(path).parent / block["base"]["file"]).resolve())
    if stage1_plan.plan_digest(base) != block["base"]["digest"]:
        raise ValueError(
            f"{block['base']['file']} no longer has the digest {block['base']['digest']} that this plan was written against"
        )
    plan = copy.deepcopy(block)
    plan["seeds"] = {
        character: {case: int(base["seeds"][character][case]) for case in block["cases"]}
        for character in block["characters"]
    }
    people = {c["id"]: c["original_sha256"] for c in base["characters"]}
    plan["references"] = {character: people[character] for character in block["characters"]}
    return plan


@dataclass(frozen=True)
class Clip:
    """One clip: a frame source, a character and a case. Both sources of a cell share seed, prompt and length."""

    source: str
    character: str
    case: str
    seed: int
    prompt: str

    @property
    def cell(self) -> str:
        return f"{self.character}-{self.case}"

    @property
    def key(self) -> str:
        return f"{self.source}-{self.cell}"

    @property
    def frame_job_id(self) -> str:
        return f"{JOB_PREFIX[self.source]}-{self.cell}"


def clips_of(plan: Mapping[str, Any]) -> list[Clip]:
    """The clips in the order they are handed over: by a hash of their key, so the queue's order does not name the source."""

    clips = [
        Clip(source, character, case, plan["seeds"][character][case], prompt)
        for character in plan["characters"]
        for case, prompt in plan["cases"].items()
        for source in plan["sources"]
    ]
    return sorted(clips, key=lambda c: hashlib.sha256(f"ident-clips:{c.key}".encode()).hexdigest())


@dataclass(frozen=True)
class Evidence:
    #: clip key -> the pinned first frame
    frames: dict[str, Path]
    #: character -> the reference picture
    references: dict[str, Path]


def file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _check(path: Path, sha: str, size: Sequence[int] | None, what: str) -> str:
    if not path.is_file():
        return f"{what} is missing: {path}"
    if file_sha256(path) != sha:
        return f"{what} has changed since the plan was written: {path}"
    if size is not None:
        with Image.open(path) as image:
            if image.size != (int(size[0]), int(size[1])):
                return (
                    f"{what} is {image.size[0]}x{image.size[1]}, the plan says {size[0]}x{size[1]}"
                )
    return ""


def load_evidence(plan: Mapping[str, Any], run_dir: Path, screen_dir: Path) -> Evidence:
    """The 12 first frames (Q1 from the stage I run, A3 from the CL-S1 screen run) and the 3 references, checked by hash."""

    folders = {"Q1": run_dir, "A3": screen_dir}
    rows = {
        source: {r["job_id"]: r for r in cls1_retry.merged_rows(folders[source], source)}
        for source in plan["sources"]
    }
    problems: list[str] = []
    frames: dict[str, Path] = {}
    for clip in clips_of(plan):
        what = f"first frame {clip.key}"
        row = rows[clip.source].get(clip.frame_job_id)
        if not row or row.get("status") != "completed" or not row.get("path"):
            problems.append(
                f"{what}: no completed row {clip.frame_job_id} in {folders[clip.source]}"
            )
            continue
        path = Path(row["path"])
        problem = _check(
            path, plan["first_frames"][clip.source][clip.cell], plan["source_size"], what
        )
        if problem:
            problems.append(problem)
        frames[clip.key] = path
    references: dict[str, Path] = {}
    for character, sha in plan["references"].items():
        path = run_dir / "identity_references" / cls1_plan.reference_name(character)
        problem = _check(path, sha, None, f"reference of {character}")
        if problem:
            problems.append(problem)
        references[character] = path
    if problems:
        raise SourceRefused(sorted(problems))
    return Evidence(frames, references)


def stage_pictures(clips: Sequence[Clip], evidence: Evidence, folder: Path) -> dict[str, Path]:
    """Byte copies of the first frames under neutral names (the batch names these, so no job path says the frame source)."""

    folder.mkdir(parents=True, exist_ok=True)
    staged = {}
    for number, clip in enumerate(clips, start=1):
        target = folder / f"start_{number:02d}.png"
        shutil.copyfile(evidence.frames[clip.key], target)
        staged[clip.key] = target
    return staged


def estimate_minutes(plan: Mapping[str, Any]) -> tuple[int, int]:
    count = len(clips_of(plan))
    estimate = plan["estimate"]
    return tuple(  # type: ignore[return-value]
        count * estimate["clip_minutes"][i] + estimate["load_minutes"][i] for i in (0, 1)
    )
