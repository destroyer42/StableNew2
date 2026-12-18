"""VIDEO-09B: the blind To Rate sitting ``face-detail-09b`` (detailer off against on, per CONT-6 clip).

Each item shows the CONT-6 original picture and two clips A and B; which is detailed lives only in the keys folder, and
the A/B order is a fixed hash of the seed, not the arm. Questions: identity (CONT-6's scale) and seams or flicker.
Registration is the app's own path. The character-LoRA arm is added later as a third clip by passing ``arms``.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from src.video.video_eval_rating_task import SCHEMA, validate_spec
from tools.qualification.bernini_trial.sittings import (
    SittingRefused,
    _neutral,
    neutral_encode,
    register,
)
from tools.review_gateway_rating import _now

TASK_ID = "face-detail-09b"
TITLE = "Same person, clean clip?"
INSTRUCTIONS = (
    "Each item has the original picture and clips A and B of the same scene. Watch each clip to the end and answer "
    "both questions under it."
)
IDENTITY = (
    ("95_or_more", "95% or more"),
    ("85_to_94", "85 to 94%"),
    ("70_to_84", "70 to 84%"),
    ("under_70", "Under 70%"),
)
SEAMS = (("none", "None"), ("slight", "Slight"), ("clear", "Clear (a box, a pop or a flicker)"))
QUESTIONS = (
    (
        "identity",
        "How much is this still the person in the picture, at the last moment you can clearly see the face?",
        IDENTITY,
    ),
    ("seams", "Any seams, boxes or flicker around the face?", SEAMS),
)
_FORBIDDEN = re.compile(r"(detail|detailer|lora|\boff\b|\bon\b|arm|paste)", re.IGNORECASE)


def build_sitting(
    clips: Mapping[str, Mapping[str, Path]],
    pictures: Mapping[str, Path],
    sitting_dir: Path,
    keys_dir: Path,
    *,
    seed: int = 9100,
    encode: Callable[[Path, Path], None] | None = None,
) -> dict[str, Any]:
    """``clips``: item name -> {arm name: finished clip}; ``pictures``: item name -> the CONT-6 original picture."""

    encode = encode or neutral_encode
    if sitting_dir.exists():
        raise SittingRefused(f"{sitting_dir} exists; a sitting is never rebuilt over its answers")
    short = [
        name
        for name, arms in clips.items()
        if len(arms) < 2 or not all(p.is_file() for p in arms.values())
    ]
    if short or not clips:
        raise SittingRefused(f"clips missing for: {', '.join(short) or 'all'}")
    (sitting_dir / "clips").mkdir(parents=True)
    (sitting_dir / "sources").mkdir()
    items, key = [], {}
    for number, name in enumerate(sorted(clips, key=lambda n: _neutral(seed, TASK_ID, n)), start=1):
        item_id = f"s{number:02d}"
        shutil.copyfile(pictures[name], sitting_dir / "sources" / f"{item_id}.png")
        arms = sorted(clips[name], key=lambda a: _neutral(seed, f"{TASK_ID}:{name}", a))
        slots = []
        for letter, arm in zip("ABC", arms):
            encode(clips[name][arm], sitting_dir / "clips" / f"{item_id}_{letter}.mp4")
            slots.append(
                {"clip_id": letter, "label": letter, "path": f"clips/{item_id}_{letter}.mp4"}
            )
        items.append({"item_id": item_id, "reference": f"sources/{item_id}.png", "clips": slots})
        key[item_id] = {"clip": name, "order": dict(zip("ABC", arms))}
    keys_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        keys_dir / "key.json", {"task_id": TASK_ID, "seed": seed, "key": key}, indent=1
    )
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
                "criterion_id": cid,
                "label": label,
                "type": "enum",
                "required": True,
                "options": [{"value": v, "label": text} for v, text in options],
            }
            for cid, label, options in QUESTIONS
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
    return {"items": len(items), "spec": str(spec_path)}


def register_sitting(spec_path: Path, rating_folder: Path | None = None) -> Path:
    if rating_folder is None:
        from src.app.review_gateway_ratings import default_rating_folder

        rating_folder = default_rating_folder()
    return register(spec_path, rating_folder)
