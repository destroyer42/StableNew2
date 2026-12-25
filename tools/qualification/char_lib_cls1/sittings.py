"""The blind phone sitting of the CL-S1 screen (reads the finished run only; no GPU).

Review-gateway rating format (``src.video.video_eval_rating_task``), in the ``zimage_img2img`` shape: each item shows the
character's reference picture beside one result and asks three enum questions. Item ids are digests and items are ordered by
them, so the order says nothing about the arm; result pictures are re-saved from their pixels, so no embedded generation
metadata (prompt, seed, model) reaches the phone. Which arm and case an item is stays in ``<task>.key.json`` on this PC, outside
the folder the phone is served. The gateway holds at most 60 items per task, so the 60 pictures fit one sitting; ``per_sitting``
splits them if the owner prefers shorter ones.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image

from src.utils.atomic_io import atomic_write_json
from src.video.rating_set_rules import register_checked
from src.video.video_eval_rating_task import SCHEMA, validate_spec
from tools.qualification.char_lib_cls1 import plan as plan_mod
from tools.qualification.char_lib_cls1 import retry as retry_mod

TASK_PREFIX = "cls1-screen"
#: The sitting for pictures that finished after the main sitting was built (a retry); ``-2``, ``-3`` follow if more come.
EXTRA_TASK = f"{TASK_PREFIX}-extra"
SEED = 20261207
YES_PARTLY_NO = (("yes", "Yes"), ("partly", "Partly"), ("no", "No"))
YES_NO = (("yes", "Yes"), ("no", "No"))
#: question id -> (label as the phone shows it, options)
QUESTIONS: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {
    "same_person": ("Same person as the reference", YES_PARTLY_NO),
    "pose_setting": ("Pose and setting as asked", YES_PARTLY_NO),
    "keep": ("Would keep for the library", YES_NO),
}
INSTRUCTIONS = (
    "Each item shows the reference picture and one result. Is it the same person, are the pose and setting right, and "
    "would you keep it for a library of this character? Judge the final picture; do not look for which method made it."
)


def item_text(plan: Mapping[str, Any], case_id: str) -> tuple[str, str]:
    """The phone's ``(title, context)`` for a case: the pose and setting that were asked for, and nothing about how it was made.

    The title is shown above the picture; the context sits under "What was asked". Both come from the plan's case only (its
    pose label and setting sentence), so they cannot name an arm, a method, a seed or a model.
    """

    case = plan_mod.case_of(plan, case_id)
    pose, setting = str(case["pose"]), str(case["setting"])
    title = f"Pose: {pose} · Setting: {setting.split(',')[0].strip()}"
    context = f"Pose asked for: {pose}. Setting asked for: {setting}."
    return title[:120], context


class SittingRefused(Exception):
    """The run does not hold what a sitting needs; nothing was written."""


def item_id(job_id: str, seed: int = SEED) -> str:
    return f"i-{hashlib.sha256(f'{seed}:{job_id}'.encode()).hexdigest()[:12]}"


def _strip(source: Path, target: Path) -> None:
    """Copy the pixels only: no PNG text chunks, EXIF or file name that could say how the picture was made."""

    target.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as image:
        clean = Image.new(image.mode if image.mode in ("RGB", "RGBA", "L") else "RGB", image.size)
        clean.paste(image.convert(clean.mode))
        clean.save(target, format="PNG")


def criteria() -> list[dict[str, Any]]:
    return [
        {
            "criterion_id": question,
            "label": label,
            "type": "enum",
            "required": True,
            "options": [{"value": value, "label": text} for value, text in options],
        }
        for question, (label, options) in QUESTIONS.items()
    ]


def completed_rows(workdir: Path, arms: Sequence[str]) -> list[dict[str, Any]]:
    """Every completed picture of the run, from each arm's results and its retries (``retry.merged_rows``). A missing or
    unfinished arm contributes nothing."""

    rows: list[dict[str, Any]] = []
    for arm in arms:
        for row in retry_mod.merged_rows(workdir, arm):
            if row.get("status") == "completed" and row.get("path") and Path(row["path"]).is_file():
                rows.append(row)
    return rows


def build_sittings(
    plan: Mapping[str, Any],
    workdir: Path,
    out_dir: Path,
    *,
    references: Mapping[str, Path],
    per_sitting: int = 60,
) -> list[dict[str, Any]]:
    """Build the sitting folder(s) under ``out_dir`` and return each one's ``{task_id, spec, items}``.

    Refuses a folder that exists (answers are never rebuilt over) and a run with nothing to rate.
    """

    if not 1 <= per_sitting <= 60:
        raise SittingRefused("a sitting holds 1 to 60 items (the gateway's limit)")
    rows = completed_rows(workdir, plan_mod.arms_of(plan))
    if not rows:
        raise SittingRefused("the run has no completed picture to rate")
    items = sorted(((item_id(row["job_id"]), row) for row in rows), key=lambda pair: pair[0])
    chunks = [items[i : i + per_sitting] for i in range(0, len(items), per_sitting)]
    built = []
    for number, chunk in enumerate(chunks, start=1):
        task_id = TASK_PREFIX if len(chunks) == 1 else f"{TASK_PREFIX}-{number:02d}"
        title = (
            f"Character screen, set {number} of {len(chunks)}"
            if len(chunks) > 1
            else "Character screen"
        )
        built.append(_write_sitting(plan, out_dir, task_id, title, chunk, references))
    return built


def _write_sitting(
    plan: Mapping[str, Any],
    out_dir: Path,
    task_id: str,
    title: str,
    chunk: Sequence[tuple[str, Mapping[str, Any]]],
    references: Mapping[str, Path],
) -> dict[str, Any]:
    """Write one sitting folder and its key beside it (the format shared by the main sitting and the extra one)."""

    root = out_dir / task_id
    if root.exists() or (out_dir / f"{task_id}.key.json").exists():
        raise SittingRefused(f"{root} exists; sittings are never rebuilt over their answers")
    spec_items, key = [], {}
    for ident, row in chunk:
        _strip(references[row["character"]], root / "reference" / f"{ident}.png")
        _strip(Path(row["path"]), root / "results" / f"{ident}.png")
        item_title, context = item_text(plan, row["case"])
        spec_items.append(
            {
                "item_id": ident,
                "title": item_title,
                "context": context,
                "reference": f"reference/{ident}.png",
                "clips": [{"clip_id": "A", "label": "Result", "path": f"results/{ident}.png"}],
            }
        )
        key[ident] = {name: row[name] for name in ("job_id", "arm", "character", "case")}
    spec = {
        "schema": SCHEMA,
        "task_id": task_id,
        "title": title,
        "kind": "scores",
        "instructions": INSTRUCTIONS,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "root": str(root.resolve()),
        "criteria": criteria(),
        "items": spec_items,
        "result": {"adapter": "answer_file", "path": f"answers/{task_id}.json"},
    }
    validate_spec(spec)
    (root / "answers").mkdir(parents=True, exist_ok=True)
    (root / "rating_set.json").write_text(json.dumps(spec, indent=1), encoding="utf-8")
    atomic_write_json(out_dir / f"{task_id}.key.json", {"seed": SEED, "key": key}, indent=1)
    return {"task_id": task_id, "spec": str(root / "rating_set.json"), "items": len(spec_items)}


def _extra_task(number: int) -> str:
    return EXTRA_TASK if number == 1 else f"{EXTRA_TASK}-{number}"


def rated_job_ids(out_dir: Path) -> set[str]:
    """The job ids already in a sitting's key (the main sitting, a split one or an extra one)."""

    ids: set[str] = set()
    for key_file in out_dir.glob(f"{TASK_PREFIX}*.key.json"):
        ids |= {
            item["job_id"]
            for item in json.loads(key_file.read_text(encoding="utf-8"))["key"].values()
        }
    return ids


