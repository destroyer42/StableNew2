"""The CL-S1 plan block, its digest, the jobs it names, the reference pictures and the GPU estimate.

``plan.json`` is the block the owner approves; its canonical-JSON SHA-256 is the plan digest. The CHAR-LIB work package holds
the same block between its ``cls1-plan`` markers and a test keeps the two equal. Nothing here touches a GPU, a runtime or the
network; the files read are the three reference pictures, resolved by SHA-256 and never by name.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PLAN_FILE = Path(__file__).with_name("plan.json")
PLAN_SCHEMA = "stablenew.char-lib-screen-plan.v1"
#: The ID-COLOUR check plan (``plan_idcheck.json``): a small plan that names the screen's plan as its base and expands to a
#: full plan of its own (``expand_check_plan``), so its digest also covers everything it takes from the screen.
CHECK_SCHEMA = "stablenew.char-lib-idcheck-plan.v1"
CHECK_PLAN_FILE = Path(__file__).with_name("plan_idcheck.json")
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
    """The screen plan as written, or the check plan expanded onto its base (a plan of the same shape, with ``check`` set)."""

    plan = json.loads(path.read_text(encoding="utf-8"))
    if plan.get("schema") == CHECK_SCHEMA:
        plan = expand_check_plan(plan, path)
    elif plan.get("schema") != PLAN_SCHEMA:
        raise ValueError(f"{path} is not a {PLAN_SCHEMA} or a {CHECK_SCHEMA}")
    check_arm_overrides(plan)
    return plan


def is_check(plan: Mapping[str, Any]) -> bool:
    """True for an expanded ID-COLOUR check plan (it carries the ``check`` block)."""

    return "check" in plan


def check_arm_overrides(plan: Mapping[str, Any]) -> None:
    """An arm's own ``cfg_scale`` must be a plain positive number (a typo would otherwise reach the compile as a string)."""

    for arm, spec in plan["arms"].items():
        if "cfg_scale" not in spec:
            continue
        value = spec["cfg_scale"]
        if isinstance(value, bool) or not isinstance(value, int | float) or not 0 < value <= 30:
            raise ValueError(f"arm {arm}: cfg_scale must be a number above 0 and at most 30")


def cfg_scale_of(plan: Mapping[str, Any], arm: str) -> Any:
    """The arm's CFG: its own ``cfg_scale`` when it names one, else the plan's shared recipe value."""

    spec = plan["arms"][arm]
    return spec["cfg_scale"] if "cfg_scale" in spec else plan["recipe"]["cfg_scale"]


#: What a variant of the check may change on a unit of the baseline arm (the models and preprocessors stay the baseline's).
_UNIT_OVERRIDES = frozenset({"weight", "guidance_start", "guidance_end"})
#: What the check takes from the screen's plan unchanged; everything else of the screen's (arms, pass rule, sitting) is dropped.
_BASE_KEPT = (
    "content",
    "checkpoint",
    "recipe",
    "negative_prompt",
    "adetailer",
    "prompt_rule",
    "pose_unit",
)


