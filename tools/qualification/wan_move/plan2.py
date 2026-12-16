"""MOVE-B2: the run plan made from the operator's own setups (the answers of the "Movement setup" task).

The plan has pilot 1's shape, so ``check``, ``run``, ``sitting`` and ``read`` work on it unchanged. It adds ``arms``,
``task_id``, ``title`` and, with a neutral prompt, ``neutral_prompt``. Each used picture is one ``pictures`` entry and
its one or two setups are that entry's paths ``a`` and ``b``.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from src.video import movement_setup
from src.video.movement_paths import MovementPathsError
from tools.qualification.bernini_trial.graphs import graph_digest
from tools.qualification.bernini_trial.plan import SourceRefused
from tools.qualification.wan_move import plan as plan_mod

TASK_ID = "wan-move-pilot-2"
TITLE = "Movement pilot 2"
PATH_IDS = ("a", "b")
#: The order they run: the Wan-Move arms together, then A14B, so models are loaded once.
WAN_MOVE_ARMS = (plan_mod.ARM_GRID, plan_mod.ARM_NEUTRAL, plan_mod.ARM_SINGLE)
#: The phone works out the frame itself; the prepared picture's crop is whole pixels.
_CROP_SLACK = 0.01


def clip_list(
    setups: list[tuple[str, str]], arms: tuple[str, ...], seed: int
) -> list[plan_mod.Clip]:
    """Fit clips, each arm over every setup (same seed across arms), two strength-0 controls, the repeat."""

    first = setups[0]
    full = plan_mod.FULL_FRAMES
    clips = [
        plan_mod.Clip(f"fit-{frames}", plan_mod.FIT_ARM, *first, frames, seed + 1000 + frames, 1.0)
        for frames in (plan_mod.SHORT_FRAMES, full)
    ]
    controls = [
        plan_mod.Clip(f"control-still-{n}", plan_mod.ARM_STILL, *setup, full, seed + n - 1, 0.0)
        for n, setup in enumerate(setups[:2], 1)
    ]
    for arm in (*arms, None):
        if arm in (plan_mod.ARM_A14B, None) and controls:
            clips += controls
            controls = []
        if arm is None:
            break
        clips += [
            plan_mod.Clip(f"{p}-{path}-{arm}", arm, p, path, full, seed + number, 1.0)
            for number, (p, path) in enumerate(setups)
        ]
    clips.append(
        plan_mod.Clip("control-repeat", plan_mod.ARM_REPEAT, *first, full, seed, 1.0, True)
    )
    return clips


def _acceptance(setups: int) -> dict[str, Any]:
    """Pilot 1's proposed lines (of 12) for this many setups."""

    return {
        "peak_vram_below_mib": plan_mod.ACCEPTANCE["peak_vram_below_mib"],
        "grid_follow_yes_at_least": math.ceil(setups * 9 / 12),
        "grid_follow_of": setups,
        "looks_right_points_below_a14b_at_most": setups / 12,
    }


def _document(raw: Mapping[str, Any], frame: Mapping[str, Any], where: str) -> dict[str, Any]:
    given = raw["frame"]
    same = (given["width"], given["height"]) == (frame["width"], frame["height"]) and all(
        abs(given["crop"][key] - frame["crop"][key]) < _CROP_SLACK for key in frame["crop"]
    )
    if not same:
        raise SourceRefused([f"{where}: it was drawn on a different frame from this picture's"])
    return {**raw, "frame": dict(frame)}


def _entry(
    setup_dir: Path, item_id: str, row: Mapping[str, Any], answer: Mapping[str, Any]
) -> dict[str, Any]:
    image = (setup_dir / row["file"]).resolve()
    if not image.is_file() or plan_mod.file_sha256(image) != row["sha256"]:
        raise SourceRefused([f"{item_id}: {image} is missing or has changed since it was shown"])
    frame = plan_mod._frame_of(plan_mod.prepare_picture(image))
    paths = [
        {
            "id": path_id,
            "prompt": setup["prompt"].strip(),
            "document": _document(setup["paths"], frame, f"{item_id}.{path_id}"),
        }
        for path_id, setup in zip(PATH_IDS, answer["setups"], strict=False)
    ]
    return {
        "id": item_id,
        "image": str(image),
        "sha256": row["sha256"],
        "size": [frame["width"], frame["height"]],
        "paths": paths,
    }


