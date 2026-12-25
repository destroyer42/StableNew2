"""Post-run: the rating clips and the blind phone sittings of the CONT-3 screen (reads the finished run only; no GPU).

A rating clip is the parent's 16 frames ending at the hand-off frame, then hop 1 without its first frame and hop 2 without
its repeated carry frame: 176 frames at 16 fps, no smoothing. Frames come from each arm job's sequence ledger and are
checked against its recorded hashes. Sittings use the review gateway's formats (``tools.review_gateway_rating``): a pairs
folder (``pairwise.csv``, ``pairwise_key.json``, ``HOW_TO_RATE.txt``) and single-clip questions answered into a file. Clip
files get neutral names; arm ids appear only in the key files, which stay on this PC.
"""

from __future__ import annotations

# Rating-set rules: this builder gives no prompt or on-purpose note; its clips are judged for the person and the joins.
# A new set from it adds both (and any input pictures) as tools/review_gateway_rating.py asks.
import hashlib
import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.video.video_eval_rating_task import SCHEMA, register_rating_task, validate_spec
from tools.qualification.cont3_svi_ref import plan as plan_mod
from tools.qualification.vid_cand382.pairwise import arm_order_is_swapped, build_pairing
from tools.review_gateway_rating import _now, pairs_set

#: The five pair questions, in the order the phone asks them (the work package's wording).
QUESTIONS: dict[str, str] = {
    "same_person": "Which is still the same person as the picture?",
    "anatomy": "Better anatomy",
    "motion": "More natural motion",
    "artifacts": "Fewer ghosts or artifacts (see-through copies, doubling, flicker)",
    "keep": "The one I would keep",
}
SAME_PERSON_VALUES = (("yes", "Yes"), ("partly", "Partly"), ("no", "No"))
PAIRS_TASK = "cont3-svi-ref-pairs"
SAME_PERSON_TASK = "cont3-same-person"
FOLLOW_UP_TASKS = {("b", "c"): "cont3-svi-ref-b-vs-c", ("a", "c"): "cont3-svi-ref-a-vs-c"}
SEED = 303
_PAIR_INSTRUCTIONS = (
    "The picture is the original. Play both clips, then answer each question: A, B or Same (no difference you can "
    "see). The review tab may show these clips with their model: submit before browsing them there."
)
_SINGLE_INSTRUCTIONS = (
    "Play the clip and compare the person at the end with the picture. Yes, Partly or No."
)

Encoder = Callable[[Sequence[Path], Path, int], None]


class SittingRefused(Exception):
    """The run does not hold what a sitting needs; nothing was written."""


# ------------------------------------------------------------------ rating clips


def _ledger(path: str | Path) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("state") != "completed":
        raise SittingRefused(f"the sequence ledger {path} is {data.get('state')!r}, not completed")
    return data


def segment_frames(ledger: Mapping[str, Any], index: int, expected: int) -> list[Path]:
    """The frames of ledger segment ``index``: every file present, with its recorded hash, and the planned count."""

    segment = next((s for s in ledger.get("segments", []) if int(s["index"]) == index), None)
    if segment is None:
        raise SittingRefused(f"the ledger has no segment {index}")
    records = segment.get("frames") or []
    if len(records) != expected:
        raise SittingRefused(f"segment {index} has {len(records)} frames, the plan says {expected}")
    paths: list[Path] = []
    for record in records:
        path = Path(record["path"])
        if not path.is_file() or plan_mod.file_sha256(path) != record["sha256"]:
            raise SittingRefused(f"frame {path.name} of segment {index} is missing or changed")
        paths.append(path)
    return paths


def rating_frames(
    plan: Mapping[str, Any], stage: str, ledger_path: str | Path, handoff: Mapping[str, Any]
) -> list[Path]:
    """The 176 frames of one arm's rating clip (see the module text)."""

    ledger = _ledger(ledger_path)
    segments = plan["arms"][stage]["segments"]
    frames = [Path(p) for p in handoff["lead"]]
    for index, (motion, count, _rule) in enumerate(segments):
        if motion in ("hop1", "hop2"):
            frames.extend(segment_frames(ledger, index, count)[1:])
    return frames


