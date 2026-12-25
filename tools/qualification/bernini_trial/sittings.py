"""Post-run: the blind phone sitting of the Bernini trial and the frozen reading rule (no GPU, no ComfyUI).

Four pairs (the drifted clip against its repair, sides shuffled from the plan's seed, the case picture shown) and up to eight
single clips (repairs and new clips mixed and shuffled, the picture shown). Every clip on the phone is re-encoded the same way
with its metadata removed, gets a neutral name, and nothing the phone shows says which clip is which. The pairs key has to sit
in the pairs folder (the product's pairwise adapter reads it there); the singles key is kept outside the sitting folder. Neither
is opened until every answer is in. Registration uses ``default_rating_folder()``, the folder the phone really reads.
"""

from __future__ import annotations

# Rating-set rules: this builder gives no prompt or on-purpose note; its instructions say what each clip was asked to do.
# A new set from it adds both (and any input pictures) as tools/review_gateway_rating.py asks.
import csv
import hashlib
import json
import re
import shutil
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from src.video.video_eval_rating_task import SCHEMA, register_rating_task, validate_spec
from tools.qualification.bernini_trial import plan as plan_mod
from tools.qualification.bernini_trial import run as run_mod
from tools.qualification.vid_cand382.pairwise import arm_order_is_swapped, build_pairing
from tools.review_gateway_rating import _now, pairs_set

__all__ = [
    "BASELINE_ARM",
    "CANDIDATE_ARM",
    "SittingRefused",
    "arm_order_is_swapped",
    "build_pairs",
    "build_singles",
    "leak_problems",
    "neutral_encode",
    "read_answers",
    "repeat_tallies",
    "register",
    "reading_verdict",
]

BASELINE_ARM = "original"
CANDIDATE_ARM = "repair"
NEW_ARM = "new"
REPEAT = "-round-2"  # added to both task ids when the repairs are rated again
YES_PARTLY_NO = (("yes", "Yes"), ("partly", "Partly"), ("no", "No"))
FORBIDDEN = re.compile(
    r"repair|original|rv2v|r2v|drift|cont3|\barm\b|baseline|candidate", re.IGNORECASE
)

Encoder = Callable[[Path, Path], None]


class SittingRefused(Exception):
    """The run does not hold what a sitting needs, or the sitting would leak; nothing was registered."""


def _neutral(seed: int, scope: str, name: str) -> str:
    return hashlib.sha256(f"{seed}:{scope}:{name}".encode()).hexdigest()


def neutral_encode(source: Path, target: Path) -> None:
    """The same H.264 encode for every sitting clip: no audio, no metadata, no chapters, a fixed frame rate."""

    from src.pipeline.video import resolve_ffmpeg_executable

    ffmpeg = resolve_ffmpeg_executable()
    if ffmpeg is None:
        raise SittingRefused("ffmpeg was not found; the sitting clips cannot be encoded")
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            str(ffmpeg),
            "-y",
            "-v",
            "error",
            "-i",
            str(source),
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            "-an",
            "-c:v",
            "libx264",
            "-crf",
            "18",
            "-preset",
            "medium",
            "-pix_fmt",
            "yuv420p",
            "-r",
            "16",
            "-fflags",
            "+bitexact",
            "-flags:v",
            "+bitexact",
            "-movflags",
            "+faststart",
            str(target),
        ],
        check=True,
        timeout=600,
    )


def completed_clips(results: Mapping[str, Any]) -> dict[str, Path]:
    """``clip_id -> file`` of every full clip that finished (the smoke clip is never rated)."""

    out: dict[str, Path] = {}
    for row in results["rows"]:
        if row["status"] == "completed" and not row["smoke"]:
            out[row["clip_id"]] = Path(row["path"])
    return out


def _stage(source: Path, staging: Path, seed: int, scope: str, name: str, encode: Encoder) -> Path:
    target = staging / f"{_neutral(seed, scope, name)[:16]}.mp4"
    if not target.exists():
        encode(source, target)
    return target


def _named(spec_plan: Mapping[str, Any], repeat: bool) -> tuple[str, str]:
    """The sitting's task id and title; a repeat needs its own, because a registered id is never reused."""

    if repeat:
        return spec_plan["task_id"] + REPEAT, spec_plan["title"] + " (round 2)"
    return spec_plan["task_id"], spec_plan["title"]


