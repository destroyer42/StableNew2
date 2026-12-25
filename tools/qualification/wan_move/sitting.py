"""The one blind To Rate sitting, the reading of its answers, and the report.

Registration is the app's own path (``register_rating_task``); the neutral encode and names are BERNINI-TRIAL's. Each item
shows the start picture with the asked path drawn on it, then one clip; which arm made it is only in the keys folder.
"""

from __future__ import annotations

# Rating-set rules: this builder gives no prompt or on-purpose note; its instructions say which movement was asked for.
# A new set from it adds both (and any input pictures) as tools/review_gateway_rating.py asks.
import json
import math
import re
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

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
from tools.qualification.wan_move import plan as plan_mod
from tools.review_gateway_rating import _now

TASK_ID = "wan-move-pilot"
TITLE = "Movement pilot"
INSTRUCTIONS = (
    "The picture shows the path that was asked for (yellow circle = what should move, arrow = where). "
    "Watch the clip and answer both questions."
)
QUESTIONS = {"followed": "Followed the path", "looks_right": "Looks right"}
#: Arms rated: the three compared, and the strength-0 control, which should not follow.
RATED_ARMS = (*plan_mod.COMPARED_ARMS, plan_mod.ARM_STILL)
_FORBIDDEN = re.compile(
    r"(?<![a-z])(grid|single|a14b|wan2|strength|point|neutral)(?![a-z])", re.IGNORECASE
)
_POINTS = {"yes": 1.0, "partly": 0.5, "no": 0.0}


