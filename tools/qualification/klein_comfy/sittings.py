"""The blind A/B sitting: eight pairs, "Which picture is better?", through the existing ``answer_file`` adapter.

The sitting carries ids and pictures only. Which arm is A or B stays in ``sittings/<task_id>.key.json`` in the study
folder. The order is a pure function of the entry id, so building the sitting twice gives the same sitting.
"""

from __future__ import annotations

# Rating-set rules: this builder gives no prompt or on-purpose note; its pairs are two engines on one prompt, judged as pictures.
# A new set from it adds both (and any input pictures) as tools/review_gateway_rating.py asks.
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from src.video.video_eval_rating_task import SCHEMA, register_rating_task
from tools.qualification.klein_comfy.collect import paired_entries
from tools.qualification.klein_comfy.study import COMFY, FORGE, STUDY_ID, read_json, sha256_text

TASK_ID = f"{STUDY_ID}-parity-01"
QUESTION = "Which picture is better?"
INSTRUCTIONS = "Two pictures were made from the same prompt. Pick the one you think is better, or Same when you cannot say."
CRITERIA = [{"criterion_id": "better", "label": QUESTION, "type": "choice", "required": True}]


def item_id(entry_id: str) -> str:
    return f"i-{sha256_text(f'{STUDY_ID}|{entry_id}')[:12]}"


def forge_is_a(entry_id: str) -> bool:
    """A fixed coin per entry: the first bit of the digest decides which arm is shown as A."""

    return int(sha256_text(f"{STUDY_ID}|order|{entry_id}")[0], 16) % 2 == 0


def build_items(
    root: Path, collected: dict[str, Any]
) -> tuple[list[dict[str, Any]], dict[str, dict[str, str]], dict[str, Path]]:
    """``(spec items, key, {clip path: source file})`` of every entry that has a picture from both arms."""

    items, key, copies = [], {}, {}
    for entry_id in paired_entries(collected):
        ident = item_id(entry_id)
        order = (FORGE, COMFY) if forge_is_a(entry_id) else (COMFY, FORGE)
        clips = []
        for clip_id, arm in zip(("A", "B"), order, strict=True):
            relative = f"sitting/{ident}-{clip_id}.png"
            clips.append({"clip_id": clip_id, "label": clip_id, "path": relative})
            copies[relative] = root / collected["arms"][arm][entry_id]["file"]
        items.append({"item_id": ident, "clips": clips})
        key[ident] = {"entry_id": entry_id, "A": order[0], "B": order[1]}
    items.sort(key=lambda item: item["item_id"])
    return items, key, copies


def build_sitting(root: Path, rating_folder: Path | None, *, register: bool) -> dict[str, Any]:
    """Describe the sitting; with ``register`` copy the pictures, register it and write the blind key."""

    collected = read_json(root / "collected.json")
    items, key, copies = build_items(root, collected)
    if not items:
        raise ValueError("no entry has a picture from both arms; run both arms and collect first")
    facts: dict[str, Any] = {"task_id": TASK_ID, "pairs": len(items), "registered": False}
    if not register:
        return facts
    if rating_folder is None:
        raise ValueError("a rating folder is needed to register")
    if (root / "sittings" / f"{TASK_ID}.key.json").exists():
        raise FileExistsError(f"{TASK_ID} is already registered")
    for relative, source in copies.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    (root / "answers").mkdir(parents=True, exist_ok=True)
    register_rating_task(
        {
            "schema": SCHEMA,
            "task_id": TASK_ID,
            "title": "Klein picture pairs",
            "kind": "pairs",
            "instructions": INSTRUCTIONS,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "root": str(root),
            "criteria": CRITERIA,
            "items": items,
            "result": {"adapter": "answer_file", "path": f"answers/{TASK_ID}.json"},
        },
        rating_folder,
    )
    atomic_write_json(root / "sittings" / f"{TASK_ID}.key.json", {"items": key}, indent=1)
    facts["registered"] = True
    return facts
