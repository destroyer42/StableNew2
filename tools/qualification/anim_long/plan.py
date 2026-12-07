"""The ANIM-LONG test plan: arms, jobs, the config the owner keeps outside the repository, and the plan digest.

Nothing here touches a GPU, a runtime, a queue or the network.  Subjects (a picture and its words) and drivers (a clip)
live in a config file under ``C:/Users/rob/qual/animlong/``; no prompt text is kept in the repository.  The plan is the
arms below crossed with the config's cases, and its digest covers both, so a changed picture, clip or arm is a new plan
the owner has to approve again.

Arms (every job runs at 24 fps, 121 frames for a single clip, and the case's own seed)

* ``base``: Animate-2 1.4.0, reference strength 1.0, pose strength 1.0, pose window 0 to 1.0, no pose cache.  It is the
  baseline of the groups below and, on the ``a_armor_wave`` case, the re-run of the LIM-LONG 121-frame job that failed
  on the upload limit.
* ``cache_on``: the same graph on 1.5.0 (the WanAnimate2Cache node).
* ``ref_1.15`` and ``ref_1.30``: ``reference_image_strength`` 1.15 and 1.3.
* ``pose_end_0.85`` and ``pose_end_0.70``: ``pose_end_percent`` 0.85 and 0.7.
* ``blend_0`` and ``blend_4``: the whole driver (a case flagged ``long``) followed as parts, with a hard cut at each join
  and with a 4-frame join blend.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from src.video.motion_intent import LengthPolicy
from src.video.whole_driver_plan import (
    WholeDriverRefused,
    driver_frames_at_rate,
    plan_whole_driver,
)

CONFIG_SCHEMA: Final = "stablenew.anim-long-config.v1"
PLAN_SCHEMA: Final = "stablenew.anim-long-plan.v1"
DEFAULT_ROOT: Final = Path.home() / "qual" / "animlong"
DEFAULT_CONFIG: Final = DEFAULT_ROOT / "config.json"
DEFAULT_WORKDIR: Final = DEFAULT_ROOT / "run"
CLIP_FRAMES: Final = 121
FPS: Final = 24
JOIN_BLEND: Final = 4
#: The engine's length policy (Animate-2 1.4.0: 17 to 121 frames, 4n+1, 24 fps); a test compares it with the catalog's.
POLICY: Final = LengthPolicy(
    minimum=17, maximum=121, step=4, offset=1, fps=FPS, default=41, advisory_above=81
)
#: The sitting a group is rated in, and its arms (the first is the baseline).
GROUPS: Final[dict[str, tuple[str, ...]]] = {
    "cache": ("base", "cache_on"),
    "ref": ("base", "ref_1.15", "ref_1.30"),
    "pose": ("base", "pose_end_0.85", "pose_end_0.70"),
    "blend": ("blend_0", "blend_4"),
    "rerun": ("base",),
}
#: Estimated GPU minutes (low, high) for one part of 121 frames, from the LIM-LONG runs (545 to 585 s at 121 frames).
PART_MINUTES: Final = (10, 14)
DEFAULT_CONTROLS: Final = {
    "reference_image_strength": 1.0,
    "pose_strength": 1.0,
    "pose_start_percent": 0.0,
    "pose_end_percent": 1.0,
}
RERUN_CASE: Final = "a_armor_wave"


class PlanRefused(Exception):
    """The config or the plan cannot be used; ``problems`` says each one.  Nothing was generated."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = list(problems)


@dataclass(frozen=True, slots=True)
class Arm:
    arm_id: str
    cache: bool = False
    whole: bool = False
    blend: int = 0
    controls: tuple[tuple[str, float], ...] = tuple(DEFAULT_CONTROLS.items())

    def controls_map(self) -> dict[str, float]:
        return dict(self.controls)

    def changed_controls(self) -> dict[str, float]:
        return {k: v for k, v in self.controls if DEFAULT_CONTROLS[k] != v}


def _with(**changes: float) -> tuple[tuple[str, float], ...]:
    return tuple({**DEFAULT_CONTROLS, **changes}.items())


