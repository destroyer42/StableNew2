"""The CHAIN-3 plan and the private people file: loading, checking, the digest and the expected time (no GPU).

``plan.json`` holds the settings, prompts, seeds and verdict rules. Who is in the test is in a people file outside the
repository: pictures, LoRA files and trigger words, each file with its SHA-256. The run digest covers both.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from src.video.wan_helper_loras import HELPER_STRENGTH_MAX, HELPER_STRENGTH_MIN
from src.video.workflow_catalog_wan_a14b import WAN_A14B_MAX_CROP_FRACTION
from tools.qualification.cont5_identity import plan as cont5_plan

PLAN_FILE = Path(__file__).with_name("plan.json")
REPO_ROOT = Path(__file__).resolve().parents[3]
PLAN_SCHEMA = "stablenew.chain3-character-lora.v1"
PEOPLE_SCHEMA = "stablenew.chain3-people.v1"
TODAY, LORA = "today", "lora"
ARMS = (TODAY, LORA)
HALVES = ("high", "low")
HOPS = (1, 2, 3)
WARM_UP = "warmup"
PERSON_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
SourceRefused = cont5_plan.SourceRefused
file_sha256 = cont5_plan.file_sha256


def load_plan(path: Path = PLAN_FILE) -> dict[str, Any]:
    plan = json.loads(path.read_text(encoding="utf-8"))
    if plan.get("schema") != PLAN_SCHEMA:
        raise ValueError(f"{path} is not a {PLAN_SCHEMA}")
    return plan


def _pinned(
    entry: Any, label: str, base: Path, problems: list[str], suffix: str = ""
) -> dict[str, str] | None:
    """``{path, sha256}`` of one file of the people file, checked on disk."""

    if not isinstance(entry, Mapping) or not entry.get("path"):
        problems.append(f"{label}: no path is given")
        return None
    path = (base / str(entry["path"])).resolve()
    if not path.is_file():
        problems.append(f"{label}: {path} is missing")
        return None
    if suffix and path.suffix.lower() != suffix:
        problems.append(f"{label}: {path} is not a {suffix} file")
        return None
    actual = file_sha256(path)
    if entry.get("sha256") != actual:
        said = "has changed" if entry.get("sha256") else "has no SHA-256 in the people file"
        problems.append(f"{label}: {path} {said}; the file's SHA-256 is {actual}")
        return None
    return {"path": str(path), "sha256": actual}


def _loras(raw: Any, label: str, base: Path, problems: list[str]) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, Mapping) or set(raw) - set(HALVES):
        problems.append(f"{label}: loras names a file for high, low or both")
        return {}
    found = {}
    for half, entry in raw.items():
        name = f"{label}: {half}-noise LoRA"
        pinned = _pinned(entry, name, base, problems, ".safetensors")
        strength = entry.get("strength") if isinstance(entry, Mapping) else None
        if (
            isinstance(strength, bool)
            or not isinstance(strength, int | float)
            or not HELPER_STRENGTH_MIN <= strength <= HELPER_STRENGTH_MAX
        ):
            problems.append(
                f"{name}: strength must be {HELPER_STRENGTH_MIN} to {HELPER_STRENGTH_MAX}, the app's own range"
            )
        elif pinned:
            found[half] = {**pinned, "strength": float(strength)}
    return found


def load_people(path: Path, plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Everyone in the people file, checked; raises ``SourceRefused`` listing every problem.

    A person whose entry has no ``loras`` is in the today arm only. A LoRA that is named but missing is a problem, never
    a silent today-only, and one LoRA file never serves two people.
    """

    path = Path(path).resolve()
    if path.is_relative_to(REPO_ROOT):
        raise SourceRefused([f"{path} is inside the repository; the people file is private"])
    if not path.is_file():
        raise SourceRefused([f"the people file {path} is missing (its format is in README.md)"])
    data = json.loads(path.read_text(encoding="utf-8"))
    raw = data.get("people") if isinstance(data, dict) else None
    if not isinstance(raw, list) or data.get("schema") != PEOPLE_SCHEMA:
        raise SourceRefused([f"{path} is not a {PEOPLE_SCHEMA}"])
    problems: list[str] = []
    if not 1 <= len(raw) <= int(plan["people"]):
        problems.append(f"{len(raw)} people; the plan has places for 1 to {plan['people']}")
    people: list[dict[str, Any]] = []
    owners: dict[str, str] = {}
    for number, entry in enumerate(raw[: int(plan["people"])]):
        pid = str(entry.get("id") or "") if isinstance(entry, Mapping) else ""
        if not PERSON_ID.fullmatch(pid) or pid == WARM_UP or pid in {p["id"] for p in people}:
            problems.append(f"person {number + 1}: id {pid!r} is not a new lower-case word")
            continue
        person: dict[str, Any] = {
            "id": pid,
            "trigger": str(entry.get("trigger") or "").strip(),
            "description": str(entry.get("description") or "").strip() or "The person",
            "seeds": list(plan["seeds"][number]),
            "start_picture": _pinned(
                entry.get("start_picture"), f"{pid}: start picture", path.parent, problems
            ),
            "original_picture": _pinned(
                entry.get("original_picture"), f"{pid}: original picture", path.parent, problems
            ),
            "loras": _loras(entry.get("loras") or {}, pid, path.parent, problems),
        }
        if entry.get("loras") and "trigger" not in entry:
            problems.append(f"{pid}: a person with a LoRA needs its trigger (it may be empty)")
        for sha in {item["sha256"] for item in person["loras"].values()}:
            if owners.setdefault(sha, pid) != pid:
                problems.append(f"{pid}: its LoRA is the file of {owners[sha]}")
        if person["start_picture"]:
            person["size"], lost = size_for(plan, Path(person["start_picture"]["path"]))
            if lost > WAN_A14B_MAX_CROP_FRACTION:
                problems.append(
                    f"{pid}: the start picture would lose {lost:.0%} to fit {person['size']}; crop it first"
                )
        people.append(person)
    if problems:
        raise SourceRefused(problems)
    return people


