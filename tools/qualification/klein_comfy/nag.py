"""KLEIN-COMFY-2: does a negative prompt through NAG work on Klein? Eight people-free pairs, off against on, blind.

Every job runs the Comfy profile's version 2, named by an explicit profile reference (a model selection still freezes
version 1). "off" sends no negative text, so its graph is exactly version 1's; "on" adds the negative text. Both arms are
one GPU phase: a warm-up picture that is thrown away, then the pairs in ABBA order (off on, on off, ...), same seed within
a pair. The prompts never name the unwanted thing, but each scene usually shows it.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.image_backends.comfy_klein_profile import KLEIN_COMFY_PROFILE_V2 as PROFILE
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.utils.atomic_io import atomic_write_json
from src.video.rating_set_rules import register_checked
from src.video.video_eval_rating_task import SCHEMA
from tools.qualification.klein_comfy.collect import sha256_file
from tools.qualification.klein_comfy.study import COMFY as COMFY_ARM
from tools.qualification.klein_comfy.study import (
    Entry,
    arm_config,
    compile_record,
    phase_dir,
    plan_digest,
    read_json,
    sha256_text,
)

STUDY_ID = "klein-comfy-nag"
PHASE = "nag"
OFF, ON = "off", "on"
#: The parity run took about 36 s a picture (the runtime starts for each job); NAG runs two halves a step.
ESTIMATED_MINUTES = 13
#: "Clearly less often": the unwanted thing shows in at least this many fewer of the eight pictures with NAG.
FEWER_AT = 3
#: And the NAG picture is better or the same in at least this many pairs.
NOT_WORSE_AT = 6
#: Mean pixel difference (0-255) of a pair below which NAG did nothing (ComfyUI ran the two halves apart).
NO_EFFECT_BELOW = 0.5

TASK_ID = f"{STUDY_ID}-01"
INSTRUCTIONS = (
    "Two pictures were made from the same prompt. Each pair names one thing that should not be in the picture. "
    "Say where you see it, then pick the picture you think is better."
)
CRITERIA = [
    {
        "criterion_id": "unwanted",
        "label": "Where do you see the unwanted thing?",
        "type": "enum",
        "required": True,
        "options": [
            {"value": "A", "label": "Only in A"},
            {"value": "B", "label": "Only in B"},
            {"value": "both", "label": "In both"},
            {"value": "neither", "label": "In neither"},
        ],
    },
    {
        "criterion_id": "better",
        "label": "Which picture is better?",
        "type": "enum",
        "required": True,
        "options": [
            {"value": "A", "label": "A"},
            {"value": "B", "label": "B"},
            {"value": "same", "label": "Same"},
        ],
    },
]


@dataclass(frozen=True)
class NagEntry:
    entry: Entry
    negative: str
    #: What the sitting calls the unwanted thing.
    unwanted: str


def _entry(
    name: str, prompt: str, seed: int, size: tuple[int, int], negative: str, unwanted: str
) -> NagEntry:
    return NagEntry(Entry(name, prompt, seed, *size), negative, unwanted)


_SQUARE, _TALL = (1024, 1024), (768, 1024)
ENTRIES: tuple[NagEntry, ...] = (
    _entry(
        "cake",
        "a festive birthday cake on a glass stand, colorful frosting, party table, photograph",
        2101,
        _SQUARE,
        "candles, lit candles",
        "candles",
    ),
    _entry(
        "beach",
        "a tropical beach with turquoise water and white sand, sunny day, travel photograph",
        2102,
        _SQUARE,
        "palm trees, palm leaves",
        "palm trees or palm leaves",
    ),
    _entry(
        "street",
        "a busy downtown avenue at night with neon signs and wet asphalt, cinematic photograph",
        2103,
        _TALL,
        "cars, vehicles, traffic",
        "cars or other vehicles",
    ),
    _entry(
        "fruit",
        "a wooden bowl full of mixed fruit on a kitchen table, morning light",
        2104,
        _SQUARE,
        "bananas",
        "bananas",
    ),
    _entry(
        "sports_car",
        "a classic Italian sports car parked on a coastal road, golden hour, detailed photograph",
        2105,
        _SQUARE,
        "red car, red paint",
        "a red car",
    ),
    _entry(
        "desk",
        "a tidy modern home office desk by a window, a chair and a lamp, interior photograph",
        2106,
        _SQUARE,
        "computer, monitor, laptop, screen",
        "a computer, laptop or screen",
    ),
    _entry(
        "living_room",
        "a bright scandinavian living room with a grey sofa and a rug, interior photograph",
        2107,
        _TALL,
        "plants, potted plants, leaves",
        "plants",
    ),
    _entry(
        "sky",
        "a green meadow under a wide blue summer sky, landscape photograph",
        2108,
        _SQUARE,
        "clouds",
        "clouds",
    ),
)
#: Thrown away: it pays the first, slower load of the model files. It has a negative text so NAG runs in it too.
WARM_UP = _entry(
    "warm_up", "a glass marble on a wooden table", 2100, _SQUARE, "blue marble", "a blue marble"
)


def job_order() -> list[tuple[str, NagEntry]]:
    """The measured jobs in ABBA order: off on, on off, off on, ..."""

    order: list[tuple[str, NagEntry]] = []
    for number, item in enumerate(ENTRIES):
        arms = (OFF, ON) if number % 2 == 0 else (ON, OFF)
        order += [(arm, item) for arm in arms]
    return order


def job_config(arm: str, item: NagEntry) -> dict[str, Any]:
    """The parity study's Comfy config with version 2 named; the arms differ only in the negative text."""

    if arm not in (OFF, ON):
        raise ValueError(f"unknown arm {arm!r}")
    config = arm_config(COMFY_ARM, item.entry)
    config["backend_options"]["image"]["model_profile"] = PROFILE.reference()
    if arm == ON:
        config["txt2img"]["negative_prompt"] = item.negative
    return config


