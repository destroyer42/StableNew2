"""The blind sitting of 24 pairs and the pass rule of section 9. Which engine made a side is only in the key file."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from src.utils.atomic_io import atomic_write_json
from src.video.video_eval_rating_task import SCHEMA, validate_spec
from tools.qualification.bernini_trial.sittings import SittingRefused, _neutral
from tools.qualification.comfy_facepass import plan as plan_mod
from tools.qualification.comfy_facepass.checks import passes_of
from tools.review_gateway_rating import _now

TASK_ID = "comfy-facepass-compare"
#: Asked first when the original is shown: a repair is judged by whether it repaired, then against the other.
FIXED = (
    "fixed",
    "Did it fix it? Compare with the original.",
    (("A", "Only A"), ("B", "Only B"), ("both", "Both"), ("neither", "Neither")),
)
CRITERIA = (
    ("better", "Which face or hand looks better?", (("A", "A"), ("B", "B"), ("same", "Same"))),
    (
        "broken",
        "Is one broken (seam, wrong face, extra fingers)?",
        (("none", "No"), ("A", "A"), ("B", "B"), ("both", "Both")),
    ),
)


def _resave(source: Any, target: Path) -> None:
    """Saved again from pixels, so no metadata names the engine."""

    with Image.open(source) as image:
        Image.fromarray(np.asarray(image.convert("RGB"))).save(target)


def build_sitting(
    plan: Mapping[str, Any],
    results: Mapping[str, Any],
    folder: Path,
    key_file: Path,
    task_id: str = TASK_ID,
) -> dict[str, Any]:
    rows = passes_of(results)
    engines = (plan_mod.FORGE, plan_mod.COMFY)
    pairs = [
        (c["id"], {engine: rows[c["id"], engine]["output"] for engine in engines})
        for c in plan["cases"]
    ]
    originals = {c["id"]: c["path"] for c in plan["cases"]}
    return write_pairs(
        pairs,
        plan_mod.plan_digest(plan),
        folder,
        key_file,
        task_id,
        instructions="The original is on top, with two repairs of it. Look at the faces and hands.",
        originals=originals,
    )


def write_pairs(
    pairs: Sequence[tuple[str, Mapping[str, Any]]],
    digest: str,
    folder: Path,
    key_file: Path,
    task_id: str,
    *,
    title: str = "Two repairs of the same picture",
    instructions: str = "Each pair is one picture repaired twice. Look at the faces and hands.",
    originals: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """``pairs``: ``(case, {side name: picture path})`` with two sides each.

    With ``originals`` (``{case: picture path}``) this is a repair set: each item shows the original and "did it fix
    it?" comes first. The file then carries ``set_type``, which ``review_gateway_rating register`` reads and removes.
    """

    if folder.exists() or key_file.exists():
        raise SittingRefused("a sitting is never rebuilt over its answers or its key")
    pictures = dict(pairs)
    units = sorted(pictures, key=lambda case: _neutral(0, task_id, f"{digest}-{case}"))
    (folder / "clips").mkdir(parents=True)
    items, key = [], {}
    if originals is not None:
        (folder / "sources").mkdir()
    for number, case in enumerate(units, start=1):
        item_id = f"s{number:02d}"
        engines = tuple(pictures[case])
        if number % 2:
            engines = engines[::-1]  # each engine is A in half of the pairs
        clips = []
        for label, engine in zip("AB", engines, strict=True):
            name = f"clips/{item_id}{label}.png"
            _resave(pictures[case][engine], folder / name)
            clips.append({"clip_id": label, "label": label, "path": name})
        item: dict[str, Any] = {"item_id": item_id, "clips": clips}
        if originals is not None:
            item["reference"] = f"sources/{item_id}.png"
            _resave(originals[case], folder / item["reference"])
        items.append(item)
        key[item_id] = {"case": case, "engines": dict(zip("AB", engines, strict=True))}
    spec = {
        "schema": SCHEMA,
        "task_id": task_id,
        "title": title,
        "kind": "choice",
        "instructions": instructions,
        "created_at": _now(),
        "root": str(folder.resolve()),
        "criteria": [
            {
                "criterion_id": ident,
                "label": label,
                "type": "enum",
                "required": True,
                "options": [{"value": value, "label": text} for value, text in options],
            }
            for ident, label, options in ((FIXED, *CRITERIA) if originals is not None else CRITERIA)
        ],
        "items": items,
        "result": {"adapter": "answer_file", "path": f"answers/{task_id}.json"},
    }
    validate_spec(spec)
    if originals is not None:
        spec["set_type"] = "repair"
    key_file.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(key_file, {"task_id": task_id, "key": key}, indent=1)
    atomic_write_json(folder / "rating_set.json", spec, indent=1)
    return {"items": len(items), "spec": str(folder / "rating_set.json")}


def read_answers(folder: Path, key_file: Path) -> list[dict[str, Any]]:
    kept = json.loads(key_file.read_text(encoding="utf-8"))
    key, path = kept["key"], folder / "answers" / f"{kept['task_id']}.json"
    answers = (
        json.loads(path.read_text(encoding="utf-8")).get("answers", []) if path.is_file() else []
    )
    return [
        {
            **key[a["item_id"]],
            **{
                ident: a["values"][ident]
                for ident, _, _ in (*CRITERIA, FIXED)
                if ident in a["values"]
            },
        }
        for a in answers
        if all((a.get("values") or {}).get(ident) for ident, _, _ in CRITERIA)
    ]


def score(
    plan: Mapping[str, Any], answers: Sequence[Mapping[str, Any]], machine_passed: bool
) -> dict[str, Any]:
    """``passes`` is ``None`` until every pair is answered."""

    points = {plan_mod.FORGE: 0.0, plan_mod.COMFY: 0.0}
    broken = {plan_mod.FORGE: 0, plan_mod.COMFY: 0}
    for answer in answers:
        engines = answer["engines"]
        if answer["better"] == "same":
            for engine in points:
                points[engine] += 0.5
        else:
            points[engines[answer["better"]]] += 1
        for side, engine in engines.items():
            broken[engine] += answer["broken"] in (side, "both")
    rules = plan["rules"]
    passes = None
    if len(answers) == len(plan["cases"]):
        passes = (
            machine_passed
            and points[plan_mod.FORGE] <= rules["forge_points_at_most"]
            and broken[plan_mod.COMFY] - broken[plan_mod.FORGE] <= rules["extra_broken_at_most"]
        )
    return {
        "answered": len(answers),
        "points": points,
        "broken": broken,
        "machine_checks_passed": machine_passed,
        "passes": passes,
    }


__all__ = ["CRITERIA", "TASK_ID", "build_sitting", "read_answers", "score", "write_pairs"]