ARMS: Final[dict[str, Arm]] = {
    arm.arm_id: arm
    for arm in (
        Arm("base"),
        Arm("cache_on", cache=True),
        Arm("ref_1.15", controls=_with(reference_image_strength=1.15)),
        Arm("ref_1.30", controls=_with(reference_image_strength=1.3)),
        Arm("pose_end_0.85", controls=_with(pose_end_percent=0.85)),
        Arm("pose_end_0.70", controls=_with(pose_end_percent=0.7)),
        Arm("blend_0", whole=True, blend=0),
        Arm("blend_4", whole=True, blend=JOIN_BLEND),
    )
}


@dataclass(frozen=True, slots=True)
class Case:
    case_id: str
    picture: str
    picture_sha256: str
    prompt: str
    driver: str
    driver_sha256: str
    #: The driver's frames and rate as reported (from ffprobe, by whoever wrote the config).
    driver_frames: int
    driver_fps: float
    #: Whole-driver arms run on this case (its driver holds at least two parts of movement).
    long: bool
    seed: int


@dataclass(frozen=True, slots=True)
class Job:
    case: Case
    arm: Arm

    @property
    def key(self) -> str:
        return f"{self.case.case_id}__{self.arm.arm_id}"


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def load_config(path: Path = DEFAULT_CONFIG) -> tuple[Case, ...]:
    """The cases of the owner's config.  Raises ``PlanRefused`` with every problem found."""

    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise PlanRefused([f"the config {path} could not be read: {error}"]) from error
    if not isinstance(raw, dict):
        raise PlanRefused([f"the config {path} is not a JSON object"])
    problems: list[str] = []
    if raw.get("schema") != CONFIG_SCHEMA:
        problems.append(f"the config's schema must be {CONFIG_SCHEMA}")
    subjects, drivers = raw.get("subjects") or {}, raw.get("drivers") or {}
    seed = raw.get("seed", 1210)
    cases: list[Case] = []
    for item in raw.get("cases") or ():
        case_id = str(item.get("case_id") or "")
        subject, driver = subjects.get(item.get("subject")), drivers.get(item.get("driver"))
        if not case_id or subject is None or driver is None:
            problems.append(
                f"case {case_id or '?'}: needs a case_id, a known subject and a known driver"
            )
            continue
        try:
            cases.append(
                Case(
                    case_id=case_id,
                    picture=str(subject["picture"]),
                    picture_sha256=str(subject["sha256"]),
                    prompt=str(subject["prompt"]),
                    driver=str(driver["path"]),
                    driver_sha256=str(driver["sha256"]),
                    driver_frames=int(driver["frames"]),
                    driver_fps=float(driver["fps"]),
                    long=bool(item.get("long", False)),
                    seed=int(item.get("seed", seed)),
                )
            )
        except (KeyError, TypeError, ValueError) as error:
            problems.append(f"case {case_id}: {type(error).__name__} {error}")
    if not cases and not problems:
        problems.append("the config has no case")
    if len({case.case_id for case in cases}) != len(cases):
        problems.append("case ids repeat")
    for case in cases:
        if case.long and parts_for(case, 0) < 2:
            problems.append(
                f"case {case.case_id}: flagged long, but its driver is not longer than one clip"
            )
    if problems:
        raise PlanRefused(problems)
    return tuple(cases)


def check_files(cases: Sequence[Case]) -> list[str]:
    """Re-hash every picture and driver in place (reads them; contacts nothing).  The problems found."""

    problems: list[str] = []
    for case in cases:
        for kind, path, expected in (
            ("picture", case.picture, case.picture_sha256),
            ("driver", case.driver, case.driver_sha256),
        ):
            target = Path(path)
            if not target.is_file():
                problems.append(f"{case.case_id}: the {kind} is missing")
            elif file_sha256(target) != expected:
                problems.append(f"{case.case_id}: the {kind} changed since the config was written")
    return problems


def groups_of(wanted: Sequence[str] | None) -> tuple[str, ...]:
    unknown = [g for g in wanted or () if g not in GROUPS]
    if unknown:
        raise PlanRefused(
            [f"unknown group(s) {', '.join(unknown)}; the plan has {', '.join(GROUPS)}"]
        )
    return tuple(g for g in GROUPS if not wanted or g in wanted)