def build_jobs(root: Path) -> tuple[list[NormalizedJobRecord], list[dict[str, Any]]]:
    """Every record of the one phase and its description, in run order (the warm-up first)."""

    output_dir = phase_dir(root, PHASE) / "output"
    records, rows = [], []
    for number, (arm, item) in enumerate([(ON, WARM_UP), *job_order()]):
        entry = item.entry
        record = compile_record(
            entry,
            job_config(arm, item),
            f"{STUDY_ID}-{number:02d}-{entry.entry_id}-{arm}",
            output_dir,
        )
        records.append(record)
        rows.append(
            {
                "job_id": record.job_id,
                "arm": arm,
                "entry_id": entry.entry_id,
                "seed": entry.seed,
                "warm_up": item is WARM_UP,
            }
        )
    return records, rows


def plan(root: Path) -> dict[str, Any]:
    records, rows = build_jobs(root)
    return {
        "study": STUDY_ID,
        "root": str(root),
        "jobs": len(records),
        "order": [f"{row['entry_id']}:{row['arm']}" for row in rows],
        "nag": PROFILE.nag.to_dict() if PROFILE.nag else None,
        "plan_sha256": plan_digest(records),
        "estimated_gpu_minutes": ESTIMATED_MINUTES,
    }


# -- collect ---------------------------------------------------------------------------------------------------------


def mean_difference(first: Path, second: Path) -> float:
    """Mean absolute pixel difference of two pictures of one size (0 to 255)."""

    from PIL import Image, ImageChops, ImageStat

    with Image.open(first) as a, Image.open(second) as b:
        stat = ImageStat.Stat(ImageChops.difference(a.convert("RGB"), b.convert("RGB")))
    return round(sum(stat.mean) / len(stat.mean), 3)


def collect(root: Path) -> dict[str, Any]:
    """Copy the measured pictures and write ``nag_collected.json`` with seconds, VRAM peak and each pair's difference."""

    results = phase_dir(root, PHASE) / "results.json"
    if not results.is_file():
        raise FileNotFoundError("the NAG phase has not run")
    arms: dict[str, dict[str, Any]] = {OFF: {}, ON: {}}
    missing = []
    for job in read_json(results)["jobs"]:
        if job.get("warm_up"):
            continue
        arm, entry_id = job["arm"], job["entry_id"]
        source = Path(job.get("path") or "")
        if job["status"] != "completed" or not source.is_file():
            missing.append(
                {"arm": arm, "entry_id": entry_id, "reason": job.get("error") or job["status"]}
            )
            continue
        target = root / "pictures" / f"nag-{arm}" / f"{entry_id}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        arms[arm][entry_id] = {
            "file": target.relative_to(root).as_posix(),
            "sha256": sha256_file(target),
            "seed": job["seed"],
            "wall_seconds": job.get("wall_seconds"),
            "vram_peak_mib": job.get("vram_peak_mib"),
        }
    difference = {
        entry_id: mean_difference(root / arms[OFF][entry_id]["file"], root / row["file"])
        for entry_id, row in arms[ON].items()
        if entry_id in arms[OFF]
    }
    document = {
        "study": STUDY_ID,
        "arms": arms,
        "missing": missing,
        "mean_difference": difference,
        "no_effect": [name for name, value in difference.items() if value < NO_EFFECT_BELOW],
    }
    atomic_write_json(root / "nag_collected.json", document, indent=1)
    return document


def summary(document: dict[str, Any]) -> dict[str, Any]:
    """What ``nag-collect`` prints: counts and per-arm averages, no per-picture detail."""

    def average(arm: str, name: str) -> float | None:
        values = [row[name] for row in document["arms"][arm].values() if row[name] is not None]
        return round(sum(values) / len(values), 1) if values else None

    return {
        "pictures": {arm: len(rows) for arm, rows in document["arms"].items()},
        "missing": document["missing"],
        "no_effect": document["no_effect"],
        "mean_wall_seconds": {arm: average(arm, "wall_seconds") for arm in (OFF, ON)},
        "mean_vram_peak_mib": {arm: average(arm, "vram_peak_mib") for arm in (OFF, ON)},
    }