def expand_check_plan(check: Mapping[str, Any], path: Path) -> dict[str, Any]:
    """The check plan as a full plan: the screen's recipe, words and seeds, the check's cells, and one arm per variant.

    The base plan is read from the same folder and must still have the digest the check names, so a screen plan that was edited
    afterwards refuses the check instead of silently changing it. The variants are the baseline arm's units with the weights and
    guidance of the variant laid over them. The digest of the result covers the base's words and seeds too.
    """

    base_ref = check["base"]
    base = load_plan(Path(path).with_name(base_ref["file"]))
    if base.get("schema") != PLAN_SCHEMA:
        raise ValueError(f"{base_ref['file']} is not a screen plan")
    if plan_digest(base) != base_ref["digest"]:
        raise ValueError(
            f"{base_ref['file']} no longer has the digest {base_ref['digest']} that the check was written against"
        )
    cells = [(str(c), str(k)) for c, k in check["cells"]]
    characters = [c for c in base["characters"] if any(c["id"] == cell[0] for cell in cells)]
    cases = [c for c in base["cases"] if any(c["case"] == cell[1] for cell in cells)]
    for character, case in cells:
        if character not in {c["id"] for c in characters} or case not in base["seeds"].get(
            character, {}
        ):
            raise ValueError(f"cell {character} {case} is not in the screen plan")
    baseline = check["baseline"]
    base_arm = base["arms"][baseline["arm"]]
    arms: dict[str, Any] = {}
    for name in check["arm_order"]:
        variant = check["variants"][name]
        units = copy.deepcopy(base_arm["identity_units"])
        if len(variant["units"]) != len(units):
            raise ValueError(
                f"{name}: names {len(variant['units'])} unit(s), the baseline has {len(units)}"
            )
        for unit, override in zip(units, variant["units"], strict=True):
            if set(override) - _UNIT_OVERRIDES:
                raise ValueError(f"{name}: a unit may change {sorted(_UNIT_OVERRIDES)} only")
            unit.update(override)
        arm: dict[str, Any] = {
            "label": variant["label"],
            "backend": base_arm["backend"],
            "pose": base_arm["pose"],
            "identity_units": units,
        }
        if "cfg_scale" in variant:
            arm["cfg_scale"] = variant["cfg_scale"]
        arms[name] = arm
    plan: dict[str, Any] = {key: copy.deepcopy(base[key]) for key in _BASE_KEPT}
    plan.update(
        {
            "schema": CHECK_SCHEMA,
            "question": check["question"],
            "base": dict(base_ref),
            "arm_order": list(check["arm_order"]),
            "arms": arms,
            "characters": copy.deepcopy(characters),
            "cases": copy.deepcopy(cases),
            "cells": [list(cell) for cell in cells],
            "seeds": {c["id"]: dict(base["seeds"][c["id"]]) for c in characters},
            "poses": {
                p: copy.deepcopy(base["poses"][p]) for p in dict.fromkeys(c["pose"] for c in cases)
            },
            "check": copy.deepcopy(check["check"]),
        }
    )
    # What V0 is, for the report: the screen's own CFG and the baseline arm's units (the baseline pictures are not regenerated).
    plan["check"]["baseline"] = {
        **baseline,
        "cfg_scale": base["recipe"]["cfg_scale"],
        "units": copy.deepcopy(base_arm["identity_units"]),
    }
    return plan


def canonical_json(plan: Mapping[str, Any]) -> str:
    """Sorted keys, ``,`` and ``:`` separators, ASCII: the bytes the digest covers."""

    return json.dumps(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def plan_digest(plan: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(plan).encode("ascii")).hexdigest()


def arms_of(plan: Mapping[str, Any]) -> tuple[str, ...]:
    order = plan.get("arm_order")
    if order:
        return tuple(arm for arm in order if arm in plan["arms"])
    return tuple(arm for arm in ARMS if arm in plan["arms"])


def estimate_minutes(plan: Mapping[str, Any]) -> tuple[int, int]:
    arms = arms_of(plan)
    own = plan.get("check", {}).get("estimate")
    per_arm = {a: tuple(own["arm_minutes"]) if own else ARM_MINUTES[a] for a in arms}
    start = tuple(own["start_minutes"]) if own else START_MINUTES
    low = sum(per_arm[a][0] for a in arms) + start[0] * len(arms)
    high = sum(per_arm[a][1] for a in arms) + start[1] * len(arms)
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


def cells_of(plan: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The ``(character, case)`` pictures of one arm, in run order: the plan's own ``cells``, else every character by every case."""

    if plan.get("cells"):
        return [(str(character), str(case)) for character, case in plan["cells"]]
    return [(c["id"], k["case"]) for c in plan["characters"] for k in plan["cases"]]


def jobs_of(plan: Mapping[str, Any], arm: str) -> list[Job]:
    """The arm's jobs in run order (the screen's 12: character by character, case by case)."""

    return [
        Job(arm, character, case, int(plan["seeds"][character][case]))
        for character, case in cells_of(plan)
    ]


def all_jobs(plan: Mapping[str, Any]) -> list[Job]:
    return [job for arm in arms_of(plan) for job in jobs_of(plan, arm)]


def job_count(plan: Mapping[str, Any]) -> int:
    return len(arms_of(plan)) * len(cells_of(plan))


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