# ------------------------------------------------------------------ pairs


def build_pairs(
    plan: Mapping[str, Any],
    layout: run_mod.Layout,
    results: Mapping[str, Any],
    sitting_root: Path,
    *,
    encode: Encoder | None = None,
    repeat: bool = False,
) -> dict[str, Any]:
    encode = encode or neutral_encode
    spec_plan, seed = plan["sitting"]["pairs"], int(plan["sitting"]["seed"])
    task_id, title = _named(spec_plan, repeat)
    out_dir = sitting_root / "pairs"
    if out_dir.exists():
        raise SittingRefused(f"{out_dir} exists; sittings are never rebuilt over their answers")
    done = completed_clips(results)
    staging = sitting_root / "staging"
    clips: dict[str, dict[str, Path]] = {}
    pictures: dict[str, Path] = {}
    for case in plan["cases"]:
        name = case["case"]
        repair = done.get(plan_mod.clip_id(name, "rv2v"))
        if repair is None:
            continue
        drifted = layout.inputs / f"bernini_trial_{name}_drifted.mp4"
        clips[name] = {
            BASELINE_ARM: _stage(drifted, staging, seed, "pairs", f"{name}|{BASELINE_ARM}", encode),
            CANDIDATE_ARM: _stage(
                repair, staging, seed, "pairs", f"{name}|{CANDIDATE_ARM}", encode
            ),
        }
        pictures[name] = layout.inputs / f"bernini_trial_{name}_picture.png"
        if clips[name][BASELINE_ARM].read_bytes() == clips[name][CANDIDATE_ARM].read_bytes():
            raise SittingRefused(f"{name}: both clips of the pair are the same file")
    if not clips:
        raise SittingRefused("no repair finished, so there is no pair to rate")
    out_dir.mkdir(parents=True)
    result = build_pairing(
        clips,
        baseline_arm=BASELINE_ARM,
        candidate_arm=CANDIDATE_ARM,
        seed=seed,
        out_dir=out_dir,
        dimensions=tuple(spec_plan["questions"]),
    )
    with (out_dir / "pairwise.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    (out_dir / "sources").mkdir(exist_ok=True)
    notes = []
    for row in rows:
        picture = out_dir / "sources" / f"{row['pair']}.png"
        shutil.copyfile(pictures[row["case_id"]], picture)
        notes.append(f"{row['pair']}:\nsource image: {picture}\n")
    (out_dir / "HOW_TO_RATE.txt").write_text("\n".join(notes), encoding="utf-8")
    spec = pairs_set(out_dir, task_id, title)
    spec["instructions"] = spec_plan["instructions"]
    for criterion in spec["criteria"]:
        criterion["label"] = spec_plan["questions"][
            criterion["criterion_id"].removesuffix("_better")
        ]
    validate_spec(spec)
    (out_dir / "rating_set.json").write_text(json.dumps(spec, indent=1), encoding="utf-8")
    return {**result, "task_id": task_id, "spec": str(out_dir / "rating_set.json")}


# ------------------------------------------------------------------ singles


def build_singles(
    plan: Mapping[str, Any],
    layout: run_mod.Layout,
    results: Mapping[str, Any],
    sitting_root: Path,
    keys_dir: Path,
    *,
    encode: Encoder | None = None,
    repeat: bool = False,
) -> dict[str, Any]:
    """One question set per clip. ``repeat`` mixes the repairs with the drifted clips instead of the new clips, which are
    already rated: shown alone, or beside clips the owner knows, every repair would be recognizable as one."""

    encode = encode or neutral_encode
    spec_plan, seed = plan["sitting"]["singles"], int(plan["sitting"]["seed"])
    task_id, title = _named(spec_plan, repeat)
    out_dir = sitting_root / "singles"
    if out_dir.exists():
        raise SittingRefused(f"{out_dir} exists; sittings are never rebuilt over their answers")
    done = completed_clips(results)
    units = []
    for clip in plan_mod.clips_of(plan):
        if clip.clip_id not in done:
            continue
        if clip.task == "rv2v":
            units.append((clip.case, CANDIDATE_ARM, clip.clip_id, done[clip.clip_id]))
            if repeat:
                drifted = layout.inputs / f"bernini_trial_{clip.case}_drifted.mp4"
                units.append((clip.case, BASELINE_ARM, f"{clip.case}|{BASELINE_ARM}", drifted))
        elif not repeat:
            units.append((clip.case, NEW_ARM, clip.clip_id, done[clip.clip_id]))
    if not units:
        raise SittingRefused("no clip finished, so there is nothing to rate")
    units.sort(key=lambda unit: _neutral(seed, task_id, unit[2]))
    staging = sitting_root / "staging"
    (out_dir / "clips").mkdir(parents=True)
    (out_dir / "sources").mkdir()
    items, key = [], {}
    for number, (case_name, arm, name, source) in enumerate(units, start=1):
        item_id = f"s{number:02d}"
        staged = _stage(source, staging, seed, "singles", name, encode)
        shutil.copyfile(staged, out_dir / "clips" / f"{item_id}.mp4")
        shutil.copyfile(
            layout.inputs / f"bernini_trial_{case_name}_picture.png",
            out_dir / "sources" / f"{item_id}.png",
        )
        items.append(
            {
                "item_id": item_id,
                "reference": f"sources/{item_id}.png",
                "clips": [{"clip_id": "A", "label": "A", "path": f"clips/{item_id}.mp4"}],
            }
        )
        key[item_id] = {"case_id": case_name, "arm": arm}
    keys_dir.mkdir(parents=True, exist_ok=True)
    (keys_dir / "singles_key.json").write_text(
        json.dumps({"seed": seed, "key": key}, indent=1, sort_keys=True), encoding="utf-8"
    )
    questions = spec_plan["questions"]
    spec = {
        "schema": SCHEMA,
        "task_id": task_id,
        "title": title,
        "kind": "scores",
        "instructions": spec_plan["instructions"],
        "created_at": _now(),
        "root": str(out_dir.resolve()),
        "criteria": [
            {
                "criterion_id": criterion_id,
                "label": label,
                "type": "enum",
                "required": True,
                "options": [{"value": v, "label": text} for v, text in YES_PARTLY_NO],
            }
            for criterion_id, label in questions.items()
        ],
        "items": items,
        "result": {"adapter": "answer_file", "path": f"answers/{task_id}.json"},
    }
    validate_spec(spec)
    (out_dir / "rating_set.json").write_text(json.dumps(spec, indent=1), encoding="utf-8")
    return {"items": len(items), "task_id": task_id, "spec": str(out_dir / "rating_set.json")}


# ------------------------------------------------------------------ leak check and registration


def leak_problems(sitting_root: Path) -> list[str]:
    """Every place the phone could learn which clip is which: file names and the spec text of both sittings."""

    problems = []
    for name in ("pairs", "singles"):
        base = sitting_root / name
        for path in sorted(base.rglob("*")):
            if path.name in ("pairwise_key.json",):
                continue
            relative = path.relative_to(base).as_posix()
            if FORBIDDEN.search(relative):
                problems.append(f"{name}: the file name {relative!r} names an arm")
        spec = base / "rating_set.json"
        text = spec.read_text(encoding="utf-8") if spec.is_file() else ""
        # the root path is the folder the sitting lives in; judge the text after it
        spec_data = json.loads(text) if text else {}
        spec_data.pop("root", None)
        for hit in sorted({m.group(0).lower() for m in FORBIDDEN.finditer(json.dumps(spec_data))}):
            problems.append(f"{name}: the spec says {hit!r}")
    return problems


def register(spec_path: Path, rating_folder: Path) -> Path:
    """Register a built sitting for the phone's "To rate" tab (a file in the rating folder; the app syncs it)."""

    return register_rating_task(json.loads(spec_path.read_text(encoding="utf-8")), rating_folder)


# ------------------------------------------------------------------ reading the answers


def _pick(choice: str, mapping: Mapping[str, str]) -> str | None:
    """``"repair"``/``"original"``/``"tie"`` from an A, B or Same answer; ``None`` when not answered."""

    value = (choice or "").strip()
    if not value:
        return None
    if value.lower() in ("tie", "same"):
        return "tie"
    if value.upper() in ("A", "B"):
        return mapping[value.upper()]
    raise ValueError(f"{choice!r} is not A, B or Same")


def read_answers(pairs_dir: Path, singles_answers: Path, singles_key: Path) -> dict[str, Any]:
    """Open the keys and tally what was answered. Call this only when every answer is in."""

    pairs: dict[str, dict[str, str | None]] = {}
    key_meta = json.loads((pairs_dir / "pairwise_key.json").read_text(encoding="utf-8"))
    with (pairs_dir / "pairwise.csv").open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            mapping = key_meta["key"][row["case_id"]]
            pairs[row["case_id"]] = {
                column.removesuffix("_better"): _pick(row[column], mapping)
                for column in row
                if column.endswith("_better")
            }
    answers = (
        json.loads(singles_answers.read_text(encoding="utf-8")) if singles_answers.is_file() else {}
    )
    key = json.loads(singles_key.read_text(encoding="utf-8"))["key"]
    singles: dict[str, dict[str, Any]] = {}
    for item in answers.get("answers", []):
        entry = key[item["item_id"]]
        singles[item["item_id"]] = {
            "case_id": entry["case_id"],
            "arm": entry["arm"],
            "values": dict(item.get("values", {})),
        }
    return {"pairs": pairs, "singles": singles, "single_items": sorted(key)}


def repeat_tallies(first: Mapping[str, Any], second: Mapping[str, Any]) -> dict[str, Any]:
    """The repairs as rated in round 2 with the new clips as rated in round 1 (whose "repairs" were the drifted clips)."""

    new = {f"round-1:{k}": v for k, v in first["singles"].items() if v["arm"] == NEW_ARM}
    return {
        "pairs": second["pairs"],
        "singles": {**second["singles"], **new},
        "single_items": [*second["single_items"], *sorted(new)],
    }


def reading_verdict(plan: Mapping[str, Any], tallies: Mapping[str, Any]) -> dict[str, Any]:
    """The plan's frozen reading rule applied to ``read_answers`` output (pure).

    ``promising`` is only ever a reading of this trial, not a qualification. A repair or new clip that never finished is not
    in ``singles`` at all, so it counts as not yes; a missing pair gives no win. Incomplete answers give ``incomplete``.
    """

    rule = plan["reading"]
    pairs, singles = tallies["pairs"], tallies["singles"]
    unanswered = [item for item in tallies["single_items"] if item not in singles] + [
        f"{case}:{name}"
        for case, picks in pairs.items()
        for name, pick in picks.items()
        if pick is None
    ]
    unanswered += [
        f"{item}:{name}"
        for item, entry in singles.items()
        for name in plan["sitting"]["singles"]["questions"]
        if entry["values"].get(name) not in ("yes", "partly", "no")
    ]
    counts = {
        "repairs_yes_same_person": sum(
            1
            for e in singles.values()
            if e["arm"] == CANDIDATE_ARM and e["values"].get("same_person") == "yes"
        ),
        "repair_wins_same_person": sum(
            1 for picks in pairs.values() if picks.get("same_person") == CANDIDATE_ARM
        ),
        "original_wins_motion": sum(
            1 for picks in pairs.values() if picks.get("motion") == BASELINE_ARM
        ),
        "new_yes_same_person": sum(
            1
            for e in singles.values()
            if e["arm"] == NEW_ARM and e["values"].get("same_person") == "yes"
        ),
        "new_no_natural": sum(
            1
            for e in singles.values()
            if e["arm"] == NEW_ARM and e["values"].get("natural") == "no"
        ),
    }
    repair, new = rule["repair"], rule["new"]
    promising_repair = (
        counts["repairs_yes_same_person"] >= repair["same_person_yes_min"]
        and counts["repair_wins_same_person"] >= repair["repair_wins_same_person_min"]
        and counts["original_wins_motion"] <= repair["original_wins_motion_max"]
    )
    promising_new = (
        counts["new_yes_same_person"] >= new["same_person_yes_min"]
        and counts["new_no_natural"] <= new["natural_no_max"]
    )
    reading = "incomplete" if unanswered else None
    return {
        "counts": counts,
        "unanswered": unanswered,
        "repairs": reading or ("promising" if promising_repair else rule["otherwise"]),
        "new_clips": reading or ("promising" if promising_new else rule["otherwise"]),
        "qualified": False,
    }
