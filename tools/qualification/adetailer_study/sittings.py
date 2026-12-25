"""The phone sittings: classification and verdicts, both through the existing ``answer_file`` adapter.

A sitting carries ids, fixed wording and pictures. Which source, strength, step count or checkpoint an item is stays
in ``sittings/<task_id>.key.json`` in the study folder. Item ids are digests, and items are ordered by them, so the
order says nothing about strength. At most 16 pictures per sitting.
"""

from __future__ import annotations

# Rating-set rules: this builder gives no prompt or on-purpose note; the questions are about faults visible in the picture itself.
# A new set from it adds both (and any input pictures) as tools/review_gateway_rating.py asks.
import shutil
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from src.video.video_eval_rating_task import SCHEMA, register_rating_task
from tools.qualification.adetailer_study.study import (
    MAX_PER_SITTING,
    STUDY_ID,
    Study,
    read_json,
    sha256_text,
)

CLASSIFY = "classify"
VERDICT = "fix"


def _criterion(
    criterion_id: str, label: str, options: Sequence[tuple[str, str]], required: bool = True
) -> dict[str, Any]:
    return {
        "criterion_id": criterion_id,
        "label": label,
        "type": "enum",
        "required": required,
        "options": [{"value": value, "label": text} for value, text in options],
    }


CLASSIFY_CRITERIA = [
    _criterion(
        "face",
        "Face",
        [("fine", "Fine"), ("minor", "Minor"), ("major", "Major"), ("cant_tell", "Can't tell")],
    ),
    _criterion(
        "hands",
        "Hands",
        [("fine", "Fine"), ("minor", "Minor"), ("major", "Major"), ("not_visible", "Not visible")],
    ),
    _criterion(
        "problem",
        "Main problem",
        [
            ("eyes", "Eyes"),
            ("skin_blur", "Skin or blur"),
            ("asymmetry", "Asymmetry"),
            ("malformed_face", "Malformed face"),
            ("finger_count", "Finger count"),
            ("malformed_hand", "Malformed hand"),
            ("other", "Other"),
        ],
        required=False,
    ),
]
VERDICT_CRITERIA = [
    _criterion(
        "fixed",
        "Did it fix the problem?",
        [
            ("fixed", "Fixed"),
            ("partly", "Partly"),
            ("not_fixed", "Not fixed"),
            ("worse", "Made it worse"),
        ],
    ),
    _criterion(
        "same",
        "Same person, pose and picture?",
        [("yes", "Yes"), ("slightly", "Slightly changed"), ("no", "No")],
    ),
]
_CLASSIFY_HELP = "Say what is wrong with the face and the hands in each picture."
_VERDICT_HELP = (
    "Compare each fixed picture with its original (the reference), then answer both questions."
)


def keys(study: Study, kind: str, phase: str = "") -> dict[str, dict[str, Any]]:
    """``{task_id: key}`` of the registered sittings of one kind (and verdict phase)."""

    found = {}
    for path in sorted((study.root / "sittings").glob("*.key.json")):
        key = read_json(path)
        if key["kind"] == kind and (not phase or key.get("phase") == phase):
            found[path.name.removesuffix(".key.json")] = key
    return found


def answers(
    study: Study, kind: str, phase: str = ""
) -> tuple[list[tuple[dict[str, Any], dict[str, str]]], list[str]]:
    """``(item key, answered values)`` of every answered item, and the sittings still without answers."""

    rows: list[tuple[dict[str, Any], dict[str, str]]] = []
    waiting = []
    for task_id, key in keys(study, kind, phase).items():
        path = study.root / "answers" / f"{task_id}.json"
        if not path.is_file():
            waiting.append(task_id)
            continue
        for answer in read_json(path)["answers"]:
            rows.append((key["items"][answer["item_id"]], dict(answer["values"])))
    return rows, waiting