def build_supplement(
    plan: Mapping[str, Any],
    workdir: Path,
    out_dir: Path,
    *,
    references: Mapping[str, Path],
) -> list[dict[str, Any]]:
    """Build the extra sitting: the completed pictures that are in no existing sitting's key (those a retry finished).

    The existing sitting, its key and its answers are not read for anything but the key's job ids, and are never rewritten. The
    extra sitting has the same item format, questions and blinding, and its key sits beside the main key. Refuses when no main
    sitting exists yet, when nothing is new, or when more than 60 pictures are new.
    """

    if not any(out_dir.glob(f"{TASK_PREFIX}*.key.json")):
        raise SittingRefused(
            f"no sitting is built in {out_dir} yet; build it without --supplement first"
        )
    known = rated_job_ids(out_dir)
    rows = [
        row for row in completed_rows(workdir, plan_mod.arms_of(plan)) if row["job_id"] not in known
    ]
    if not rows:
        raise SittingRefused("every completed picture is already in a sitting; nothing new to rate")
    if len(rows) > 60:
        raise SittingRefused(f"{len(rows)} pictures are new; an extra sitting holds at most 60")
    items = sorted(((item_id(row["job_id"]), row) for row in rows), key=lambda pair: pair[0])
    number = 1
    while _extra_task(number) in {
        path.name.removesuffix(".key.json") for path in out_dir.glob("*.key.json")
    }:
        number += 1
    task_id = _extra_task(number)
    title = (
        "Character screen, extra pictures"
        if number == 1
        else f"Character screen, extra pictures {number}"
    )
    return [_write_sitting(plan, out_dir, task_id, title, items, references)]


