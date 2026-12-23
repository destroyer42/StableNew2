"""The blind To Rate sitting of one test and the reading of its answers against the rule in the plan.

``vae`` and ``lightning`` show pairs, ``control`` single pictures, ``orbit`` single clips. No text names an arm; which arm made
what is only in the keys folder. The pose and the grid pattern are measured on the CPU, not asked.
"""

from __future__ import annotations

import json
import re
import statistics
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from src.utils.atomic_io import atomic_write_json
from src.video.video_eval_rating_task import SCHEMA, validate_spec
from tools.qualification.bernini_trial.run import Layout
from tools.qualification.bernini_trial.sittings import (
    YES_PARTLY_NO,
    SittingRefused,
    _neutral,
    neutral_encode,
    register,
)
from tools.qualification.cnet_pose.score import reference_points, score_pictures
from tools.qualification.model_sets_4 import plan as plan_mod
from tools.review_gateway_rating import _now

OVERALL = tuple((str(n), str(n)) for n in (1, 2, 3, 4, 5))
PAIR_CRITERIA = (
    ("better", "Which is better?", (("A", "A"), ("B", "B"), ("same", "Same"))),
    (
        "fault",
        "A grid, a pattern or something broken?",
        (("none", "No"), ("A", "In A"), ("B", "In B"), ("both", "In both")),
    ),
)
CRITERIA: dict[str, tuple[tuple[str, str, tuple[tuple[str, str], ...]], ...]] = {
    plan_mod.VAE: PAIR_CRITERIA,
    plan_mod.LIGHTNING: PAIR_CRITERIA,
    plan_mod.CONTROL: (("overall", "How good is it? (5 is best)", OVERALL),),
    plan_mod.ORBIT: (
        ("asked", "The camera really circles around the person", YES_PARTLY_NO),
        (
            "direction",
            "The camera goes to the",
            (("left", "Left"), ("right", "Right"), ("unclear", "Can't tell")),
        ),
        ("person", "Same person", YES_PARTLY_NO),
        ("overall", "Overall (5 is best)", OVERALL),
    ),
}
TITLES = {
    plan_mod.VAE: "Fine detail: skin, cloth, leaves",
    plan_mod.LIGHTNING: "Two versions of a picture",
    plan_mod.CONTROL: "Full-body pictures",
    plan_mod.ORBIT: "The camera circles",
}
INSTRUCTIONS = {
    plan_mod.VAE: "Each picture shows the whole image and, beside it, the same small part enlarged 3 times. Say which is better.",
    plan_mod.LIGHTNING: "Two pictures of the same prompt. Say which is better and whether one shows a fault.",
    plan_mod.CONTROL: "Say how good each picture is: body, hands, face and overall look.",
    plan_mod.ORBIT: "Each item has the start picture and one clip. The camera should circle around the person, to the left.",
}
CROP, ZOOM = 320, 3
_FORBIDDEN = re.compile(
    r"(?<![a-z])(vae|lora|lightning|steps?|control\w*|strength|qwen|z-image|wan2|a14b|arm|stock|fixed|orbit)(?![a-z])",
    re.IGNORECASE,
)


def task_id(test: str) -> str:
    return f"model-sets-4-{test}"


def _pixels(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=np.int16)


