"""The CL-S1 plan block, its digest, the jobs it names, the reference pictures and the GPU estimate.

``plan.json`` is the block the owner approves; its canonical-JSON SHA-256 is the plan digest. The CHAR-LIB work package holds
the same block between its ``cls1-plan`` markers and a test keeps the two equal. Nothing here touches a GPU, a runtime or the
network; the files read are the three reference pictures, resolved by SHA-256 and never by name.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PLAN_FILE = Path(__file__).with_name("plan.json")
PLAN_SCHEMA = "stablenew.char-lib-screen-plan.v1"
#: Arms in run order (the runtime is started once per arm; Klein last so SDXL arms share one checkpoint load each).
ARMS = ("A0", "A1", "A2", "A3", "A4")
#: Estimated GPU minutes (low, high) per arm's 12 pictures, from the design's section 3.7 (measured 14.3 s per SDXL picture
#: with one OpenPose unit; the identity overhead is not measured, so the high end is generous).
ARM_MINUTES = {"A0": (3, 5), "A1": (5, 8), "A2": (7, 10), "A3": (8, 12), "A4": (6, 9)}
#: One managed-runtime start and checkpoint load per arm.
START_MINUTES = (3, 5)


class SourceRefused(Exception):
    """A reference picture is missing or changed; ``problems`` says each one. Nothing is generated."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = list(problems)


def load_plan(path: Path = PLAN_FILE) -> dict[str, Any]:
    plan = json.loads(path.read_text(encoding="utf-8"))
    if plan.get("schema") != PLAN_SCHEMA:
        raise ValueError(f"{path} is not a {PLAN_SCHEMA}")
    return plan


def canonical_json(plan: Mapping[str, Any]) -> str:
    """Sorted keys, ``,`` and ``:`` separators, ASCII: the bytes the digest covers."""

    return json.dumps(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def plan_digest(plan: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(plan).encode("ascii")).hexdigest()


def arms_of(plan: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(arm for arm in ARMS if arm in plan["arms"])


def estimate_minutes(plan: Mapping[str, Any]) -> tuple[int, int]:
    arms = arms_of(plan)
    low = sum(ARM_MINUTES[a][0] for a in arms) + START_MINUTES[0] * len(arms)
    high = sum(ARM_MINUTES[a][1] for a in arms) + START_MINUTES[1] * len(arms)
    return low, high


@dataclass(frozen=True)
class Job:
    """One picture: an arm, a character and a case (a pose and setting), with the case's shared seed."""

    arm: str
    character: str
    case: str
    seed: int

    @property
    def cell(self) -> str:
        return f"{self.character}-{self.case}"

    @property
    def job_id(self) -> str:
        return f"cls1-{self.arm.lower()}-{self.character}-{self.case}"


def jobs_of(plan: Mapping[str, Any], arm: str) -> list[Job]:
    """The arm's 12 jobs in run order: character by character, case by case."""

    return [
        Job(arm, character["id"], case["case"], int(plan["seeds"][character["id"]][case["case"]]))
        for character in plan["characters"]
        for case in plan["cases"]
    ]


def all_jobs(plan: Mapping[str, Any]) -> list[Job]:
    return [job for arm in arms_of(plan) for job in jobs_of(plan, arm)]


def job_count(plan: Mapping[str, Any]) -> int:
    return len(arms_of(plan)) * len(plan["characters"]) * len(plan["cases"])


def character_of(plan: Mapping[str, Any], character_id: str) -> Mapping[str, Any]:
    return next(c for c in plan["characters"] if c["id"] == character_id)


def case_of(plan: Mapping[str, Any], case_id: str) -> Mapping[str, Any]:
    return next(c for c in plan["cases"] if c["case"] == case_id)


def sdxl_prompt(plan: Mapping[str, Any], job: Job) -> str:
    """The SDXL arms' positive prompt (the plan's ``prompt_rule.sdxl``)."""

    return plan["prompt_rule"]["sdxl"].format(
        description=character_of(plan, job.character)["description"],
        setting=case_of(plan, job.case)["setting"],
    )


def klein_prompt(plan: Mapping[str, Any], job: Job) -> str:
    """Klein's edit instruction (the plan's ``prompt_rule.klein``); the description is carried by the reference."""

    return plan["prompt_rule"]["klein"].format(klein=case_of(plan, job.case)["klein"])


# ------------------------------------------------------------------ reference pictures


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _candidates(label_file: Path | None, search_dirs: Iterable[Path]) -> Iterable[Path]:
    if label_file is not None and label_file.is_file():
        try:
            labels = json.loads(label_file.read_text(encoding="utf-8"))
            for entry in labels.get("sources") or ():
                yield Path(str(entry.get("path") or ""))
        except (OSError, ValueError, AttributeError):
            pass
    for folder in search_dirs:
        if folder.is_dir():
            for path in sorted(folder.iterdir()):
                if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
                    yield path


def find_originals(
    plan: Mapping[str, Any], label_file: Path | None, search_dirs: Iterable[Path]
) -> tuple[dict[str, Path], list[str]]:
    """Each character's picture by SHA-256 (a candidate is accepted only when its bytes hash to the plan's digest)."""

    wanted = {c["original_sha256"]: c["id"] for c in plan["characters"]}
    found: dict[str, Path] = {}
    for path in _candidates(label_file, list(search_dirs)):
        if len(found) == len(wanted):
            break
        try:
            if not path.is_file():
                continue
            digest = file_sha256(path)
        except OSError:
            continue
        character = wanted.get(digest)
        if character and character not in found:
            found[character] = path
    missing = [
        f"{c['id']}: no file with SHA-256 {c['original_sha256'][:12]}..."
        for c in plan["characters"]
        if c["id"] not in found
    ]
    return found, missing


def reference_name(character_id: str) -> str:
    """The picture's place under the identity-reference folder: ``<character>/reference.png``."""

    return f"{character_id}/reference.png"


def prepare_references(
    plan: Mapping[str, Any],
    identity_root: Path,
    label_file: Path | None,
    search_dirs: Iterable[Path],
) -> dict[str, Path]:
    """Copy each character's picture byte for byte into the harness's own identity-reference folder.

    The originals are only read. A picture that is not the pinned bytes, or not the size the plan runs at (Klein admits only
    768x1024 and 1024x1024, and the reference is also Klein's source), refuses the whole screen.
    """

    from PIL import Image

    originals, problems = find_originals(plan, label_file, search_dirs)
    prepared: dict[str, Path] = {}
    size = [int(plan["recipe"]["width"]), int(plan["recipe"]["height"])]
    for character in plan["characters"]:
        original = originals.get(character["id"])
        if original is None:
            continue
        with Image.open(original) as image:
            if [image.width, image.height] != size:
                problems.append(
                    f"{character['id']}: the picture is {image.width}x{image.height}, the plan runs at "
                    f"{size[0]}x{size[1]}"
                )
                continue
        target = identity_root / reference_name(character["id"])
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_bytes(original.read_bytes())
        if file_sha256(target) != character["original_sha256"]:
            problems.append(f"{character['id']}: {target} is not the pinned picture")
            continue
        prepared[character["id"]] = target
    if problems:
        raise SourceRefused(problems)
    return prepared
