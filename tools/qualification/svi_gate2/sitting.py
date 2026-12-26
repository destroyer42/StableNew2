"""The blind sitting (one set: two joined clips per picture) and its reading once every answer is in."""

from __future__ import annotations

import json
import random
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image

from src.utils.atomic_io import atomic_write_json
from tools.qualification.cont6_three_in_a_row import plan as cont6_plan
from tools.qualification.cont6_three_in_a_row import sittings as cont6_sittings
from tools.qualification.svi_gate2 import graphs
from tools.qualification.svi_gate2 import plan as plan_mod
from tools.qualification.svi_gate2.run import Screen
from tools.qualification.svi_gate2.verdict import CHALLENGER, CONTROL, gate2

TASK_ID = "video05b-svi-gate2"
SEED = 6612
PIECE = {
    "label": "In which part does it first stop being the same person?",
    "options": {"never": "It stays the same person", "1": "First", "2": "Second", "3": "Third"},
}


def questions() -> dict[str, Any]:
    """CONT-6's three questions unchanged, plus which part the person is first lost in."""

    return {**cont6_plan.load_plan()["sitting"]["part_a"]["questions"], "piece": PIECE}


def segments(screen: Screen, name: str, arm: str) -> list[tuple[Path, int, int | None]]:
    """The end of the parent, then every part of one method's chain without its repeated frames."""

    case = screen.cases[name]
    parent = screen.parent_clip(name)
    if case["group"] == plan_mod.MAIN:
        end = int(case["handoff"]["index"]) + 1
    else:
        end = graphs.FRAMES
    found: list[tuple[Path, int, int | None]] = [
        (parent, max(0, end - int(screen.plan["parent_tail_frames"])), end)
    ]
    drop = int(screen.plan["drop_first"][arm])
    for hop in range(1, len(case["hops"]) + 1):
        clip = Path(screen.done(plan_mod.job_id(name, arm, hop))["clip"])
        stop = None
        # today's next part starts from a hand-off frame, so this one ends there
        if arm == CONTROL and hop < len(case["hops"]):
            frames = sorted(
                (screen.layout.root / "frames" / plan_mod.job_id(name, arm, hop)).glob("*.png")
            )
            chosen = screen.handoff(name, hop + 1)
            stop = [p.name for p in frames].index(chosen.name) + 1
        found.append((clip, drop, stop))
    return found


def asked(hops: Sequence[Mapping[str, Any]]) -> str:
    """What each new part was asked to show; both clips got the same words."""

    return " ".join(f"Part {n}: {hop['prompt']}" for n, hop in enumerate(hops, start=1))[:2000]


def build(
    screen: Screen,
    names: Sequence[str],
    folder: Path,
    keys: Path,
    *,
    encode: Callable[..., None] = cont6_sittings.encode_chain,
) -> Path:
    if folder.exists():
        raise FileExistsError(f"{folder} exists; a sitting is never rebuilt over its answers")
    (folder / "clips").mkdir(parents=True)
    (folder / "sources").mkdir()
    rng = random.Random(SEED)
    order = list(names)
    rng.shuffle(order)
    items, key = [], {}
    for number, name in enumerate(order, start=1):
        item = f"s{number:02d}"
        arms = [CONTROL, CHALLENGER]
        rng.shuffle(arms)
        clips = []
        for letter, arm in zip("AB", arms, strict=True):
            path = f"clips/{item}_{letter}.mp4"
            encode(segments(screen, name, arm), folder / path, 48)
            clips.append({"clip_id": letter, "label": letter, "path": path})
        with Image.open(screen.picture(name)) as image:
            image.save(folder / "sources" / f"{item}.png")
        key[item] = {
            "case": name,
            "group": screen.cases[name]["group"],
            "clips": dict(zip("AB", arms, strict=True)),
        }
        items.append(
            {
                "item_id": item,
                "reference": f"sources/{item}.png",
                "context": asked(screen.cases[name]["hops"]),
                "clips": clips,
            }
        )
    spec = {
        "schema": "stablenew.rating-set.v1",
        "task_id": TASK_ID,
        "title": "A longer clip, made two ways: is it still the same person?",
        "kind": "scores",
        "instructions": "Each item has one picture, the original, and two clips A and B. Each clip starts with the end of an earlier clip and goes on through new scenes. Watch each clip to the end and answer under it. Nothing was put in every clip on purpose.",
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "root": str(folder),
        "criteria": [
            {
                "criterion_id": ident,
                "label": q["label"],
                "type": "enum",
                "required": True,
                "options": [{"value": v, "label": text} for v, text in q["options"].items()],
            }
            for ident, q in questions().items()
        ],
        "items": items,
        "result": {"adapter": "answer_file", "path": f"answers/{TASK_ID}.json"},
    }
    atomic_write_json(folder / "rating_set.json", spec, indent=1)
    keys.mkdir(parents=True, exist_ok=True)
    atomic_write_json(keys / "key.json", {"key": key}, indent=1)
    return folder / "rating_set.json"


def read(folder: Path, keys: Path) -> dict[str, Any]:
    """The verdict, or what is still unanswered; the key is opened only when nothing is."""

    spec = json.loads((folder / "rating_set.json").read_text(encoding="utf-8"))
    path = folder / spec["result"]["path"]
    document = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    answers: Mapping[tuple[str, str], Mapping[str, str]] = {
        (a["item_id"], a["clip_id"]): a.get("values", {}) for a in document.get("answers", [])
    }
    unanswered = [
        f"{item['item_id']}:{clip['clip_id']}:{name}"
        for item in spec["items"]
        for clip in item["clips"]
        for name, q in questions().items()
        if answers.get((item["item_id"], clip["clip_id"]), {}).get(name) not in q["options"]
    ]
    if unanswered:
        return {"unanswered": unanswered}
    key = json.loads((keys / "key.json").read_text(encoding="utf-8"))["key"]
    groups: dict[str, dict[str, Any]] = {plan_mod.MAIN: {}, plan_mod.HARD: {}}
    for item, entry in key.items():
        groups[entry["group"]][entry["case"]] = {
            arm: answers[(item, letter)] for letter, arm in entry["clips"].items()
        }
    rule = cont6_plan.load_plan()["verdict"]
    return {"gate2": gate2(groups[plan_mod.MAIN], rule), "hard_cases": groups[plan_mod.HARD]}
