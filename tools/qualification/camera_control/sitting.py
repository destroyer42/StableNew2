"""The one blind To Rate sitting and the reading of its answers.

Each item shows the start picture, what was asked, and one clip. The text is the same for every arm; which arm made the
clip is only in the keys folder. The pass rule is CAM-343's, applied to each camera tool against the words arm.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from PIL import Image

from src.utils.atomic_io import atomic_write_json
from src.video.video_eval_rating_task import SCHEMA, validate_spec
from tools.qualification.bernini_trial.run import Layout
from tools.qualification.bernini_trial.sittings import (
    YES_PARTLY_NO,
    SittingRefused,
    _neutral,
    neutral_encode,
    register,
)
from tools.qualification.camera_control import plan as plan_mod
from tools.review_gateway_rating import _now

TASK_ID = "camera-control-video11"
TITLE = "Camera moves"
INSTRUCTIONS = (
    "Each item has the start picture, what was asked, and one clip. Say whether the clip did what was asked, "
    "whether it is still the same person, and how good the clip is overall."
)
OVERALL = tuple((str(n), str(n)) for n in (1, 2, 3, 4, 5))
CRITERIA = (
    ("asked", "Did what was asked", YES_PARTLY_NO),
    ("person", "Same person", YES_PARTLY_NO),
    ("overall", "Overall (5 is best)", OVERALL),
)
_FORBIDDEN = re.compile(r"(?<![a-z])(fun|uni3c|words|wan2|a14b|arm|speed)(?![a-z])", re.IGNORECASE)


def asked_text(move: str) -> str:
    text = plan_mod.MOVES[move][1] if move in plan_mod.MOVES else plan_mod.EXTENDED[move]
    return f"Asked for: {text}."


def build_sitting(
    plan: Mapping[str, Any],
    layout: Layout,
    results: Mapping[str, Any],
    sitting_dir: Path,
    keys_dir: Path,
    *,
    encode: Callable[[Path, Path], None] | None = None,
) -> dict[str, Any]:
    if sitting_dir.exists():
        raise SittingRefused(f"{sitting_dir} exists; a sitting is never rebuilt over its answers")
    encode = encode or neutral_encode
    done = {r["clip_id"]: r for r in results["rows"] if r["status"] == "completed"}
    every = plan_mod.clips_of(plan)
    units = sorted(
        (c for c in every if c.clip_id in done),
        key=lambda c: _neutral(plan["seed"], TASK_ID, c.clip_id),
    )
    if not units:
        raise SittingRefused("no clip finished, so there is nothing to rate")
    (sitting_dir / "clips").mkdir(parents=True)
    (sitting_dir / "sources").mkdir()
    items, key = [], {}
    for number, clip in enumerate(units, start=1):
        item_id = f"s{number:02d}"
        encode(Path(done[clip.clip_id]["path"]), sitting_dir / "clips" / f"{item_id}.mp4")
        entry = plan_mod.picture_of(plan, clip.picture)
        with Image.open(layout.inputs / plan_mod.prepared_name(entry)) as picture:
            picture.save(sitting_dir / "sources" / f"{item_id}.png")
        items.append(
            {
                "item_id": item_id,
                "context": asked_text(clip.move),
                "reference": f"sources/{item_id}.png",
                "clips": [{"clip_id": "A", "label": "A", "path": f"clips/{item_id}.mp4"}],
            }
        )
        key[item_id] = {
            "clip_id": clip.clip_id,
            "arm": clip.arm,
            "picture": clip.picture,
            "move": clip.move,
            "speed": clip.speed,
            "wording": clip.wording,
        }
    keys_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(keys_dir / "key.json", {"task_id": TASK_ID, "key": key}, indent=1)
    spec = {
        "schema": SCHEMA,
        "task_id": TASK_ID,
        "title": TITLE,
        "kind": "scores",
        "instructions": INSTRUCTIONS,
        "created_at": _now(),
        "root": str(sitting_dir.resolve()),
        "criteria": [
            {
                "criterion_id": ident,
                "label": label,
                "type": "enum",
                "required": True,
                "options": [{"value": v, "label": text} for v, text in options],
            }
            for ident, label, options in CRITERIA
        ],
        "items": items,
        "result": {"adapter": "answer_file", "path": f"answers/{TASK_ID}.json"},
    }
    validate_spec(spec)
    shown = json.dumps({k: v for k, v in spec.items() if k not in ("root", "task_id", "result")})
    if hit := _FORBIDDEN.search(shown):
        raise SittingRefused(f"the sitting text names an arm: {hit.group(0)!r}")
    spec_path = sitting_dir / "rating_set.json"
    spec_path.write_text(json.dumps(spec, indent=1), encoding="utf-8")
    return {"items": len(items), "missing": len(every) - len(units), "spec": str(spec_path)}


def register_sitting(spec_path: Path, rating_folder: Path | None = None) -> Path:
    if rating_folder is None:
        from src.app.review_gateway_ratings import default_rating_folder

        rating_folder = default_rating_folder()
    return register(spec_path, rating_folder)


def score(sitting_dir: Path, keys_dir: Path) -> dict[str, Any]:
    """Per arm and move: answered, ``yes`` counts and mean overall; then CAM-343's verdict for each camera tool.

    ``wordings`` reads each of a move's three wordings on its own; ``cells`` still holds them together. It comes from the
    sitting's key and answers, so scoring an earlier sitting again adds it.
    """

    key = json.loads((keys_dir / "key.json").read_text(encoding="utf-8"))["key"]
    answers_file = sitting_dir / "answers" / f"{TASK_ID}.json"
    answers = (
        json.loads(answers_file.read_text(encoding="utf-8")).get("answers", [])
        if answers_file.is_file()
        else []
    )
    cells: dict[str, dict[str, Any]] = {}
    wordings: dict[str, dict[str, Any]] = {}
    for answer in answers:
        values, entry = answer.get("values", {}), key[answer["item_id"]]
        if not all(values.get(ident) for ident, _, _ in CRITERIA) or entry["speed"] != 1.0:
            continue
        name = f"{entry['arm']}:{entry['move']}"
        _count(cells, name, values)
        if wording := entry.get("wording", 0):
            _count(wordings, f"{name}:{wording}", values)
            text = plan_mod.WORDINGS[entry["move"]][wording - 1]
            wordings[f"{name}:{wording}"]["text"] = text
    for cell in (*cells.values(), *wordings.values()):
        cell["overall"] = round(cell["overall"] / cell["answered"], 2)
    return {
        "cells": cells,
        "wordings": dict(sorted(wordings.items())),
        "tools": {arm: _verdict(cells, arm) for arm in (plan_mod.ARM_FUN, plan_mod.ARM_UNI3C)},
    }


def _count(cells: dict[str, dict[str, Any]], name: str, values: Mapping[str, Any]) -> None:
    cell = cells.setdefault(name, {"answered": 0, "asked_yes": 0, "person_yes": 0, "overall": 0.0})
    cell["answered"] += 1
    cell["asked_yes"] += values["asked"] == "yes"
    cell["person_yes"] += values["person"] == "yes"
    cell["overall"] += float(values["overall"])


def _verdict(cells: Mapping[str, Mapping[str, Any]], arm: str) -> dict[str, Any]:
    """A move passes when right on both pictures, better than or as right as words, and at most 0.5 below it overall.

    CAM-343 also lets an equally right move pass on better steadiness, which the sitting does not ask; a tie in rightness
    passes here only if the overall score is at least the words arm's. ``None`` while answers are missing.
    """

    moves: dict[str, bool | None] = {}
    for move in plan_mod.MOVES:
        tool, words = cells.get(f"{arm}:{move}"), cells.get(f"{plan_mod.ARM_WORDS}:{move}")
        if not tool or not words or tool["answered"] < 2 or words["answered"] < 2:
            moves[move] = None
            continue
        right = tool["asked_yes"] == 2
        ahead = words["asked_yes"] < 2 or tool["overall"] >= words["overall"]
        moves[move] = right and ahead and words["overall"] - tool["overall"] <= 0.5
    known = [v for v in moves.values() if v is not None]
    passed = sum(1 for v in known if v)
    overall = True if passed >= 2 else (False if len(known) == len(moves) else None)
    return {"moves": moves, "passes": overall}
