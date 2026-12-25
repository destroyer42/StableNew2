"""Collect a finished run, build its blind sitting and score the answers."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from src.video.rating_set_rules import register_checked
from src.video.video_eval_rating_task import SCHEMA
from tools.qualification.klein_comfy.nag import NO_EFFECT_BELOW, mean_difference
from tools.qualification.turbo_negative.study import (
    ARMS,
    CFG,
    ENTRIES,
    FEWER_AT,
    GUIDED,
    MAX_ADDED_SECONDS,
    NOT_WORSE_AT,
    STUDY_ID,
    STUDY_MODELS,
    TODAY,
    model_dir,
    read_json,
    sha256_text,
)

SIDES = ("A", "B", "C")
_TITLES = {"qwen-turbo": "Qwen Turbo: bodies", "zimage-turbo": "Z-Image Turbo: bodies"}
INSTRUCTIONS = (
    "Three pictures of one prompt. For each, say whether something is wrong with a body or a hand (a limb or finger too "
    "many or missing, joined or bent the wrong way), then how good the whole picture is."
)
BODY = [
    {"value": "fine", "label": "Body fine"},
    {"value": "small", "label": "Small fault"},
    {"value": "clear", "label": "Clear fault"},
]
PICTURE = [
    {"value": "1", "label": "1 (poor)"},
    *({"value": str(n), "label": str(n)} for n in (2, 3, 4)),
    {"value": "5", "label": "5 (very good)"},
]
CRITERIA = [
    {
        "criterion_id": f"{name}_{side}",
        "label": f"{label} {side}",
        "type": "enum",
        "required": True,
        "options": options,
    }
    for side in SIDES
    for name, label, options in (("body", "Bodies in", BODY), ("picture", "Picture", PICTURE))
]


def _mean(rows: Any, name: str) -> float | None:
    values = [row[name] for row in rows if row.get(name) is not None]
    return round(sum(values) / len(values), 1) if values else None


def collect(root: Path, model: str) -> dict[str, Any]:
    """Write ``collected.json``: the measured pictures, their times, and every pair a method did not change."""

    folder = model_dir(root, model)
    if not (folder / "results.json").is_file():
        raise FileNotFoundError(f"{model} has not run")
    arms: dict[str, dict[str, Any]] = {}
    missing = []
    for row in read_json(folder / "results.json")["jobs"]:
        if row["warm_up"]:
            continue
        if row["status"] == "completed" and Path(row["path"]).is_file():
            arms.setdefault(row["arm"], {})[row["entry_id"]] = row
        else:
            missing.append({k: row[k] for k in ("arm", "entry_id", "error")})
    today = arms.get(TODAY, {})
    difference = {
        f"{entry_id}:{arm}": mean_difference(Path(today[entry_id]["path"]), Path(row["path"]))
        for arm in (GUIDED, CFG)
        for entry_id, row in arms.get(arm, {}).items()
        if entry_id in today
    }
    seconds = {
        arm: {name: _mean(rows.values(), name) for name in ("total_seconds", "sampling_seconds")}
        for arm, rows in arms.items()
    }
    added = {
        arm: {
            name: round(value - seconds[TODAY][name], 1)
            for name, value in seconds[arm].items()
            if value is not None and seconds[TODAY][name] is not None
        }
        for arm in (GUIDED, CFG)
        if arm in seconds and TODAY in seconds
    }
    document = {
        "study": STUDY_ID,
        "model": model,
        "arms": arms,
        "missing": missing,
        "mean_difference": difference,
        "no_effect": sorted(k for k, value in difference.items() if value < NO_EFFECT_BELOW),
        "positive_padded": sorted(
            entry_id
            for entry_id, row in arms.get(GUIDED, {}).items()
            if (row.get("guidance") or {}).get("positive_padded")
        ),
        "mean_seconds": seconds,
        "added_seconds": added,
        "vram_peak_mib": {
            arm: max((r["vram_peak_mib"] or 0 for r in rows.values()), default=0)
            for arm, rows in arms.items()
        },
    }
    atomic_write_json(folder / "collected.json", document, indent=1)
    return document


def summary(document: dict[str, Any]) -> dict[str, Any]:
    """What ``collect`` prints: no per-picture detail."""

    return {
        "pictures": {arm: len(rows) for arm, rows in document["arms"].items()},
        **{k: v for k, v in document.items() if k not in ("arms", "mean_difference", "study")},
    }


def task_id(model: str) -> str:
    return f"{STUDY_ID}-{model}"


def sides_of(model: str) -> dict[str, tuple[str, ...]]:
    """The arm behind A, B and C of each set: a fixed shuffle in which each arm takes each letter two or three times."""

    ranked = sorted(
        (e.entry_id for e in ENTRIES), key=lambda e: sha256_text(f"{STUDY_ID}|{model}|{e}")
    )
    turned = [ARMS[n:] + ARMS[:n] for n in range(3)]
    mirrored = [tuple(reversed(order)) for order in turned]
    orders = [*turned, *mirrored]
    return {entry_id: orders[place % 6] for place, entry_id in enumerate(ranked)}


def _key_path(folder: Path, model: str) -> Path:
    return folder / "sittings" / f"{task_id(model)}.key.json"


def build_sitting(
    root: Path, model: str, rating_folder: Path | None, *, register: bool, prepared: bool
) -> dict[str, Any]:
    """Describe the sitting; with ``register`` copy the pictures, write the blind key and register it as prepared."""

    if model not in STUDY_MODELS:
        raise ValueError(f"{model} is a reference and has no sitting")
    folder = model_dir(root, model)
    document = read_json(folder / "collected.json")
    arms = document["arms"]
    if any(len(arms.get(arm, {})) != len(ENTRIES) for arm in ARMS):
        raise ValueError(f"the sitting needs all {len(ENTRIES)} sets; run and collect first")
    if document["no_effect"]:
        raise ValueError(
            "the method changed nothing in: "
            + ", ".join(document["no_effect"])
            + "; a sitting would compare equal pictures"
        )
    facts: dict[str, Any] = {"task_id": task_id(model), "sets": len(ENTRIES), "registered": False}
    if not register:
        return facts
    if not prepared:
        raise ValueError("register only with --prepared")
    if rating_folder is None:
        raise ValueError("a rating folder is needed to register")
    if _key_path(folder, model).exists():
        raise FileExistsError(f"{task_id(model)} is already registered")
    items, key = [], {}
    sides = sides_of(model)
    for entry in ENTRIES:
        ident = f"i-{sha256_text(f'{STUDY_ID}|{model}|item|{entry.entry_id}')[:12]}"
        clips = []
        for side, arm in zip(SIDES, sides[entry.entry_id], strict=True):
            relative = f"sitting/{ident}-{side}.png"
            (folder / "sitting").mkdir(parents=True, exist_ok=True)
            shutil.copyfile(arms[arm][entry.entry_id]["path"], folder / relative)
            clips.append({"clip_id": side, "label": side, "path": relative})
        items.append({"item_id": ident, "title": "Bodies", "context": entry.prompt, "clips": clips})
        key[ident] = {
            "entry_id": entry.entry_id,
            **dict(zip(SIDES, sides[entry.entry_id], strict=True)),
        }
    items.sort(key=lambda row: str(row["item_id"]))
    (folder / "answers").mkdir(parents=True, exist_ok=True)
    register_checked(
        {
            "schema": SCHEMA,
            "task_id": task_id(model),
            "title": _TITLES[model],
            "kind": "choice",
            "instructions": INSTRUCTIONS,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "root": str(folder),
            "criteria": CRITERIA,
            "items": items,
            "result": {"adapter": "answer_file", "path": f"answers/{task_id(model)}.json"},
        },
        rating_folder,
        on_purpose="none",
        prepared=True,
    )
    atomic_write_json(_key_path(folder, model), {"items": key}, indent=1)
    facts["registered"] = True
    return facts


def verdict(root: Path, model: str) -> dict[str, Any]:
    """Score the answered sitting through its key against the rule fixed in ``study.py``."""

    folder = model_dir(root, model)
    key = read_json(_key_path(folder, model))["items"]
    added = read_json(folder / "collected.json")["added_seconds"]
    path = folder / "answers" / f"{task_id(model)}.json"
    answers = read_json(path)["answers"] if path.is_file() else []
    faults = {arm: {"small": 0, "clear": 0} for arm in ARMS}
    not_worse = {GUIDED: 0, CFG: 0}
    answered = set()
    for answer in answers:
        values, sides = answer["values"], key[answer["item_id"]]
        if any(not values.get(c["criterion_id"]) for c in CRITERIA):
            continue
        answered.add(answer["item_id"])
        marks = {}
        for side in SIDES:
            body = values[f"body_{side}"]
            if body != "fine":
                faults[sides[side]][body] += 1
            marks[sides[side]] = int(values[f"picture_{side}"])
        for arm in not_worse:
            not_worse[arm] += marks[arm] >= marks[TODAY]
    complete = len(answered) == len(ENTRIES)
    wrong = {arm: sum(count.values()) for arm, count in faults.items()}
    passed = {
        arm: complete
        and wrong[TODAY] - wrong[arm] >= FEWER_AT
        and not_worse[arm] >= NOT_WORSE_AT
        and added[arm].get("total_seconds", float("inf")) <= MAX_ADDED_SECONDS
        for arm in not_worse
    }
    return {
        "answered": len(answered),
        "sets": len(ENTRIES),
        "faults": faults,
        "not_worse": not_worse,
        "added_seconds": added,
        "rule": {
            "fewer_at": FEWER_AT,
            "not_worse_at": NOT_WORSE_AT,
            "max_added_seconds": MAX_ADDED_SECONDS,
        },
        # Too few faults without a negative: the prompts, not the methods, failed. "Not shown", never "no gain".
        "too_few_faults_today": complete and wrong[TODAY] < FEWER_AT,
        "passed": passed,
        # Of two that pass: fewer faults, then fewer added seconds.
        "best": min(
            (arm for arm, ok in passed.items() if ok),
            key=lambda arm: (wrong[arm], added[arm]["total_seconds"]),
            default=None,
        ),
    }