def draw_path(picture: Image.Image, document: Mapping[str, Any]) -> Image.Image:
    """A copy of the picture with each path's spot circled and its line drawn with an arrow head."""

    out = picture.convert("RGB").copy()
    pen = ImageDraw.Draw(out)
    width, height = out.size
    short = min(width, height)
    stroke = max(3, short // 120)
    for path in document["paths"]:
        spot = path["spot"]
        cx, cy = spot["x"] * width, spot["y"] * height
        radius = spot.get("radius", 0.12) * short
        pen.ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius), outline="yellow", width=stroke
        )
        points = [(p["x"] * width, p["y"] * height) for p in path.get("line", ())]
        if len(points) < 2:
            continue
        pen.line(points, fill="yellow", width=stroke, joint="curve")
        (x0, y0), (x1, y1) = points[-2], points[-1]
        length = max(((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5, 1.0)
        ux, uy = (x1 - x0) / length, (y1 - y0) / length
        size = stroke * 5
        pen.polygon(
            [
                (x1 + ux * size, y1 + uy * size),
                (x1 - uy * size * 0.6, y1 + ux * size * 0.6),
                (x1 + uy * size * 0.6, y1 - ux * size * 0.6),
            ],
            fill="yellow",
        )
    return out


def _completed(results: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {r["clip_id"]: r for r in results["rows"] if r["status"] == "completed"}


def precheck(plan: Mapping[str, Any], results: Mapping[str, Any]) -> list[str]:
    """Reasons this run cannot answer its question, known before any human ratings."""

    reasons = []
    if results.get("plan_digest") != plan_mod.plan_digest(plan):
        reasons.append("results do not match the plan digest")
    rows = results["rows"]
    done = _completed(results)
    missing = [c["clip_id"] for c in plan["clips"] if c["clip_id"] not in done]
    if missing:
        reasons.append("planned clips not completed: " + ", ".join(missing))
    if any(r.get("error_class") == "device_lost" or r["status"] == "crashed" for r in rows):
        reasons.append("no_gpu_fault failed: a GPU fault or crash was recorded")
    limit = plan["acceptance"]["peak_vram_below_mib"]
    for row in rows:
        peak = row.get("peaks", {}).get("vram_used_mib")
        if not isinstance(peak, (int, float)) or not math.isfinite(peak) or peak <= 0:
            reasons.append(f"{row['clip_id']}: peak VRAM is unknown")
        elif peak >= limit:
            reasons.append(f"{row['clip_id']}: peak VRAM {peak} MiB must be below {limit} MiB")
    repeat, original = done.get("control-repeat", {}), done.get(plan_mod.repeat_of(plan), {})
    hashes = (repeat.get("frames_sha256"), original.get("frames_sha256"))
    if not all(hashes):
        reasons.append("same_seed_repeats unknown: original or repeat frame hash is missing")
    elif hashes[0] != hashes[1]:
        reasons.append("same_seed_repeats failed: original and repeat frame hashes differ")
    arms = plan.get("arms", plan_mod.COMPARED_ARMS)
    compared = {
        arm: sorted(
            (c.picture, c.path, c.seed, c.frames) for c in plan_mod.clips_of(plan) if c.arm == arm
        )
        for arm in arms
    }
    if not compared or any(v != compared.get(plan_mod.ARM_GRID) for v in compared.values()):
        reasons.append("compared arms differ in picture/path coverage, seed or frame count")
    return reasons


def build_sitting(
    plan: Mapping[str, Any],
    layout: Layout,
    results: Mapping[str, Any],
    sitting_dir: Path,
    keys_dir: Path,
    *,
    encode: Callable[[Path, Path], None] | None = None,
) -> dict[str, Any]:
    if reasons := precheck(plan, results):
        raise SittingRefused("; ".join(reasons))
    encode = encode or neutral_encode
    seed = int(plan["seed"])
    if sitting_dir.exists():
        raise SittingRefused(f"{sitting_dir} exists; a sitting is never rebuilt over its answers")
    done = _completed(results)
    task_id, title = plan.get("task_id", TASK_ID), plan.get("title", TITLE)
    arms = (*plan.get("arms", plan_mod.COMPARED_ARMS), plan_mod.ARM_STILL)
    wanted = [c for c in plan_mod.clips_of(plan) if c.arm in arms]
    units = [c for c in wanted if c.clip_id in done]
    if not units:
        raise SittingRefused("no clip finished, so there is nothing to rate")
    units.sort(key=lambda c: _neutral(seed, task_id, c.clip_id))
    (sitting_dir / "clips").mkdir(parents=True)
    (sitting_dir / "sources").mkdir()
    items, key = [], {}
    for number, clip in enumerate(units, start=1):
        item_id = f"s{number:02d}"
        encode(Path(done[clip.clip_id]["path"]), sitting_dir / "clips" / f"{item_id}.mp4")
        entry = plan_mod.picture_of(plan, clip.picture)
        with Image.open(layout.inputs / plan_mod.prepared_name(entry)) as picture:
            draw_path(picture, plan_mod.path_of(plan, clip)["document"]).save(
                sitting_dir / "sources" / f"{item_id}.png"
            )
        items.append(
            {
                "item_id": item_id,
                "reference": f"sources/{item_id}.png",
                "clips": [{"clip_id": "A", "label": "A", "path": f"clips/{item_id}.mp4"}],
            }
        )
        key[item_id] = {"clip_id": clip.clip_id, "arm": clip.arm}
    keys_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        keys_dir / "singles_key.json",
        {"task_id": task_id, "arms": list(arms), "key": key},
        indent=1,
    )
    spec = {
        "schema": SCHEMA,
        "task_id": task_id,
        "title": title,
        "kind": "scores",
        "instructions": INSTRUCTIONS,
        "created_at": _now(),
        "root": str(sitting_dir.resolve()),
        "criteria": [
            {
                "criterion_id": criterion_id,
                "label": label,
                "type": "enum",
                "required": True,
                "options": [{"value": v, "label": text} for v, text in YES_PARTLY_NO],
            }
            for criterion_id, label in QUESTIONS.items()
        ],
        "items": items,
        "result": {"adapter": "answer_file", "path": f"answers/{task_id}.json"},
    }
    validate_spec(spec)
    shown = json.dumps({k: v for k, v in spec.items() if k != "root"})
    if hit := _FORBIDDEN.search(shown):
        raise SittingRefused(f"the sitting text names an arm: {hit.group(0)!r}")
    spec_path = sitting_dir / "rating_set.json"
    spec_path.write_text(json.dumps(spec, indent=1), encoding="utf-8")
    return {"items": len(items), "missing": len(wanted) - len(units), "spec": str(spec_path)}


def register_sitting(spec_path: Path, rating_folder: Path | None = None) -> Path:
    if rating_folder is None:
        from src.app.review_gateway_ratings import default_rating_folder

        rating_folder = default_rating_folder()
    return register(spec_path, rating_folder)


def clear_copy(sitting_dir: Path) -> None:
    """Remove a half-built sitting (only one that never got its spec, so it holds no answers)."""

    if sitting_dir.is_dir() and not (sitting_dir / "rating_set.json").exists():
        shutil.rmtree(sitting_dir)


# ------------------------------------------------------------------ reading and reporting


def tallies(sitting_dir: Path, keys_dir: Path) -> dict[str, dict[str, Any]]:
    """Per arm: how many were answered, ``yes`` to followed, and the looks-right points."""

    key_file = keys_dir / "singles_key.json"
    if not key_file.is_file():
        return {}
    keys = json.loads(key_file.read_text(encoding="utf-8"))
    answers_file = sitting_dir / "answers" / f"{keys.get('task_id', TASK_ID)}.json"
    if not answers_file.is_file():
        return {}
    key = keys["key"]
    out = {
        arm: {"clips": 0, "answered": 0, "followed_yes": 0, "looks_points": 0.0}
        for arm in keys.get("arms", RATED_ARMS)
    }
    for entry in key.values():
        out[entry["arm"]]["clips"] += 1
    for answer in json.loads(answers_file.read_text(encoding="utf-8")).get("answers", []):
        values = answer.get("values", {})
        if not all(values.get(q) in _POINTS for q in QUESTIONS):
            continue
        arm = out[key[answer["item_id"]]["arm"]]
        arm["answered"] += 1
        arm["followed_yes"] += values["followed"] == "yes"
        arm["looks_points"] += _POINTS[values["looks_right"]]
    return out


def verdict(
    plan: Mapping[str, Any], results: Mapping[str, Any], counted: Mapping[str, Any]
) -> dict[str, Any]:
    """Each acceptance line as ``True``, ``False`` or ``None`` (not yet known)."""

    rules = plan["acceptance"]
    rows = results["rows"]
    faults = [
        r["clip_id"]
        for r in rows
        if r.get("error_class") == "device_lost" or r["status"] == "crashed"
    ]
    peaks = [r.get("peaks", {}).get("vram_used_mib") for r in rows]
    known_peaks = [p for p in peaks if isinstance(p, (int, float)) and math.isfinite(p) and p > 0]
    peak = max(known_peaks, default=0)
    done = _completed(results)
    all_ran = all(c["clip_id"] in done for c in plan["clips"])
    repeat, original = done.get("control-repeat"), done.get(plan_mod.repeat_of(plan))
    grid, a14b = counted.get(plan_mod.ARM_GRID), counted.get(plan_mod.ARM_A14B)
    of = rules["grid_follow_of"]
    follows = looks = None
    if grid and grid["answered"] == of:
        follows = grid["followed_yes"] >= rules["grid_follow_yes_at_least"]
        if a14b and a14b["answered"] == of:
            looks = (
                a14b["looks_points"] - grid["looks_points"]
                <= rules["looks_right_points_below_a14b_at_most"]
            )
    return {
        "no_gpu_fault": False if faults else (True if all_ran else None),
        "peak_vram_mib": peak,
        "peak_vram_ok": (
            False
            if peak >= rules["peak_vram_below_mib"]
            else (True if all_ran and known_peaks and len(known_peaks) == len(rows) else None)
        ),
        "grid_follows_the_path": follows,
        "looks_right_near_a14b": looks,
        "same_seed_repeats": (
            repeat["frames_sha256"] == original["frames_sha256"]
            if repeat and original and repeat.get("frames_sha256") and original.get("frames_sha256")
            else None
        ),
        "arms": dict(counted),
    }


def write_report(
    plan: Mapping[str, Any], results: Mapping[str, Any], counted: Mapping[str, Any], folder: Path
) -> Path:
    """``report.md`` plus copies of the plan and results in the report folder."""

    folder.mkdir(parents=True, exist_ok=True)
    atomic_write_json(folder / "plan.json", dict(plan), indent=1)
    atomic_write_json(folder / "results.json", dict(results), indent=1)
    found = verdict(plan, results, counted)
    reasons = precheck(plan, results)
    lines = [
        f"# {plan.get('title', 'Wan-Move pilot (MOVE-B)')}",
        "",
        f"Plan digest `{plan_mod.plan_digest(plan)}`. Workflows: "
        + ", ".join(f"{k} {v}" for k, v in plan["workflows"].items())
        + ".",
        "",
        "## Pre-registration precheck",
        "",
        "HOLD: sitting must not be registered."
        if reasons
        else "PASS: pre-rating checks passed; human ratings determine remaining acceptance.",
        *[f"- {reason}" for reason in reasons],
        "",
        "## Acceptance (proposed)",
        "",
        "Rules: " + json.dumps(plan["acceptance"]),
        "",
        *[f"- {name}: {json.dumps(value)}" for name, value in found.items()],
        "",
        "## Clips",
        "",
        "| clip | status | frames | seconds | warm | peak VRAM MiB | low free RAM GB | error |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in results["rows"]:
        peaks = row.get("peaks", {})
        error = row.get("error", "").replace("|", "/").replace("\n", " ")[:160]
        lines.append(
            f"| {row['clip_id']} | {row['status']} | {row.get('frames')} | {row.get('wall_seconds')} | "
            f"{'yes' if row.get('warm') else 'no'} | {peaks.get('vram_used_mib')} | "
            f"{peaks.get('ram_available_min_gb')} | {error} |"
        )
    target = folder / "report.md"
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target
