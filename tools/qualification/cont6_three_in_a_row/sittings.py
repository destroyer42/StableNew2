"""Post-run: CONT-6's two blind phone sittings and the plan's verdict rule (no GPU, no ComfyUI).

Part A has one item per picture with that picture's three clips as A, B and C in a shuffled order, so they are compared
directly. A clip is the parent's last second up to its hand-off, then all three hops, each cut where the next one starts.
Part B is its own sitting. Every clip goes through CONT-5's encode (one frame rate, no metadata, a neutral name) and the key
is kept outside the sitting folder.
"""

from __future__ import annotations

# Rating-set rules: this builder gives no prompt or on-purpose note; its clips are judged for the person.
# A new set from it adds both (and any input pictures) as tools/review_gateway_rating.py asks.
import json
import re
import shutil
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.video.video_eval_rating_task import SCHEMA, validate_spec
from tools.qualification.cont5_identity import run as cont5
from tools.qualification.cont5_identity import sittings as cont5_sittings
from tools.qualification.cont6_three_in_a_row import plan as plan_mod
from tools.qualification.cont6_three_in_a_row import run as run_mod
from tools.review_gateway_rating import _now

SittingRefused = cont5_sittings.SittingRefused
register = cont5_sittings.register
_neutral = cont5_sittings._neutral

#: Words of this test that would tell the rater how a clip was made, on top of CONT-5's.
ALSO_FORBIDDEN = re.compile(r"today|corrected|\bseeds?\b|\bhops?\b|setting", re.IGNORECASE)
LETTERS = ("A", "B", "C")
#: Identity answers from best to worst.
IDENTITY_ORDER = ("95_or_more", "85_to_94", "70_to_84", "under_70")

#: ``[(source, first frame, one past the last frame or None)]``, the target and the frame rate.
Encoder = Callable[[Sequence[tuple[Path, int, int | None]], Path, int], None]


def chain_filter(cuts: Sequence[tuple[int, int | None]], fps: int) -> str:
    """CONT-5's joined filter over any number of cuts, input ``i`` cut to ``cuts[i]``."""

    finish = f"setpts=PTS-STARTPTS,fps={fps},format=yuv420p,setsar=1"
    parts = [
        f"[{i}:v]trim=start_frame={first}{'' if end is None else f':end_frame={end}'},{finish}[s{i}]"
        for i, (first, end) in enumerate(cuts)
    ]
    labels = "".join(f"[s{i}]" for i in range(len(cuts)))
    return ";".join([*parts, f"{labels}concat=n={len(cuts)}:v=1:a=0[out]"])


def encode_chain(segments: Sequence[tuple[Path, int, int | None]], target: Path, fps: int) -> None:
    cuts = [(first, end) for _path, first, end in segments]
    cont5_sittings.encode_filtered(
        [path for path, _first, _end in segments], chain_filter(cuts, fps), target, fps
    )


def part_a_segments(
    plan: Mapping[str, Any], results: Mapping[str, Any], picture: str, method: str
) -> list[tuple[Path, int, int | None]] | None:
    """What one part A clip is made of, or ``None`` when its chain is not complete."""

    rows = [cont5.completed_row(results, plan_mod.hop_key(picture, method, n)) for n in (1, 2, 3)]
    if any(row is None for row in rows):
        return None
    first = rows[0]["parent"]
    end = int(first["handoff_index"]) + 1
    segments = [(Path(first["parent"]), max(0, end - int(plan["parent_tail_frames"])), end)]
    drop = int(plan["arms"][method]["drop_first"])
    for number, row in enumerate(rows):
        stop = None if number == 2 else int(rows[number + 1]["parent"]["handoff_index"]) + 1
        segments.append((Path(row["path"]), drop, stop))
    return segments


def part_b_segments(
    plan: Mapping[str, Any], results: Mapping[str, Any], key: str
) -> list[tuple[Path, int, int | None]] | None:
    row = cont5.completed_row(results, key)
    if row is None:
        return None
    parent = row["parent"]
    end = int(parent["handoff_index"]) + 1
    return [
        (Path(parent["parent"]), max(0, end - int(plan["parent_tail_frames"])), end),
        (Path(row["path"]), int(plan["arms"]["motion"]["drop_first"]), None),
    ]


def _used(results: Mapping[str, Any], picture: str, method: str) -> int:
    """How many of a redraw chain's three hops started from a corrected frame."""

    rows = [cont5.completed_row(results, plan_mod.hop_key(picture, method, n)) for n in (1, 2, 3)]
    return sum(1 for row in rows if row and (row.get("correction") or {}).get("used"))