def answers_file(root: Path) -> Path:
    """Where the PC writes the setup task's answers under this pilot folder."""

    try:
        task_id = json.loads((root / "setup" / "index.json").read_text(encoding="utf-8"))["task_id"]
    except (OSError, ValueError, KeyError) as exc:
        raise SourceRefused([f"no setup task under {root} (run `setup` first): {exc}"]) from exc
    return root / "setup" / "answers" / f"{task_id}.json"


def make_setup_plan(
    answers: Path, *, neutral_prompt: str = "", seed: int = plan_mod.DEFAULT_SEED
) -> dict[str, Any]:
    """Read the submitted setups; raises ``SourceRefused`` with every problem found."""

    setup_dir = answers.resolve().parent.parent
    try:
        index = json.loads((setup_dir / "index.json").read_text(encoding="utf-8"))
        items = index["items"]
        document = json.loads(answers.read_text(encoding="utf-8"))
        if document["task_id"] != index["task_id"]:
            raise ValueError("the answers are for another setup task")
        given = {a["item_id"]: a["values"]["setup"] for a in document["answers"]}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SourceRefused([f"{answers}: not this setup task's answers ({exc})"]) from exc

    problems: list[str] = []
    entries: list[dict[str, Any]] = []
    for item_id, row in items.items():
        answer = given.get(item_id, {"use": False})
        try:
            if movement_setup.check_answer(answer):
                entries.append(_entry(setup_dir, item_id, row, answer))
        except SourceRefused as exc:
            problems += exc.problems
        except (movement_setup.SetupError, MovementPathsError, ValueError, KeyError) as exc:
            problems.append(f"{item_id}: {type(exc).__name__}: {exc}")
    setups = [(entry["id"], path["id"]) for entry in entries for path in entry["paths"]]
    low, high = movement_setup.MIN_SETUPS, movement_setup.MAX_SETUPS
    if not problems and not low <= len(setups) <= high:
        problems.append(f"{low} to {high} setups are needed; there are {len(setups)}")
    if problems:
        raise SourceRefused(problems)

    neutral_prompt = neutral_prompt.strip()
    arms = tuple(
        arm
        for arm in (*WAN_MOVE_ARMS, plan_mod.ARM_A14B)
        if arm != plan_mod.ARM_NEUTRAL or neutral_prompt
    )
    wan_move, a14b = plan_mod.build_wan_move_spec(), plan_mod.a14b_spec()
    plan: dict[str, Any] = {
        "schema": plan_mod.PLAN_SCHEMA,
        "task_id": TASK_ID,
        "title": TITLE,
        "seed": seed,
        "arms": list(arms),
        "acceptance": _acceptance(len(setups)),
        "workflows": {spec.workflow_id: spec.workflow_version for spec in (wan_move, a14b)},
        "models": [
            {"id": dependency, "filename": filename, "loader": loader, "sha256": digest}
            for dependency, filename, loader, digest in plan_mod.WAN_MOVE_MODEL_FILES
        ],
        "run": {"clip_limit_minutes": 30},
        "pictures": entries,
    }
    if neutral_prompt:
        plan["neutral_prompt"] = neutral_prompt
    rows = []
    for clip in clip_list(setups, arms, seed):
        graph, tracks = plan_mod.build_graph(plan, clip)
        rows.append(
            {
                **clip.__dict__,
                "tracks_sha256": plan_mod._text_digest(tracks),
                "graph_sha256": graph_digest(graph),
            }
        )
    plan["clips"] = rows
    return plan