def jobs_of(cases: Sequence[Case], groups: Sequence[str] | None = None) -> tuple[Job, ...]:
    """The jobs of the selected groups: each (case, arm) once, the baseline shared by the groups that name it."""

    wanted: dict[str, Job] = {}
    for group in groups_of(groups):
        for arm_id in GROUPS[group]:
            arm = ARMS[arm_id]
            for case in cases:
                if arm.whole and not case.long:
                    continue
                if group == "rerun" and case.case_id != RERUN_CASE:
                    continue
                job = Job(case, arm)
                wanted.setdefault(job.key, job)
    return tuple(wanted.values())


def parts_for(case: Case, blend: int) -> int:
    """The whole-driver plan of ``case`` (the real planner on the engine's policy), or the number of parts when it
    refuses (0 parts, so a config check can say the driver is too short)."""

    frames = driver_frames_at_rate(case.driver_frames, case.driver_fps, fps=FPS, convert=True)
    try:
        plan = plan_whole_driver(
            frames or 0,
            POLICY,
            first=("first", "1"),
            continuation=("later", "1"),
            join_blend_frames=blend,
        )
    except WholeDriverRefused:
        return 0
    return len(plan.segments)


def parts_of(job: Job) -> int:
    """How many Animate-2 parts the job generates (1 for a single clip)."""

    return max(1, parts_for(job.case, job.arm.blend)) if job.arm.whole else 1


def estimate_minutes(jobs: Sequence[Job]) -> tuple[int, int]:
    parts = sum(parts_of(job) for job in jobs)
    return parts * PART_MINUTES[0], parts * PART_MINUTES[1]


def plan_record(cases: Sequence[Case], groups: Sequence[str] | None = None) -> dict[str, Any]:
    """The block the digest covers: arms, groups, frames and, per case, the hashes and numbers (the words as a hash)."""

    return {
        "schema": PLAN_SCHEMA,
        "clip_frames": CLIP_FRAMES,
        "join_blend": JOIN_BLEND,
        "groups": {g: list(GROUPS[g]) for g in groups_of(groups)},
        "arms": {
            arm_id: {
                "cache": arm.cache,
                "whole": arm.whole,
                "blend": arm.blend,
                "controls": arm.controls_map(),
            }
            for arm_id, arm in ARMS.items()
        },
        "cases": [
            {
                "case_id": case.case_id,
                "picture_sha256": case.picture_sha256,
                "prompt_sha256": hashlib.sha256(case.prompt.encode("utf-8")).hexdigest(),
                "driver_sha256": case.driver_sha256,
                "driver_frames": case.driver_frames,
                "driver_fps": case.driver_fps,
                "long": case.long,
                "seed": case.seed,
            }
            for case in cases
        ],
    }


def plan_digest(cases: Sequence[Case], groups: Sequence[str] | None = None) -> str:
    text = json.dumps(plan_record(cases, groups), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def describe(job: Job) -> str:
    arm, case = job.arm, job.case
    kind = (
        f"whole driver, {parts_of(job)} parts, join blend {arm.blend}"
        if arm.whole
        else f"one {CLIP_FRAMES}-frame clip"
    )
    engine = (
        "1.5.0 (pose cache)" if arm.cache else ("1.4.0 + 1.0.0 parts" if arm.whole else "1.4.0")
    )
    return (
        f"{job.key:<32} {kind:<34} engine {engine:<20} seed {case.seed}  "
        f"controls {arm.changed_controls() or 'defaults'}"
    )


def index_of(jobs: Sequence[Job]) -> Mapping[str, Job]:
    return {job.key: job for job in jobs}


__all__ = [
    "ARMS",
    "CLIP_FRAMES",
    "DEFAULT_CONFIG",
    "DEFAULT_ROOT",
    "DEFAULT_WORKDIR",
    "GROUPS",
    "POLICY",
    "RERUN_CASE",
    "Arm",
    "Case",
    "Job",
    "PlanRefused",
    "check_files",
    "describe",
    "estimate_minutes",
    "file_sha256",
    "groups_of",
    "index_of",
    "jobs_of",
    "load_config",
    "parts_for",
    "parts_of",
    "plan_digest",
    "plan_record",
]