def _register(
    study: Study,
    *,
    kind: str,
    phase: str,
    title: str,
    items: list[tuple[dict[str, Any], dict[str, Any]]],
    rating_folder: Path,
    prepare: Callable[[dict[str, Any], dict[str, Any]], None],
) -> list[str]:
    """Register ``(spec item, key)`` pairs, 16 per sitting, numbered after those already registered."""

    items = sorted(items, key=lambda pair: pair[0]["item_id"])
    chunks = [items[i : i + MAX_PER_SITTING] for i in range(0, len(items), MAX_PER_SITTING)]
    stem = f"{STUDY_ID}-{kind}-{phase}" if phase else f"{STUDY_ID}-{kind}"
    done = len(keys(study, kind, phase))
    registered = []
    for number, chunk in enumerate(chunks, start=done + 1):
        task_id = f"{stem}-{number:02d}"
        for item, key in chunk:
            prepare(item, key)
        (study.root / "answers").mkdir(parents=True, exist_ok=True)
        spec = {
            "schema": SCHEMA,
            "task_id": task_id,
            "title": f"{title}, set {number}",
            "kind": "scores",
            "instructions": _CLASSIFY_HELP if kind == CLASSIFY else _VERDICT_HELP,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "root": str(study.root),
            "criteria": CLASSIFY_CRITERIA if kind == CLASSIFY else VERDICT_CRITERIA,
            "items": [item for item, _key in chunk],
            "result": {"adapter": "answer_file", "path": f"answers/{task_id}.json"},
        }
        register_rating_task(spec, rating_folder)
        atomic_write_json(
            study.root / "sittings" / f"{task_id}.key.json",
            {"kind": kind, "phase": phase, "items": {item["item_id"]: key for item, key in chunk}},
            indent=1,
        )
        registered.append(task_id)
    return registered


def register_classification(study: Study, rating_folder: Path) -> list[str]:
    """A sitting for every source not yet in one."""

    listed = {
        key["source_id"]
        for sitting in keys(study, CLASSIFY).values()
        for key in sitting["items"].values()
    }
    items = []
    for source in study.sources:
        if source["source_id"] in listed:
            continue
        item_id = f"i-{sha256_text(source['source_id'])[:12]}"
        items.append(
            (
                {
                    "item_id": item_id,
                    "clips": [{"clip_id": "A", "label": "Picture", "path": source["file"]}],
                },
                {"source_id": source["source_id"]},
            )
        )
    (study.root / "sittings").mkdir(parents=True, exist_ok=True)
    return _register(
        study,
        kind=CLASSIFY,
        phase="",
        title="Face and hand check",
        items=items,
        rating_folder=rating_folder,
        prepare=lambda item, key: None,
    )


def register_verdicts(
    study: Study, phase: str, outputs: Sequence[Mapping[str, Any]], rating_folder: Path
) -> list[str]:
    """One item per distinct fixed picture: ``outputs`` are ``{source_id, pixel_sha256, path}``.

    Two arms of a source with the same output pixels are one item, and a picture already in any sitting is not
    asked about again.
    """

    sources = {source["source_id"]: source for source in study.sources}
    listed = {
        (key["source_id"], key["pixel_sha256"])
        for sitting in keys(study, VERDICT).values()
        for key in sitting["items"].values()
    }
    paths: dict[str, Path] = {}
    items = []
    for output in outputs:
        identity = (output["source_id"], output["pixel_sha256"])
        if identity in listed:
            continue
        listed.add(identity)
        item_id = f"i-{sha256_text('|'.join(identity))[:12]}"
        paths[item_id] = Path(output["path"])
        items.append(
            (
                {
                    "item_id": item_id,
                    "reference": sources[identity[0]]["file"],
                    "clips": [{"clip_id": "A", "label": "Fixed", "path": f"fixed/{item_id}.png"}],
                },
                {"source_id": identity[0], "pixel_sha256": identity[1]},
            )
        )

    def prepare(item: dict[str, Any], key: dict[str, Any]) -> None:
        target = study.root / item["clips"][0]["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(paths[item["item_id"]], target)

    (study.root / "sittings").mkdir(parents=True, exist_ok=True)
    return _register(
        study,
        kind=VERDICT,
        phase=phase,
        title="Face fixes" if phase == "a" else "Face fixes, second round",
        items=items,
        rating_folder=rating_folder,
        prepare=prepare,
    )