def size_for(plan: Mapping[str, Any], picture: Path) -> tuple[list[int], float]:
    """The plan's size nearest the picture's shape, and the share of the picture its crop loses."""

    with Image.open(picture) as image:
        width, height = ImageOps.exif_transpose(image).size

    def lost(size: Sequence[int]) -> float:
        one, other = width / height, size[0] / size[1]
        return 1 - min(one, other) / max(one, other)

    best = min(plan["sizes"], key=lost)
    return [int(v) for v in best], lost(best)


def run_digest(plan: Mapping[str, Any], people: Sequence[Mapping[str, Any]]) -> str:
    """Covers the plan and everyone in the test: words, seeds and every file's SHA-256, but not where a file lies."""

    def without_paths(value: Any) -> Any:
        if isinstance(value, Mapping):
            return {k: without_paths(v) for k, v in value.items() if k != "path"}
        return value

    covered = {"plan": dict(plan), "people": [without_paths(p) for p in people]}
    return hashlib.sha256(cont5_plan.canonical_json(covered).encode("utf-8")).hexdigest()


def arms_of(person: Mapping[str, Any]) -> tuple[str, ...]:
    return ARMS if person["loras"] else (TODAY,)


def person_of(people: Sequence[Mapping[str, Any]], pid: str) -> Mapping[str, Any]:
    return next(p for p in people if p["id"] == pid)


def hop_key(pid: str, arm: str, hop: int) -> str:
    return f"{pid}__{arm}__h{hop}"


def prompt_of(plan: Mapping[str, Any], person: Mapping[str, Any], hop: int) -> str:
    """One hop's prompt. The trigger words are in both arms, so the LoRA is the only difference."""

    text = plan["hops"][hop - 1].replace("{person}", person["description"])
    return f"{person['trigger']}, {text}" if person["trigger"] else text


def view(plan: Mapping[str, Any], people: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The plan as CONT-5's runner reads it: one case for every clip."""

    first = people[0]
    cases = [
        {
            "case": WARM_UP,
            "seed": int(plan["warm_up_seed"]),
            "prompt": prompt_of(plan, first, 1),
            "size": first["size"],
        }
    ]
    for person in people:
        for arm in arms_of(person):
            for hop in HOPS:
                cases.append(
                    {
                        "case": hop_key(person["id"], arm, hop),
                        "seed": int(person["seeds"][hop - 1]),
                        "prompt": prompt_of(plan, person, hop),
                        "size": person["size"],
                    }
                )
    return {**plan, "cases": cases}


def lora_name(person: Mapping[str, Any], half: str) -> str:
    """The name a person's LoRA has in the run folder, where this test's ComfyUI finds it."""

    return f"chain3_{person['id']}_{half}_{person['loras'][half]['sha256'][:12]}.safetensors"


def expected_seconds(plan: Mapping[str, Any], arms: Sequence[str]) -> int:
    """From measured clip times: ``arms`` are the counted clips in run order; changing arm reloads the experts."""

    times = plan["times"]
    changes = sum(1 for a, b in zip(arms, arms[1:], strict=False) if a != b)
    return int(
        times["start_seconds"]
        + times["warm_up_seconds"]
        + changes * times["arm_change_seconds"]
        + (len(arms) - changes) * times["same_arm_seconds"]
    )
