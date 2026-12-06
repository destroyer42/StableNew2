"""The CONT-3 plan block, its digest, the source pictures and their crops, and the arm forms.

``plan.json`` is the block the owner approves; its canonical-JSON SHA-256 is the plan digest. The CONT-3 work package holds
the same block between its ``cont3-plan`` markers, and a test keeps the two equal. Nothing here touches a GPU, a runtime or
the network; the one file read is each source picture, resolved by SHA-256 and never by name.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

PLAN_FILE = Path(__file__).with_name("plan.json")
PLAN_SCHEMA = "stablenew.cont3-screen-plan.v1"
#: Stage ids in run order; each is one suite on the headless runner (``parent`` makes the hand-off frames).
STAGES = ("parent", "A", "B", "C")
#: The workflow ids that are experimental in the catalog: their arms carry the suite's own recorded opt-in.
EXPERIMENTAL_WORKFLOWS = frozenset({"wan22_i2v_a14b_svi"})
#: Estimated GPU minutes (low, high) per stage, from the work package's run-cost table (SVI-TEST segment times scaled).
STAGE_MINUTES = {"parent": (20, 28), "A": (32, 42), "B": (67, 75), "C": (60, 63)}


class SourceRefused(Exception):
    """A source picture is missing or changed; ``problems`` says each one. Nothing is generated."""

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


def without_arm_c(plan: Mapping[str, Any]) -> dict[str, Any]:
    """The plan the owner may approve instead when C is dropped: arm C and the B-against-C rule are removed."""

    trimmed = copy.deepcopy(dict(plan))
    trimmed["arms"].pop("C", None)
    trimmed["pass_rule"].pop("b_against_c", None)
    return trimmed


def stages_of(plan: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(stage for stage in STAGES if stage in plan["arms"])


def parse_workflow(reference: str) -> tuple[str, str]:
    workflow_id, _at, version = reference.partition("@")
    return workflow_id, version


def arm_form(plan: Mapping[str, Any], stage: str) -> dict[str, Any]:
    """The suite arm's ``form``: the plan's workflow and version, the longest segment's length, and the opt-in."""

    arm = plan["arms"][stage]
    workflow_id, version = parse_workflow(arm["workflow"])
    form: dict[str, Any] = {
        "workflow_id": workflow_id,
        "workflow_version": version,
        "frame_count": max(frames for _name, frames, _rule in arm["segments"]),
    }
    if workflow_id in EXPERIMENTAL_WORKFLOWS:
        form["experimental_opt_in"] = True
    return form


def estimate_minutes(plan: Mapping[str, Any]) -> tuple[int, int]:
    stages = stages_of(plan)
    return sum(STAGE_MINUTES[s][0] for s in stages), sum(STAGE_MINUTES[s][1] for s in stages)


def job_count(plan: Mapping[str, Any]) -> int:
    return len(plan["cases"]) * len(stages_of(plan))


def prompt_for(case: Mapping[str, Any], motion: str, plan: Mapping[str, Any]) -> str:
    """``scene + space + motion`` (the plan's ``prompt_rule``)."""

    return f"{case['scene']} {plan['motions'][motion]}"


# ------------------------------------------------------------------ sources


@dataclass(frozen=True)
class PreparedSource:
    case_id: str
    original: Path
    original_sha256: str
    crop: Path
    crop_sha256: str


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def crop_to_png(original: Path, target: Path, size: Sequence[int]) -> str:
    """Scale to cover ``size`` (Lanczos), centre crop, save PNG; returns the PNG's SHA-256."""

    width, height = int(size[0]), int(size[1])
    with Image.open(original) as opened:
        image = opened.convert("RGB")
    scale = max(width / image.width, height / image.height)
    scaled = image.resize(
        (round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS
    )
    left, top = (scaled.width - width) // 2, (scaled.height - height) // 2
    target.parent.mkdir(parents=True, exist_ok=True)
    scaled.crop((left, top, left + width, top + height)).save(target, format="PNG")
    return file_sha256(target)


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
    """Each case's original by SHA-256 (a candidate is accepted only when its bytes hash to the plan's digest)."""

    wanted = {case["original_sha256"]: case["case"] for case in plan["cases"]}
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
        case_id = wanted.get(digest)
        if case_id and case_id not in found:
            found[case_id] = path
    missing = [
        f"{case['case']}: no file with SHA-256 {case['original_sha256'][:12]}..."
        for case in plan["cases"]
        if case["case"] not in found
    ]
    return found, missing


def prepare_sources(
    plan: Mapping[str, Any], out_dir: Path, label_file: Path | None, search_dirs: Iterable[Path]
) -> list[PreparedSource]:
    """Resolve every original, crop it, and refuse any whose crop is not the byte-identical file the plan names."""

    originals, problems = find_originals(plan, label_file, search_dirs)
    prepared: list[PreparedSource] = []
    for case in plan["cases"]:
        original = originals.get(case["case"])
        if original is None:
            continue
        crop = out_dir / f"{case['case']}.png"
        digest = crop_to_png(original, crop, plan["size"])
        if digest != case["crop_480x832_sha256"]:
            problems.append(
                f"{case['case']}: the crop is {digest[:12]}..., the plan names "
                f"{case['crop_480x832_sha256'][:12]}... (a different Pillow PNG encoder can change the bytes)"
            )
            continue
        prepared.append(
            PreparedSource(case["case"], original, case["original_sha256"], crop, digest)
        )
    if problems:
        raise SourceRefused(problems)
    return prepared
