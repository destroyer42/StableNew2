"""Post-run: the blind phone sitting of CONT-5 and the plan's pass marks (no GPU, no ComfyUI).

One item per finished clip, in a random order set by the plan's seed: the original picture, and one clip that runs from the
end of the parent clip (cut at the hand-off) into the new clip without its held frames, so the join is visible. Every clip is
re-encoded the same way at one frame rate with its metadata removed and gets a neutral name; nothing the phone shows says which
method made it. The key is kept outside the sitting folder and is not opened until every answer is in. The phone app adds its
own notes box to every item.
"""

from __future__ import annotations

# Rating-set rules: this builder gives no prompt or on-purpose note; its clips are judged for the person.
# A new set from it adds both (and any input pictures) as tools/review_gateway_rating.py asks.
import hashlib
import json
import re
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.video.video_eval_rating_task import SCHEMA, register_rating_task, validate_spec
from tools.qualification.cont5_identity import graphs as graphs_mod
from tools.qualification.cont5_identity import join as join_mod
from tools.qualification.cont5_identity import plan as plan_mod
from tools.qualification.cont5_identity import run as run_mod
from tools.review_gateway_rating import _now

#: Words that would tell the rater how a clip was made.
FORBIDDEN = re.compile(
    r"bernini|hold|motion|redraw|qwen|animate|a14b|driv|edit|cont3|\barms?\b|baseline|candidate",
    re.IGNORECASE,
)

Encoder = Callable[[Path, int, int, Path, int, Path, int], None]


class SittingRefused(Exception):
    """The run does not hold what a sitting needs, or the sitting would leak; nothing was registered."""


def _neutral(seed: int, scope: str, name: str) -> str:
    return hashlib.sha256(f"{seed}:{scope}:{name}".encode()).hexdigest()


def joined_filter(index: int, tail: int, drop_first: int, fps: int) -> str:
    """The ffmpeg filter graph: the parent's last ``tail`` frames up to ``index``, then the new clip after its held frames,
    each brought to the same constant frame rate (48 holds both 16 and 24 exactly, by repeating frames)."""

    first = max(0, index - tail + 1)
    finish = f"setpts=PTS-STARTPTS,fps={fps},format=yuv420p,setsar=1"
    return (
        f"[0:v]trim=start_frame={first}:end_frame={index + 1},{finish}[before];"
        f"[1:v]trim=start_frame={drop_first},{finish}[after];"
        "[before][after]concat=n=2:v=1:a=0[out]"
    )


def encode_joined(
    parent: Path, index: int, tail: int, clip: Path, drop_first: int, target: Path, fps: int
) -> None:
    """One sitting clip: the parent's end and then the new clip."""

    encode_filtered([parent, clip], joined_filter(index, tail, drop_first, fps), target, fps)


def encode_filtered(sources: Sequence[Path], graph: str, target: Path, fps: int) -> None:
    """``sources`` through ``graph`` (its output is ``[out]``): the same H.264 encode for every sitting clip, no audio,
    no metadata, no chapters.
    """

    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            join_mod.ffmpeg_exe(),
            "-y",
            "-v",
            "error",
            *[part for source in sources for part in ("-i", str(source))],
            "-filter_complex",
            graph,
            "-map",
            "[out]",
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
            "-r",
            str(fps),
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


def units_of(plan: Mapping[str, Any], results: Mapping[str, Any]) -> list[plan_mod.Clip]:
    """The finished clips in the sitting's order."""

    seed, task_id = int(plan["sitting"]["seed"]), plan["sitting"]["task_id"]
    made = [
        c for c in plan_mod.clips_of(plan) if run_mod.completed_row(results, c.clip_id) is not None
    ]
    return sorted(made, key=lambda c: _neutral(seed, task_id, c.clip_id))