def encode_frames(frames: Sequence[Path], out_path: Path, fps: int) -> None:
    """Encode with the shared ASM-332 frame-sequence engine (the one BT.709 chain), then move the movie into place."""

    from src.video.movie_assembly_compiler import (
        RESOLUTION_MATCH_FIRST,
        AssemblyIntentClip,
        MovieAssemblyIntent,
        freeze_movie_assembly,
    )
    from src.video.movie_assembly_engine import run_movie_assembly
    from src.video.movie_assembly_models import MODE_SEQUENCE

    work = out_path.parent / f".{out_path.stem}_asm"
    spec = freeze_movie_assembly(
        MovieAssemblyIntent(
            clips=tuple(AssemblyIntentClip(str(frame)) for frame in frames),
            mode=MODE_SEQUENCE,
            fps=fps,
            resolution=RESOLUTION_MATCH_FIRST,
            transition_seconds=0.0,
            clip_name=out_path.stem,
        )
    )
    outcome = run_movie_assembly(spec, run_dir=work, job_id="cont3-rating")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(outcome.output_path), out_path)
    shutil.rmtree(work, ignore_errors=True)


def build_rating_clips(
    plan: Mapping[str, Any],
    stages: Mapping[str, Mapping[str, Any]],
    handoffs: Mapping[str, Mapping[str, Any]],
    out_dir: Path,
    *,
    arms: Sequence[str],
    encode: Encoder = encode_frames,
) -> dict[str, dict[str, Path]]:
    """``case -> {arm: clip}`` for the completed jobs of ``arms`` (a stage id lower-cased); skipped cases are absent."""

    clips: dict[str, dict[str, Path]] = {}
    for arm in arms:
        stage = arm.upper()
        for job in stages[stage]["jobs"]:
            case = job["case_id"]
            if job["status"] != "completed" or not job.get("ledger") or case not in handoffs:
                continue
            target = out_dir / f"{case}__{arm}.mp4"
            if not target.exists():
                encode(
                    rating_frames(plan, stage, job["ledger"], handoffs[case]), target, plan["fps"]
                )
            clips.setdefault(case, {})[arm] = target
    return clips


# ------------------------------------------------------------------ sittings


def _neutral(seed: int, scope: str, name: str) -> str:
    return hashlib.sha256(f"{seed}:{scope}:{name}".encode()).hexdigest()