def crop_box(first: np.ndarray, second: np.ndarray) -> tuple[int, int, int, int]:
    """The ``CROP`` pixel square where the two decodes differ most, so both arms show the same place."""

    difference = np.abs(first - second).sum(axis=2)
    height, width = difference.shape
    best = max(
        (int(difference[y : y + CROP, x : x + CROP].sum()), -y, -x)
        for y in range(0, max(1, height - CROP + 1), CROP // 4)
        for x in range(0, max(1, width - CROP + 1), CROP // 4)
    )
    y, x = -best[1], -best[2]
    return x, y, min(width, x + CROP), min(height, y + CROP)


def panel(picture: np.ndarray, box: tuple[int, int, int, int]) -> Image.Image:
    """The whole picture with the enlarged part to its right (nearest pixel, so nothing is smoothed away)."""

    whole = Image.fromarray(picture.astype(np.uint8))
    part = whole.crop(box)
    part = part.resize((part.width * ZOOM, part.height * ZOOM), Image.Resampling.NEAREST)
    sheet = Image.new("RGB", (whole.width + part.width, max(whole.height, part.height)))
    sheet.paste(whole, (0, 0))
    sheet.paste(part, (whole.width, 0))
    return sheet


def grid_measure(path: Path, period: int = 16) -> float:
    """How much stronger the steps between neighbouring pixels are on the worst line of a ``period`` pixel grid.

    0 is no grid; it is reported beside the ratings and is in no pass rule.
    """

    pixels = _pixels(path).mean(axis=2)
    worst = 0.0
    for steps in (
        np.abs(np.diff(pixels, axis=0)).mean(axis=1),
        np.abs(np.diff(pixels, axis=1)).mean(axis=0),
    ):
        folded = np.array([steps[phase::period].mean() for phase in range(period)])
        middle = float(np.median(folded))
        if middle > 0:
            worst = max(worst, float(folded.max()) / middle - 1.0)
    return round(worst, 4)


def _done(results: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {r["clip_id"]: r for r in results["rows"] if r["status"] == "completed"}


def outputs_by_case(
    plan: Mapping[str, Any], results: Mapping[str, Any]
) -> dict[str, dict[str, Path]]:
    """``{case: {arm: picture or clip}}`` of what finished."""

    done = _done(results)
    found: dict[str, dict[str, Path]] = {}
    for job in plan_mod.jobs_of(plan):
        if job.job_id in done:
            for arm, path in done[job.job_id]["outputs"].items():
                found.setdefault(job.case, {})[arm] = Path(path)
    return found


def build_sitting(
    plan: Mapping[str, Any],
    layout: Layout,
    results: Mapping[str, Any],
    sitting_dir: Path,
    keys_dir: Path,
    *,
    encode: Callable[[Path, Path], None] = neutral_encode,
) -> dict[str, Any]:
    test = plan["test"]
    if sitting_dir.exists():
        raise SittingRefused(f"{sitting_dir} exists; a sitting is never rebuilt over its answers")
    made = outputs_by_case(plan, results)
    scope = task_id(test)
    pairs = test in (plan_mod.VAE, plan_mod.LIGHTNING)
    units: list[tuple[str, tuple[str, ...]]] = []
    for case, arms in made.items():
        if pairs and len(arms) == 2:
            units.append((case, tuple(sorted(arms))))
        elif not pairs:
            units += [(case, (arm,)) for arm in arms]
    if not units:
        raise SittingRefused("nothing finished, so there is nothing to rate")
    units.sort(key=lambda unit: _neutral(plan["seed"], scope, "-".join((unit[0], *unit[1]))))
    (sitting_dir / "clips").mkdir(parents=True)
    items, key = [], {}
    for number, (case, arms) in enumerate(units, start=1):
        item_id = f"s{number:02d}"
        if pairs and number % 2:
            arms = arms[::-1]  # each arm is A in half of the pairs
        box = None
        if test == plan_mod.VAE:
            box = crop_box(*(_pixels(made[case][arm]) for arm in sorted(arms)))
        clips = []
        for label, arm in zip("AB", arms, strict=False):
            source = made[case][arm]
            name = f"clips/{item_id}{label}" + (".mp4" if test == plan_mod.ORBIT else ".png")
            if test == plan_mod.ORBIT:
                encode(source, sitting_dir / name)
            elif box is not None:
                panel(_pixels(source), box).save(sitting_dir / name)
            else:
                Image.fromarray(_pixels(source).astype(np.uint8)).save(sitting_dir / name)
            clips.append({"clip_id": label, "label": label, "path": name})
        item: dict[str, Any] = {"item_id": item_id, "clips": clips}
        entry = plan_mod.case_of(plan, case)
        if test == plan_mod.ORBIT:
            (sitting_dir / "sources").mkdir(exist_ok=True)
            item["reference"] = f"sources/{item_id}.png"
            Image.fromarray(
                _pixels(layout.inputs / plan_mod.input_name(entry)).astype(np.uint8)
            ).save(sitting_dir / item["reference"])
            item["context"] = "Asked for: the camera circles around the person, to the left."
        else:
            item["context"] = f"Asked for: {entry['prompt']}"
        items.append(item)
        key[item_id] = {"case": case, "arms": dict(zip("AB", arms, strict=False))}
    spec = {
        "schema": SCHEMA,
        "task_id": scope,
        "title": TITLES[test],
        "kind": "choice" if pairs else "scores",
        "instructions": INSTRUCTIONS[test],
        "created_at": _now(),
        "root": str(sitting_dir.resolve()),
        "criteria": [
            {
                "criterion_id": ident,
                "label": label,
                "type": "enum",
                "required": True,
                "options": [{"value": value, "label": text} for value, text in options],
            }
            for ident, label, options in CRITERIA[test]
        ],
        "items": items,
        "result": {"adapter": "answer_file", "path": f"answers/{scope}.json"},
    }
    validate_spec(spec)
    shown = json.dumps({k: v for k, v in spec.items() if k not in ("root", "task_id", "result")})
    if hit := _FORBIDDEN.search(shown):
        raise SittingRefused(f"the sitting text names an arm: {hit.group(0)!r}")
    keys_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(keys_dir / "key.json", {"task_id": scope, "key": key}, indent=1)
    spec_path = sitting_dir / "rating_set.json"
    atomic_write_json(spec_path, spec, indent=1)
    expected = len(plan["cases"]) * (1 if pairs else len(plan_mod.arms_of(plan)))
    return {"items": len(items), "missing": expected - len(items), "spec": str(spec_path)}


def register_sitting(spec_path: Path, rating_folder: Path | None = None) -> Path:
    if rating_folder is None:
        from src.app.review_gateway_ratings import default_rating_folder

        rating_folder = default_rating_folder()
    return register(spec_path, rating_folder)


# ------------------------------------------------------------------ measuring and scoring


def measure(
    plan: Mapping[str, Any],
    results: Mapping[str, Any],
    *,
    score: Callable[..., dict[str, dict[str, Any]]] = score_pictures,
) -> dict[str, Any]:
    """Per arm, what needs no eye: times, and the pose (control) or the grid pattern (the two pair tests). CPU only."""

    rows = _done(results).values()
    times: dict[str, dict[str, Any]] = {}
    for arm, _strength in plan_mod.arms_of(plan):
        mine = [r for r in rows if r["arm"] == arm]
        times[arm] = {"jobs": len(mine)}
        for field in ("wall_seconds", "sampling_seconds", "loading_seconds"):
            known = [r[field] for r in mine if r.get(field) is not None]
            times[arm][field] = round(statistics.median(known), 1) if known else None
    found: dict[str, Any] = {"times": times}
    made = outputs_by_case(plan, results)
    if plan["test"] == plan_mod.CONTROL:
        pictures = {
            f"{case}:{arm}": path for case, arms in made.items() for arm, path in arms.items()
        }
        references = {
            name: reference_points(plan_mod.case_of(plan, name.split(":")[0])) for name in pictures
        }
        scored = score(pictures, references) if pictures else {}
        found["pose"] = {
            arm: _mean(
                [row["pck"] or 0.0 for name, row in scored.items() if name.endswith(f":{arm}")]
            )
            for arm, _strength in plan_mod.arms_of(plan)
        }
        found["pose_rows"] = scored
    elif plan["test"] != plan_mod.ORBIT:
        arms = sorted({arm for by_arm in made.values() for arm in by_arm})
        found["grid"] = {
            arm: _mean([grid_measure(by_arm[arm]) for by_arm in made.values() if arm in by_arm])
            for arm in arms
        }
    return found


def _mean(values: Sequence[float]) -> float | None:
    return round(sum(values) / len(values), 3) if values else None


def read_answers(
    plan: Mapping[str, Any], sitting_dir: Path, keys_dir: Path
) -> list[dict[str, Any]]:
    """The fully answered items: ``{"case", "arms", values...}``."""

    key = json.loads((keys_dir / "key.json").read_text(encoding="utf-8"))["key"]
    path = sitting_dir / "answers" / f"{task_id(plan['test'])}.json"
    answers = (
        json.loads(path.read_text(encoding="utf-8")).get("answers", []) if path.is_file() else []
    )
    wanted = [ident for ident, _, _ in CRITERIA[plan["test"]]]
    return [
        {**key[answer["item_id"]], **{ident: answer["values"][ident] for ident in wanted}}
        for answer in answers
        if all((answer.get("values") or {}).get(ident) for ident in wanted)
    ]


def score_answers(
    plan: Mapping[str, Any], answers: Sequence[Mapping[str, Any]], measured: Mapping[str, Any]
) -> dict[str, Any]:
    """The tallies and the verdict of the plan's rule. ``passes`` is ``None`` until every item of the plan is answered."""

    test, rule, total = plan["test"], plan["rule"], len(plan["cases"])
    if test in (plan_mod.VAE, plan_mod.LIGHTNING):
        new, old = (
            (plan_mod.FIXED, plan_mod.STOCK)
            if test == plan_mod.VAE
            else (plan_mod.LIGHT8, plan_mod.STEPS20)
        )
        picks = [a["arms"].get(a["better"], "same") for a in answers]
        faults = {
            arm: sum(a["fault"] == "both" or a["arms"].get(a["fault"]) == arm for a in answers)
            for arm in (new, old)
        }
        tally = {arm: picks.count(arm) for arm in (new, old, "same")}
        passes = None
        if len(answers) == total:
            if test == plan_mod.VAE:
                passes = tally[new] >= rule["min_wins"] and tally[old] <= rule["max_losses"]
            else:
                fast = measured["times"][new]["sampling_seconds"]
                slow = measured["times"][old]["sampling_seconds"]
                if fast is not None and slow:
                    passes = (
                        tally[new] + tally["same"] >= rule["min_not_worse"]
                        and faults[new] - faults[old] <= rule["max_extra_faults"]
                        and fast / slow <= rule["max_time_ratio"]
                    )
        return {"answered": len(answers), "better": tally, "faults": faults, "passes": passes}
    by_arm: dict[str, list[Mapping[str, Any]]] = {
        arm: [] for arm, _strength in plan_mod.arms_of(plan)
    }
    for answer in answers:
        by_arm[answer["arms"]["A"]].append(answer)
    complete = all(len(found) == total for found in by_arm.values())
    overall = {arm: _mean([float(a["overall"]) for a in found]) for arm, found in by_arm.items()}
    if test == plan_mod.CONTROL:
        return _control_verdict(plan, overall, measured["pose"], complete, len(answers))
    cells = {
        arm: {
            "circles": sum(a["asked"] == "yes" for a in found),
            "to_the_left": sum(a["direction"] == "left" for a in found),
            "same_person": sum(a["person"] == "yes" for a in found),
            "overall": overall[arm],
        }
        for arm, found in by_arm.items()
    }
    passes = None
    if complete:
        new_cell, old_cell = cells[plan_mod.WITH_ORBIT], cells[plan_mod.PLAIN]
        ahead = new_cell["circles"] > old_cell["circles"] or (
            new_cell["circles"] == old_cell["circles"]
            and new_cell["overall"] >= old_cell["overall"]
        )
        passes = (
            new_cell["circles"] == total
            and new_cell["same_person"] == total
            and ahead
            and old_cell["overall"] - new_cell["overall"] <= rule["max_overall_loss"]
        )
    return {"answered": len(answers), "arms": cells, "passes": passes}


def _control_verdict(
    plan: Mapping[str, Any],
    look: Mapping[str, float | None],
    pose: Mapping[str, float | None],
    complete: bool,
    answered: int,
) -> dict[str, Any]:
    rule = plan["rule"]
    base = look[plan_mod.NO_CONTROL]
    found: dict[str, dict[str, Any]] = {
        plan_mod.NO_CONTROL: {"pose": pose[plan_mod.NO_CONTROL], "look": base}
    }
    near = []
    for arm, _strength in plan_mod.arms_of(plan)[1:]:
        cell: dict[str, Any] = {"pose": pose[arm], "look": look[arm], "passes": None}
        points, score = pose[arm], look[arm]
        if complete and base is not None and points is not None and score is not None:
            loss = round(base - score, 3)
            cell["passes"] = points >= rule["min_pck"] and loss <= rule["max_look_loss"]
            near.append(
                not cell["passes"]
                and points >= round(rule["min_pck"] - rule["near_pck"], 3)
                and loss <= rule["max_look_loss"] + rule["near_look"]
            )
        found[arm] = cell
    verdicts = [cell["passes"] for arm, cell in found.items() if arm != plan_mod.NO_CONTROL]
    return {
        "answered": answered,
        "arms": found,
        "passes": any(verdicts) if complete and None not in verdicts else None,
        "one_more_strength": bool(near) and len(near) == len(verdicts) and all(near),
    }