def build(
    plan: Mapping[str, Any],
    layout: run_mod.Layout,
    results: Mapping[str, Any],
    parents: Mapping[str, Path],
    sitting_dir: Path,
    keys_dir: Path,
    *,
    encode: Encoder | None = None,
) -> dict[str, Any]:
    encode = encode or encode_joined
    if sitting_dir.exists():
        raise SittingRefused(f"{sitting_dir} exists; a sitting is never rebuilt over its answers")
    units = units_of(plan, results)
    if not units:
        raise SittingRefused("no clip finished, so there is nothing to rate")
    spec_plan = plan["sitting"]
    tail = int(plan["parent_tail_frames"])
    (sitting_dir / "clips").mkdir(parents=True)
    (sitting_dir / "sources").mkdir()
    items, key = [], {}
    for number, clip in enumerate(units, start=1):
        item_id = f"s{number:02d}"
        case = plan_mod.case_of(plan, clip.case)
        encode(
            parents[clip.case],
            int(case["handoff"]["index"]),
            tail,
            layout.clip_path(clip.clip_id),
            int(plan["arms"][clip.arm]["drop_first"]),
            sitting_dir / "clips" / f"{item_id}.mp4",
            int(plan["sitting_fps"]),
        )
        shutil.copyfile(
            layout.inputs / graphs_mod.name_of(clip.case, "picture"),
            sitting_dir / "sources" / f"{item_id}.png",
        )
        items.append(
            {
                "item_id": item_id,
                "reference": f"sources/{item_id}.png",
                "clips": [{"clip_id": "A", "label": "A", "path": f"clips/{item_id}.mp4"}],
            }
        )
        row = run_mod.completed_row(results, clip.clip_id) or {}
        key[item_id] = {"case_id": clip.case, "arm": clip.arm, "setting": row.get("setting", "")}
    keys_dir.mkdir(parents=True, exist_ok=True)
    (keys_dir / "key.json").write_text(
        json.dumps(
            {"seed": spec_plan["seed"], "fallback_used": run_mod.switched(results), "key": key},
            indent=1,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    spec = {
        "schema": SCHEMA,
        "task_id": spec_plan["task_id"],
        "title": spec_plan["title"],
        "kind": "scores",
        "instructions": spec_plan["instructions"],
        "created_at": _now(),
        "root": str(sitting_dir.resolve()),
        "criteria": [
            {
                "criterion_id": criterion_id,
                "label": question["label"],
                "type": "enum",
                "required": True,
                "options": [{"value": v, "label": text} for v, text in question["options"].items()],
            }
            for criterion_id, question in spec_plan["questions"].items()
        ],
        "items": items,
        "result": {"adapter": "answer_file", "path": f"answers/{spec_plan['task_id']}.json"},
    }
    validate_spec(spec)
    (sitting_dir / "rating_set.json").write_text(json.dumps(spec, indent=1), encoding="utf-8")
    return {
        "items": len(items),
        "task_id": spec_plan["task_id"],
        "spec": str(sitting_dir / "rating_set.json"),
    }


def leak_problems(sitting_dir: Path) -> list[str]:
    """Every place the phone could learn how a clip was made: file names inside the sitting and the spec's text."""

    problems = []
    for path in sorted(sitting_dir.rglob("*")):
        relative = path.relative_to(sitting_dir).as_posix()
        if FORBIDDEN.search(relative):
            problems.append(f"the file name {relative!r} names a method")
    spec = sitting_dir / "rating_set.json"
    data = json.loads(spec.read_text(encoding="utf-8")) if spec.is_file() else {}
    # the root path is the folder the sitting lives in; judge the text apart from it
    data.pop("root", None)
    for hit in sorted({m.group(0).lower() for m in FORBIDDEN.finditer(json.dumps(data))}):
        problems.append(f"the spec says {hit!r}")
    return problems


def register(spec_path: Path, rating_folder: Path) -> Path:
    """Register a built sitting for the phone's "To rate" tab (a file in the rating folder; the app syncs it)."""

    return register_rating_task(json.loads(spec_path.read_text(encoding="utf-8")), rating_folder)


# ------------------------------------------------------------------ reading the answers


def read_answers(answers_file: Path, key_file: Path) -> dict[str, Any]:
    """Open the key and join it to the answers. Call this only when every answer is in."""

    opened = json.loads(key_file.read_text(encoding="utf-8"))
    key = opened["key"]
    answers = json.loads(answers_file.read_text(encoding="utf-8")) if answers_file.is_file() else {}
    rated = {}
    for item in answers.get("answers", []):
        rated[item["item_id"]] = {
            **key[item["item_id"]],
            "values": dict(item.get("values", {})),
            "notes": item.get("notes", ""),
        }
    fallback = bool(opened.get("fallback_used"))
    return {"items": sorted(key), "rated": rated, "fallback_used": fallback}


def _counts(entries: list[Mapping[str, Any]], marks: Mapping[str, Any]) -> dict[str, int]:
    identity = [e["values"].get("identity") for e in entries]
    return {
        "clips_rated": len(entries),
        "identity_top": identity.count(marks["identity_top"]),
        "identity_below_floor": sum(1 for v in identity if v in marks["identity_forbidden"]),
        "join_yes": sum(1 for e in entries if e["values"].get("join") == "yes"),
    }


def _settings(entries: list[Mapping[str, Any]], marks: Mapping[str, Any]) -> dict[str, Any]:
    """Settings A and B apart, when the hold method used both: neither can pass on two clips."""

    follow = marks["setting_b_follow_up"]
    found = {}
    for setting in (graphs_mod.SETTING_A, graphs_mod.SETTING_B):
        counts = _counts([e for e in entries if e.get("setting") == setting], marks)
        result = "does not pass"
        if setting == graphs_mod.SETTING_B:
            shown = (
                counts["clips_rated"] == follow["clips"]
                and counts["identity_top"] >= follow["identity_top_min"]
                and counts["identity_below_floor"] == 0
                and counts["join_yes"] >= follow["join_yes_min"]
            )
            result = "worth a follow-up test" if shown else "not shown"
        found[setting] = {**counts, "result": result}
    return found


def verdict(plan: Mapping[str, Any], tallies: Mapping[str, Any]) -> dict[str, Any]:
    """The plan's pass marks applied to ``read_answers`` output (pure).

    A clip that was never made has no answer and counts against its method. With an answer missing the whole verdict is
    ``incomplete``. A pass is a screen over four clips, never a qualification. When the hold method used setting B it cannot
    pass, and its two settings are reported apart.
    """

    marks = plan["pass_marks"]
    rated = tallies["rated"]
    wanted = {c: list(q["options"]) for c, q in plan["sitting"]["questions"].items()}
    unanswered = [item for item in tallies["items"] if item not in rated] + [
        f"{item}:{name}"
        for item, entry in rated.items()
        for name, values in wanted.items()
        if entry["values"].get(name) not in values
    ]
    arms = {}
    for arm in plan_mod.ARMS:
        entries = [e for e in rated.values() if e["arm"] == arm]
        if tallies.get("fallback_used") and arm == plan["join_check"]["arm"]:
            settings = _settings(entries, marks)
            if unanswered:
                for found in settings.values():
                    found["result"] = "incomplete"
            arms[arm] = {
                "result": "incomplete" if unanswered else "does not pass",
                "settings": settings,
            }
            continue
        counts = _counts(entries, marks)
        passed = (
            counts["identity_top"] >= marks["identity_top_min"]
            and counts["identity_below_floor"] == 0
            and counts["join_yes"] >= marks["join_yes_min"]
        )
        if unanswered:
            result = "incomplete"
        else:
            result = "passes the screen" if passed else "does not pass"
        arms[arm] = {**counts, "result": result}
    return {"arms": arms, "unanswered": unanswered, "qualified": False}