def build_pairs_sitting(
    clips: Mapping[str, Mapping[str, Path]],
    pictures: Mapping[str, Path],
    x_arm: str,
    y_arm: str,
    out_dir: Path,
    *,
    task_id: str,
    title: str,
    seed: int = SEED,
    questions: Mapping[str, str] = QUESTIONS,
) -> dict[str, Any]:
    """The pairs folder and its ``rating_set.json`` (x_arm is the sheet's baseline, y_arm its candidate).

    ``questions`` maps each sheet question to the wording the phone shows (CONT-3 asks all five; CONT-4's reach pairs ask
    two).
    """

    result = build_pairing(
        {case: dict(arms) for case, arms in clips.items()},
        baseline_arm=x_arm,
        candidate_arm=y_arm,
        seed=seed,
        out_dir=out_dir,
        dimensions=tuple(questions),
    )
    import csv

    with (out_dir / "pairwise.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    notes = []
    (out_dir / "sources").mkdir(exist_ok=True)
    for row in rows:
        picture = out_dir / "sources" / f"{row['pair']}.png"
        shutil.copyfile(pictures[row["case_id"]], picture)
        notes.append(f"{row['pair']}:\nsource image: {picture}\n")
    (out_dir / "HOW_TO_RATE.txt").write_text("\n".join(notes), encoding="utf-8")
    spec = pairs_set(out_dir, task_id, title)
    spec["instructions"] = _PAIR_INSTRUCTIONS
    for criterion in spec["criteria"]:
        name = criterion["criterion_id"].removesuffix("_better")
        criterion["label"] = questions[name]
    validate_spec(spec)
    (out_dir / "rating_set.json").write_text(json.dumps(spec, indent=1), encoding="utf-8")
    return {**result, "task_id": task_id, "spec": str(out_dir / "rating_set.json")}


def build_same_person_sitting(
    clips: Mapping[str, Mapping[str, Path]],
    pictures: Mapping[str, Path],
    arms: Sequence[str],
    out_dir: Path,
    *,
    task_id: str = SAME_PERSON_TASK,
    title: str = "Is this still the person in the picture?",
    seed: int = SEED,
    criteria: Sequence[Mapping[str, Any]] | None = None,
    instructions: str = _SINGLE_INSTRUCTIONS,
) -> dict[str, Any]:
    """One single-clip question set per (case, arm) clip, shuffled; the answers go to ``answers/<task>.json``.

    ``criteria`` replaces CONT-3's one Yes / Partly / No question with the caller's (each a full criterion dict).
    """

    if out_dir.exists():
        raise SittingRefused(f"{out_dir} exists; sittings are never rebuilt over their answers")
    units = [(case, arm) for case in sorted(clips) for arm in arms if arm in clips[case]]
    units.sort(key=lambda unit: _neutral(seed, task_id, f"{unit[0]}|{unit[1]}"))
    (out_dir / "clips").mkdir(parents=True)
    (out_dir / "sources").mkdir()
    items, key = [], {}
    for number, (case, arm) in enumerate(units, start=1):
        item_id = f"s{number:02d}"
        shutil.copyfile(clips[case][arm], out_dir / "clips" / f"{item_id}.mp4")
        shutil.copyfile(pictures[case], out_dir / "sources" / f"{item_id}.png")
        items.append(
            {
                "item_id": item_id,
                "reference": f"sources/{item_id}.png",
                "clips": [{"clip_id": "A", "label": "A", "path": f"clips/{item_id}.mp4"}],
            }
        )
        key[item_id] = {"case_id": case, "arm": arm}
    (out_dir / "same_person_key.json").write_text(
        json.dumps({"seed": seed, "key": key}, indent=1, sort_keys=True), encoding="utf-8"
    )
    spec = {
        "schema": SCHEMA,
        "task_id": task_id,
        "title": title,
        "kind": "scores",
        "instructions": instructions,
        "created_at": _now(),
        "root": str(out_dir.resolve()),
        "criteria": [dict(item) for item in criteria]
        if criteria is not None
        else [
            {
                "criterion_id": "still_same_person",
                "label": "By the end, is this still the person in the picture?",
                "type": "enum",
                "required": True,
                "options": [{"value": v, "label": label} for v, label in SAME_PERSON_VALUES],
            }
        ],
        "items": items,
        "result": {"adapter": "answer_file", "path": f"answers/{task_id}.json"},
    }
    validate_spec(spec)
    (out_dir / "rating_set.json").write_text(json.dumps(spec, indent=1), encoding="utf-8")
    return {"items": len(items), "task_id": task_id, "spec": str(out_dir / "rating_set.json")}


def register(spec_path: Path, rating_folder: Path) -> Path:
    """Register a built sitting for the phone's "To rate" tab (a file in the rating folder; the app syncs it)."""

    return register_rating_task(json.loads(spec_path.read_text(encoding="utf-8")), rating_folder)


__all__ = [
    "FOLLOW_UP_TASKS",
    "PAIRS_TASK",
    "QUESTIONS",
    "SAME_PERSON_TASK",
    "SittingRefused",
    "arm_order_is_swapped",
    "build_pairs_sitting",
    "build_rating_clips",
    "build_same_person_sitting",
    "encode_frames",
    "rating_frames",
    "register",
]