def relabel(plan: Mapping[str, Any], spec_path: Path, key_path: Path) -> int:
    """Add the asked-for pose and setting to a built, still unanswered sitting; item ids and pictures are not touched.

    Returns the number of items changed. Refuses a sitting that has answers.
    """

    if any((spec_path.parent / "answers").glob("*.json")):
        raise SittingRefused("the sitting already has answers; it is not relabelled")
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    key = json.loads(key_path.read_text(encoding="utf-8"))["key"]
    changed = 0
    for item in spec["items"]:
        title, context = item_text(plan, key[item["item_id"]]["case"])
        if (item.get("title"), item.get("context")) != (title, context):
            item["title"], item["context"] = title, context
            changed += 1
    validate_spec(spec)
    spec_path.write_text(json.dumps(spec, indent=1), encoding="utf-8")
    return changed


def register(spec_path: Path, rating_folder: Path) -> Path:
    """Register a built sitting for the phone's "To rate" tab (a file in the rating folder; the app syncs it)."""

    return register_checked(
        json.loads(spec_path.read_text(encoding="utf-8")),
        rating_folder,
        on_purpose="none",
    )


def answered(out_dir: Path) -> tuple[list[tuple[dict[str, Any], dict[str, str]]], list[str]]:
    """``(item key, values)`` of every answered item, and the sittings still without an answer file.

    Every sitting key of the screen counts: the main one (or its split parts) and any extra one, so a verdict reads them together.
    """

    rows: list[tuple[dict[str, Any], dict[str, str]]] = []
    waiting: list[str] = []
    for key_file in sorted(out_dir.glob(f"{TASK_PREFIX}*.key.json")):
        task_id = key_file.name.removesuffix(".key.json")
        key = json.loads(key_file.read_text(encoding="utf-8"))["key"]
        answers = out_dir / task_id / "answers" / f"{task_id}.json"
        if not answers.is_file():
            waiting.append(task_id)
            continue
        for answer in json.loads(answers.read_text(encoding="utf-8")).get("answers", []):
            rows.append((key[answer["item_id"]], dict(answer["values"])))
    return rows, waiting