# -- the sitting -----------------------------------------------------------------------------------------------------


def item_id(entry_id: str) -> str:
    return f"i-{sha256_text(f'{STUDY_ID}|{entry_id}')[:12]}"


def off_is_a() -> dict[str, bool]:
    """Which entries show "off" as A: a fixed shuffle with four of each, so neither side carries an arm."""

    ranked = sorted(
        (item.entry.entry_id for item in ENTRIES),
        key=lambda e: sha256_text(f"{STUDY_ID}|order|{e}"),
    )
    return {entry_id: place < len(ranked) // 2 for place, entry_id in enumerate(ranked)}


def _key_path(root: Path) -> Path:
    return root / "sittings" / f"{TASK_ID}.key.json"


def build_sitting(root: Path, rating_folder: Path | None, *, register: bool) -> dict[str, Any]:
    """Describe the sitting; with ``register`` copy the pictures, write the blind key and register it."""

    document = read_json(root / "nag_collected.json")
    arms = document["arms"]
    if any(len(arms[arm]) != len(ENTRIES) for arm in (OFF, ON)):
        raise ValueError(f"the sitting needs all {len(ENTRIES)} pairs; run and collect first")
    if document["no_effect"]:
        raise ValueError(
            "NAG changed nothing in: "
            + ", ".join(document["no_effect"])
            + "; a sitting would compare equal pictures"
        )
    facts: dict[str, Any] = {"task_id": TASK_ID, "pairs": len(ENTRIES), "registered": False}
    if not register:
        return facts
    if rating_folder is None:
        raise ValueError("a rating folder is needed to register")
    if _key_path(root).exists():
        raise FileExistsError(f"{TASK_ID} is already registered")
    items, key = [], {}
    sides = off_is_a()
    for item in ENTRIES:
        entry_id = item.entry.entry_id
        ident = item_id(entry_id)
        order = (OFF, ON) if sides[entry_id] else (ON, OFF)
        clips = []
        for clip_id, arm in zip(("A", "B"), order, strict=True):
            relative = f"sitting/{ident}-{clip_id}.png"
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / arms[arm][entry_id]["file"], target)
            clips.append({"clip_id": clip_id, "label": clip_id, "path": relative})
        items.append(
            {
                "item_id": ident,
                "title": f"Unwanted: {item.unwanted}",
                "context": f"Unwanted in this picture: {item.unwanted}.",
                "clips": clips,
            }
        )
        key[ident] = {"entry_id": entry_id, "A": order[0], "B": order[1]}
    items.sort(key=lambda row: row["item_id"])
    (root / "answers").mkdir(parents=True, exist_ok=True)
    register_checked(
        {
            "schema": SCHEMA,
            "task_id": TASK_ID,
            "title": "Klein: unwanted things",
            "kind": "choice",
            "instructions": INSTRUCTIONS,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "root": str(root),
            "criteria": CRITERIA,
            "items": items,
            "result": {"adapter": "answer_file", "path": f"answers/{TASK_ID}.json"},
        },
        rating_folder,
        on_purpose="none",
    )
    atomic_write_json(_key_path(root), {"items": key}, indent=1)
    facts["registered"] = True
    return facts


def verdict(root: Path) -> dict[str, Any]:
    """Score the answered sitting through its key. Passed needs every pair answered and both rules met."""

    key = read_json(_key_path(root))["items"]
    answers_path = root / "answers" / f"{TASK_ID}.json"
    answers = read_json(answers_path)["answers"] if answers_path.is_file() else []
    seen = {OFF: 0, ON: 0}
    better = {OFF: 0, ON: 0, "same": 0}
    answered = set()
    for answer in answers:
        values, sides = answer["values"], key[answer["item_id"]]
        where, best = values.get("unwanted"), values.get("better")
        if not where or not best:
            continue
        answered.add(answer["item_id"])
        for side in ("A", "B"):
            if where in (side, "both"):
                seen[sides[side]] += 1
        better["same" if best == "same" else sides[best]] += 1
    complete = len(answered) == len(ENTRIES)
    not_worse = better[ON] + better["same"]
    return {
        "answered": len(answered),
        "pairs": len(ENTRIES),
        "unwanted_seen": seen,
        "better": better,
        "nag_not_worse": not_worse,
        "rules": {"fewer_at": FEWER_AT, "not_worse_at": NOT_WORSE_AT},
        # The unwanted thing was too rare without NAG for the rule to be reachable: the prompts, not NAG, failed.
        "too_few_without_nag": complete and seen[OFF] < FEWER_AT,
        "passed": complete and seen[OFF] - seen[ON] >= FEWER_AT and not_worse >= NOT_WORSE_AT,
    }
