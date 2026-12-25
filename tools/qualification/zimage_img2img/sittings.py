"""The blind phone sittings: source and one result side by side, three enum questions, at most 11 items each.

Item ids are digests and items are ordered by them, so the order says nothing about strength. Which file, source or
denoise an item is stays in ``sittings/<task_id>.key.json`` in the study folder. Result pictures are re-saved from
their pixels so no embedded generation metadata reaches the phone.
"""

from __future__ import annotations

# Rating-set rules: this builder gives no prompt or on-purpose note; its instructions compare each result with its source.
# A new set from it adds both (and any input pictures) as tools/review_gateway_rating.py asks.
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image

from src.utils.atomic_io import atomic_write_json
from src.video.video_eval_rating_task import SCHEMA, register_rating_task
from tools.qualification.zimage_img2img.plan import (
    MAX_PER_SITTING,
    STUDY_ID,
    Study,
    read_json,
    sha256_text,
)

KIND = "rework"


def _criterion(criterion_id: str, label: str, options: Sequence[tuple[str, str]]) -> dict[str, Any]:
    return {
        "criterion_id": criterion_id,
        "label": label,
        "type": "enum",
        "required": True,
        "options": [{"value": value, "label": text} for value, text in options],
    }


CRITERIA = [
    _criterion(
        "difference",
        "How different from the source?",
        [
            ("same", "Same picture"),
            ("little", "A little changed"),
            ("clearly", "Clearly changed"),
            ("different", "A different picture"),
        ],
    ),
    _criterion(
        "quality",
        "Quality against the source",
        [
            ("worse", "Worse"),
            ("same", "The same"),
            ("better", "Better"),
            ("cant_tell", "Can't tell"),
        ],
    ),
    _criterion(
        "problems",
        "Problems",
        [
            ("none", "None"),
            ("face", "Face"),
            ("hands", "Hands"),
            ("artifacts", "Artifacts or seams"),
            ("several", "More than one"),
        ],
    ),
]
HELP = (
    "Each item shows the source (reference) and one re-worked result. Answer the three questions."
)


def keys(study: Study) -> dict[str, dict[str, Any]]:
    found = {}
    for path in sorted((study.root / "sittings").glob("*.key.json")):
        found[path.name.removesuffix(".key.json")] = read_json(path)
    return found


def item_id(job_id: str) -> str:
    return f"i-{sha256_text(job_id)[:12]}"


def _strip(source: Path, target: Path) -> None:
    """Copy the pixels only: no PNG text chunks, EXIF or file name that could say how it was made."""

    target.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as image:
        clean = Image.new(image.mode if image.mode in ("RGB", "RGBA", "L") else "RGB", image.size)
        clean.paste(image.convert(clean.mode))
        clean.save(target, format="PNG")


def register(study: Study, results: Sequence[dict[str, Any]], rating_folder: Path) -> list[str]:
    """Register sittings for completed results not yet in one. ``results`` are the runs' job rows."""

    listed = {
        key["job_id"] for sitting in keys(study).values() for key in sitting["items"].values()
    }
    pending = [
        row
        for row in results
        if row.get("status") == "completed" and row.get("path") and row["job_id"] not in listed
    ]
    items = sorted(((item_id(row["job_id"]), row) for row in pending), key=lambda pair: pair[0])
    (study.root / "sittings").mkdir(parents=True, exist_ok=True)
    (study.root / "answers").mkdir(parents=True, exist_ok=True)
    done = len(keys(study))
    registered = []
    chunks = [items[i : i + MAX_PER_SITTING] for i in range(0, len(items), MAX_PER_SITTING)]
    for number, chunk in enumerate(chunks, start=done + 1):
        task_id = f"{STUDY_ID}-{number:02d}"
        spec_items, key_items = [], {}
        for ident, row in chunk:
            reference = f"reference/{ident}.png"
            _strip(study.source_path(row["source"]), study.root / reference)
            _strip(Path(row["path"]), study.root / f"results/{ident}.png")
            spec_items.append(
                {
                    "item_id": ident,
                    "reference": reference,
                    "clips": [{"clip_id": "A", "label": "Result", "path": f"results/{ident}.png"}],
                }
            )
            key_items[ident] = {
                key: row[key] for key in ("job_id", "cell", "file", "source", "denoise", "stages")
            }
        spec = {
            "schema": SCHEMA,
            "task_id": task_id,
            "title": f"Z-Image re-work, set {number}",
            "kind": "scores",
            "instructions": HELP,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "root": str(study.root),
            "criteria": CRITERIA,
            "items": spec_items,
            "result": {"adapter": "answer_file", "path": f"answers/{task_id}.json"},
        }
        register_rating_task(spec, rating_folder)
        atomic_write_json(
            study.root / "sittings" / f"{task_id}.key.json", {"items": key_items}, indent=1
        )
        registered.append(task_id)
    return registered


def answered(study: Study) -> tuple[list[tuple[dict[str, Any], dict[str, str]]], list[str]]:
    """``(item key, values)`` of every answered item, and the sittings still without answers."""

    rows, waiting = [], []
    for task_id, key in keys(study).items():
        path = study.root / "answers" / f"{task_id}.json"
        if not path.is_file():
            waiting.append(task_id)
            continue
        for answer in read_json(path)["answers"]:
            rows.append((key["items"][answer["item_id"]], dict(answer["values"])))
    return rows, waiting