def part_a_units(plan: Mapping[str, Any], results: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The items of part A in their shuffled order, each with its complete chains in a shuffled order."""

    seed, task = int(plan["sitting"]["seed"]), plan["sitting"]["part_a"]["task_id"]
    items = []
    for picture in sorted(plan_mod.pictures(plan), key=lambda p: _neutral(seed, task, p)):
        chains = [
            (method, part_a_segments(plan, results, picture, method))
            for method in sorted(
                plan_mod.METHODS, key=lambda m: _neutral(seed, task, f"{picture}__{m}")
            )
        ]
        clips = [
            {
                "segments": segments,
                "key": {"method": method, "corrected_hops": _used(results, picture, method)},
            }
            for method, segments in chains
            if segments is not None
        ]
        if clips:
            items.append({"picture": picture, "clips": clips})
    return items


def part_b_units(plan: Mapping[str, Any], results: Mapping[str, Any]) -> list[dict[str, Any]]:
    """When the old place came back the two clips share a parent and one item; otherwise one item for each picture."""

    seed, task = int(plan["sitting"]["seed"]), plan["sitting"]["part_b"]["task_id"]
    keys = plan_mod.part_b_keys(plan)
    first, second = (parent["case"] for parent in plan["part_b"]["parents"])
    wanted = [(keys["b1"], first, "picture"), (keys["b2"], second, "picture")]
    if (results.get("look") or {}).get("decision") == run_mod.RETURNS:
        wanted[1] = (keys["b2c"], first, "hand_off_face")
    made = []
    for key, picture, reference in wanted:
        segments = part_b_segments(plan, results, key)
        if segments is None:
            continue
        row = cont5.completed_row(results, key) or {}
        made.append(
            (
                picture,
                _neutral(seed, task, key),
                {
                    "segments": segments,
                    "key": {
                        "job": key,
                        "reference": reference,
                        "reference_corrected": bool((row.get("correction") or {}).get("used")),
                    },
                },
            )
        )
    items: dict[str, list[dict[str, Any]]] = {}
    for picture, _order, clip in sorted(made, key=lambda m: m[1]):
        items.setdefault(picture, []).append(clip)
    return [{"picture": picture, "clips": clips} for picture, clips in items.items()]


def build_part(
    plan: Mapping[str, Any],
    layout: cont5.Layout,
    part: str,
    results: Mapping[str, Any],
    *,
    encode: Encoder = encode_chain,
    units: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """One sitting into ``sitting_<part>`` with its key in ``keys_<part>``. A later test passes its own ``units``."""

    sitting_dir, keys_dir = layout.root / f"sitting_{part}", layout.root / f"keys_{part}"
    if sitting_dir.exists():
        raise SittingRefused(f"{sitting_dir} exists; a sitting is never rebuilt over its answers")
    if units is None:
        units = (part_a_units if part == "a" else part_b_units)(plan, results)
    if not units:
        raise SittingRefused(f"no clip of part {part} finished, so there is nothing to rate")
    spec_plan = plan["sitting"][f"part_{part}"]
    (sitting_dir / "clips").mkdir(parents=True)
    (sitting_dir / "sources").mkdir()
    items, key = [], {}
    for number, unit in enumerate(units, start=1):
        item_id = f"s{number:02d}"
        clips, hidden = [], {}
        for letter, clip in zip(LETTERS, unit["clips"], strict=False):
            path = f"clips/{item_id}_{letter}.mp4"
            encode(clip["segments"], sitting_dir / path, int(plan["sitting_fps"]))
            clips.append({"clip_id": letter, "label": letter, "path": path})
            hidden[letter] = clip["key"]
        shutil.copyfile(
            layout.inputs / run_mod.name_of(unit["picture"], "picture"),
            sitting_dir / "sources" / f"{item_id}.png",
        )
        items.append({"item_id": item_id, "reference": f"sources/{item_id}.png", "clips": clips})
        key[item_id] = {"case_id": unit["picture"], "clips": hidden}
    keys_dir.mkdir(parents=True, exist_ok=True)
    (keys_dir / "key.json").write_text(
        json.dumps({"seed": plan["sitting"]["seed"], "key": key}, indent=1, sort_keys=True),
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
        "clips": sum(len(item["clips"]) for item in items),
        "task_id": spec_plan["task_id"],
        "spec": str(sitting_dir / "rating_set.json"),
    }


def leak_problems(sitting_dir: Path) -> list[str]:
    """CONT-5's check, and this test's words in file names and in the spec."""

    problems = cont5_sittings.leak_problems(sitting_dir)
    for path in sorted(sitting_dir.rglob("*")):
        relative = path.relative_to(sitting_dir).as_posix()
        if ALSO_FORBIDDEN.search(relative):
            problems.append(f"the file name {relative!r} names a method")
    spec = sitting_dir / "rating_set.json"
    data = json.loads(spec.read_text(encoding="utf-8")) if spec.is_file() else {}
    data.pop("root", None)
    for hit in sorted({m.group(0).lower() for m in ALSO_FORBIDDEN.finditer(json.dumps(data))}):
        problems.append(f"the spec says {hit!r}")
    return problems


# ------------------------------------------------------------------ reading the answers


def read_part(layout: cont5.Layout, plan: Mapping[str, Any], part: str) -> dict[str, Any] | None:
    """One sitting's answers, and its key only when every answer is in. ``None`` when the sitting was never built."""

    spec_path = layout.root / f"sitting_{part}" / "rating_set.json"
    if not spec_path.is_file():
        return None
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    path = spec_path.parent / spec["result"]["path"]
    document = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    answers = {(a["item_id"], a["clip_id"]): a for a in document.get("answers", [])}
    wanted = {
        name: list(q["options"]) for name, q in plan["sitting"][f"part_{part}"]["questions"].items()
    }
    unanswered = []
    for item in spec["items"]:
        for clip in item["clips"]:
            values = answers.get((item["item_id"], clip["clip_id"]), {}).get("values", {})
            unanswered += [
                f"{item['item_id']}:{clip['clip_id']}:{name}"
                for name, options in wanted.items()
                if values.get(name) not in options
            ]
    if unanswered:
        return {"unanswered": unanswered, "rated": []}
    key = json.loads((layout.root / f"keys_{part}" / "key.json").read_text(encoding="utf-8"))["key"]
    rated = [
        {
            "case_id": key[item]["case_id"],
            **key[item]["clips"][clip],
            "item": f"{item} {clip}",
            "values": dict(answer["values"]),
            "notes": answer.get("notes", ""),
        }
        for (item, clip), answer in sorted(answers.items())
    ]
    return {"unanswered": [], "rated": rated}


def _method_counts(entries: Sequence[Mapping[str, Any]], rule: Mapping[str, Any]) -> dict[str, int]:
    identity = [e["values"]["identity"] for e in entries]
    return {
        "clips_rated": len(entries),
        "identity_top": identity.count(rule["identity_top"]),
        "identity_below_floor": sum(1 for v in identity if v in rule["identity_forbidden"]),
        "join_yes": sum(1 for e in entries if e["values"]["joins"] == "yes"),
        "movement_no": sum(1 for e in entries if e["values"]["movement"] == "no"),
    }


def _against_today(
    entries: Sequence[Mapping[str, Any]],
    control: Sequence[Mapping[str, Any]],
    rule: Mapping[str, Any],
) -> dict[str, Any]:
    """Picture by picture: the identity answer against today's Continue. A picture without both clips is neither."""

    today = {e["case_id"]: IDENTITY_ORDER.index(e["values"]["identity"]) for e in control}
    mine = {e["case_id"]: IDENTITY_ORDER.index(e["values"]["identity"]) for e in entries}
    both = sorted(set(today) & set(mine))
    higher = sum(1 for case in both if mine[case] < today[case])
    lower = sum(1 for case in both if mine[case] > today[case])
    better = higher >= int(rule["better_min_higher"]) and lower == 0
    return {"higher_on": higher, "lower_on": lower, "compared": len(both), "better": better}


def verdict(
    plan: Mapping[str, Any],
    part_a: Mapping[str, Any] | None,
    part_b: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """The plan's verdict rule applied to both sittings (pure).

    While any built clip is unanswered nothing about a method is said. A clip that was never made has no answer and counts
    against its method. A redraw clip counts only when the correction was used in enough of its hops. Nothing is qualified.
    """

    unanswered = [*(part_a or {}).get("unanswered", []), *(part_b or {}).get("unanswered", [])]
    if part_a is None:
        unanswered.append("part A has no sitting")
    if unanswered:
        return {"result": "incomplete", "unanswered": unanswered, "qualified": False}
    rule = plan["verdict"]
    rated = {m: [e for e in part_a["rated"] if e["method"] == m] for m in plan_mod.METHODS}
    methods: dict[str, Any] = {}
    for method, entries in rated.items():
        excluded = []
        if method == "redraw":
            minimum = int(rule["redraw_min_used_hops"])
            excluded = [e for e in entries if e["corrected_hops"] < minimum]
            entries = [e for e in entries if e["corrected_hops"] >= minimum]
        counts = _method_counts(entries, rule)
        passed = (
            counts["identity_top"] >= int(rule["identity_top_min"])
            and counts["identity_below_floor"] == 0
            and counts["join_yes"] >= int(rule["join_yes_min"])
            and counts["movement_no"] == 0
        )
        found: dict[str, Any] = {**counts, "result": "passes" if passed else "does not pass"}
        if method != "today":
            found["against_today"] = _against_today(entries, rated["today"], rule)
        if excluded:
            found["not_counted"] = [e["case_id"] for e in excluded]
        if method == "redraw" and len(entries) < int(rule["identity_top_min"]):
            found["result"] = "not tested: the correction was used on too few clips"
        methods[method] = found

    statements = []
    if methods["today"]["result"] == "passes":
        statements.append("today's Continue passes: nothing needs building for identity")
    for method in ("redraw", "bernini_hold"):
        found = methods[method]
        if found["against_today"]["better"]:
            statements.append(f"{method} is better than today's Continue")
        elif found["result"] == "passes":
            statements.append(f"{method} passes but is not shown to be better")
    return {
        "methods": methods,
        "statements": statements,
        "clips": part_a["rated"],
        "new_place": (part_b or {}).get("rated", []),
        "unanswered": [],
        "qualified": False,
    }
