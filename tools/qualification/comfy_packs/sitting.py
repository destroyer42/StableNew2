"""Blind sets of at most 12 pairs, in the form of the face pass sitting. Which engine made a side is only in the key."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from PIL import Image

from src.utils.atomic_io import atomic_write_json
from src.video.video_eval_rating_task import SCHEMA, validate_spec
from tools.qualification.bernini_trial.sittings import SittingRefused, _neutral
from tools.qualification.comfy_packs import plan as plan_mod
from tools.qualification.comfy_packs.checks import rows_by_pair
from tools.qualification.comfy_packs.plan import ENGINES, FORGE
from tools.review_gateway_rating import _now

PAIRS_PER_SET = 12
CRITERIA = (
    ("better", "Which picture is better?", (("A", "A"), ("B", "B"), ("same", "Same"))),
    (
        "broken",
        "Is one broken (body, face, hands, noise, seam)?",
        (("none", "No"), ("A", "A"), ("B", "B"), ("both", "Both")),
    ),
)


def set_sizes(pairs: int) -> list[int]:
    """As few sets as 12 pairs each allow, of nearly the same size (27 -> 9, 9, 9)."""

    count = -(-pairs // PAIRS_PER_SET)
    return [pairs // count + (number < pairs % count) for number in range(count)] if count else []


def _words_of(entry: Mapping[str, Any]) -> str:
    """The prompt shown with a pair: its words without the LoRA tags."""

    workload = entry["records"][FORGE].get("workload") or {}
    words = str(entry.get("prompt") or workload.get("positive_prompt") or "")
    return re.sub(r"<[^>]*>", "", words).strip(" ,")[:2000]


def choose(entries: Sequence[Mapping[str, Any]], count: int) -> list[str]:
    """``count`` of the pairs, fixed by hash: every face pass pair first, then the checkpoints in turn."""

    ordered = sorted(entries, key=lambda e: _neutral(0, "comfy-packs-choice", e["id"]))
    chosen = [e["id"] for e in ordered if ["adetailer", "base"] in e["features"]][:count]
    groups: dict[str, list[str]] = {}
    for entry in ordered:
        if entry["id"] not in chosen:
            groups.setdefault(entry["models"][FORGE], []).append(entry["id"])
    while len(chosen) < count and any(groups.values()):
        for name in sorted(groups):
            if groups[name] and len(chosen) < count:
                chosen.append(groups[name].pop(0))
    return chosen


def _spec(task_id: str, folder: Path, items: list[dict[str, Any]]) -> dict[str, Any]:
    spec = {
        "schema": SCHEMA,
        "task_id": task_id,
        "title": "Two pictures from the same words",
        "kind": "choice",
        "instructions": "Each pair was made twice from the same words and settings. Look at the whole picture.",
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
            for ident, label, options in CRITERIA
        ],
        "items": items,
        "result": {"adapter": "answer_file", "path": f"answers/{task_id}.json"},
    }
    validate_spec(spec)
    return spec


def build_sets(
    plan: Mapping[str, Any],
    results: Mapping[str, Any],
    checked: Mapping[str, Any],
    part: int,
    folder: Path,
    key_file: Path,
    pairs: int | None = None,
) -> dict[str, Any]:
    """One folder per set under ``folder``; pairs with a machine problem stay out. ``pairs``: build from only so many."""

    if not checked["parts_finished"][str(part)]:
        raise SittingRefused(f"part {part} has not finished")
    if folder.exists() or key_file.exists():
        raise SittingRefused("a set is never rebuilt over its answers or its key")
    if key_file.resolve().is_relative_to(folder.resolve()):
        raise SittingRefused("the key has to be kept apart from the pictures")
    digest = plan_mod.plan_digest(plan)
    good = {
        pair["pair"] for pair in checked["pairs"] if pair["ok"] and not pair.get("no_embedding")
    }
    units = sorted(
        (ident for ident in plan_mod.part_of(plan, part)["pairs"] if ident in good),
        key=lambda ident: _neutral(0, "comfy-packs", f"{digest}-{ident}"),
    )
    if not units:
        raise SittingRefused(f"part {part} has no pair that passed the machine checks")
    entries = {entry["id"]: entry for entry in plan["pairs"]}
    not_chosen: list[str] = []
    if pairs is not None:
        if pairs < 1:
            raise SittingRefused("a set holds at least one pair")
        chosen = set(choose([entries[ident] for ident in units], pairs))
        not_chosen = sorted(set(units) - chosen)
        units = [ident for ident in units if ident in chosen]
    rows = rows_by_pair(results)
    key: dict[str, Any] = {}
    specs = []
    for number, size in enumerate(set_sizes(len(units)), start=1):
        members, units = units[:size], units[size:]
        task_id = f"comfy-packs-{digest[:6]}-part{part}-set{number}"
        target = folder / f"set{number}"
        (target / "clips").mkdir(parents=True)
        items, key[task_id] = [], {}
        for place, ident in enumerate(members, start=1):
            item_id = f"s{place:02d}"
            engines = ENGINES[::-1] if (place + number) % 2 else ENGINES
            clips = []
            for label, engine in zip("AB", engines, strict=True):
                name = f"clips/{item_id}{label}.png"
                # Re-saved from pixels, so no metadata names the engine.
                with Image.open(rows[ident][engine]["output"]) as image:
                    clean = Image.new("RGB", image.size)
                    clean.paste(image.convert("RGB"))
                clean.save(target / name)
                clips.append({"clip_id": label, "label": label, "path": name})
            items.append({"item_id": item_id, "context": _words_of(entries[ident]), "clips": clips})
            key[task_id][item_id] = {
                "pair": ident,
                "engines": dict(zip("AB", engines, strict=True)),
            }
        atomic_write_json(target / "rating_set.json", _spec(task_id, target, items), indent=1)
        specs.append(str(target / "rating_set.json"))
    key_file.parent.mkdir(parents=True, exist_ok=True)
    saved = {"plan_digest": digest, "part": part, "key": key, "not_chosen": not_chosen}
    atomic_write_json(key_file, saved, indent=1)
    return {"part": part, "sets": specs, "pairs": sum(len(items) for items in key.values())}


def read_answers(plan: Mapping[str, Any], folder: Path, key_file: Path) -> list[dict[str, Any]]:
    """``[{"pair", "engines", "better", "broken"}]`` of the complete answers of one part."""

    saved = json.loads(key_file.read_text(encoding="utf-8"))
    if saved["plan_digest"] != plan_mod.plan_digest(plan):
        raise SittingRefused(f"{key_file} belongs to another plan")
    found = []
    for number, (task_id, key) in enumerate(saved["key"].items(), start=1):
        path = folder / f"set{number}" / "answers" / f"{task_id}.json"
        if not path.is_file():
            continue
        for answer in json.loads(path.read_text(encoding="utf-8")).get("answers", []):
            values = answer.get("values") or {}
            if all(values.get(ident) for ident, _label, _options in CRITERIA):
                picked = {ident: values[ident] for ident, _label, _options in CRITERIA}
                found.append({**key[answer["item_id"]], **picked})
    return found


def not_chosen(key_file: Path) -> set[str]:
    """The good pairs of a part that its sets left out on purpose."""

    return set(json.loads(key_file.read_text(encoding="utf-8")).get("not_chosen", ()))


__all__ = [
    "CRITERIA",
    "PAIRS_PER_SET",
    "build_sets",
    "choose",
    "not_chosen",
    "read_answers",
    "set_sizes",
]
