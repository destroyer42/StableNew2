"""The machine checks of section 9 and one for black redraws; all but the report of time and memory must hold before the sitting."""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from src.image_backends.comfy_face_pass import turned_black
from tools.qualification.comfy_facepass import plan as plan_mod
from tools.qualification.comfy_facepass.run import blocks

_PASS_KEYS = {"face": "adetailer", "hands": "adetailer_hands"}
_LORA_ENDINGS = (".safetensors", ".ckpt", ".pt")
# Owner, 2026-12-24, after the first run: a barely detected hand is left out of the mask count, and 22 pictures of 24
# with the same count are enough. The frozen plan still says 23.
WEAK_HAND_MARGIN = 0.05
SAME_COUNT_NEEDED = 22


def passes_of(results: Mapping[str, Any]) -> dict[tuple[str, str], Mapping[str, Any]]:
    """``{(case, engine): row}`` of the completed passes."""

    return {(r["case"], r["engine"]): r for r in results["rows"] if r["kind"] == "pass"}


def check_complete(plan: Mapping[str, Any], results: Mapping[str, Any]) -> list[str]:
    done = {r["job_id"]: r for r in results["rows"] if r["status"] == "completed"}
    problems = []
    for _name, _engine, jobs in blocks(plan):
        for job in jobs:
            row = done.get(job["job_id"])
            if row is None:
                problems.append(f"{job['job_id']} did not complete")
            elif job["kind"] == "whole" and row["comfy_starts"] != 1:
                problems.append(f"{job['job_id']}: ComfyUI started {row['comfy_starts']} times")
    return problems


def _mask(path: str) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("L")) > 0


def overlap(first: np.ndarray, second: np.ndarray) -> float:
    if first.shape != second.shape:
        return 0.0
    union = int((first | second).sum())
    return int((first & second).sum()) / union if union else 1.0


def weak_hands(plan: Mapping[str, Any], results: Mapping[str, Any]) -> dict[str, dict[int, float]]:
    """``{case: {mask index: score}}``: hands ComfyUI barely found and Forge did not.

    Only ComfyUI records scores, so an extra hand on Forge's side always counts as a difference.
    """

    rows, found = passes_of(results), {}
    line = float(plan["settings"].get("adetailer_hands_confidence", 0.25)) + WEAK_HAND_MARGIN
    for case in plan["cases"]:
        forge, comfy = (rows.get((case["id"], e)) for e in (plan_mod.FORGE, plan_mod.COMFY))
        if forge is None or comfy is None:
            continue
        masks = comfy["masks"].get("hands", [])
        passes = (comfy.get("facepass") or {}).get("passes", [])
        kept = [b for p in passes if p["label"] == "hands" for b in p["boxes"] if b["kept"]]
        if len(kept) != len(masks):
            continue
        weak = {i: float(b["score"]) for i, b in enumerate(kept) if b.get("score", 1.0) < line}
        theirs = [_mask(p) for p in forge["masks"].get("hands", [])] if weak else []
        alone = {
            i: score
            for i, score in weak.items()
            if all(overlap(_mask(masks[i]), m) < plan["rules"]["mask_overlap"] for m in theirs)
        }
        if alone:
            found[case["id"]] = alone
    return found


def check_masks(plan: Mapping[str, Any], results: Mapping[str, Any]) -> list[str]:
    """The same number of masks on at least 22 of 24; there, every mask has a partner overlapping at least 0.95."""

    rows, weak = passes_of(results), weak_hands(plan, results)
    agree, problems = 0, []
    for case in plan["cases"]:
        forge, comfy = (rows.get((case["id"], e)) for e in (plan_mod.FORGE, plan_mod.COMFY))
        if forge is None or comfy is None:
            continue
        labels = set(forge["masks"]) | set(comfy["masks"])
        skip = weak.get(case["id"], {})
        mine_of = {
            k: [
                p
                for i, p in enumerate(comfy["masks"].get(k, []))
                if not (k == "hands" and i in skip)
            ]
            for k in labels
        }
        counts = {k: (len(forge["masks"].get(k, [])), len(mine_of[k])) for k in labels}
        if any(a != b for a, b in counts.values()):
            continue
        agree += 1
        for label in sorted(labels):
            left = [_mask(p) for p in mine_of[label]]
            for number, path in enumerate(forge["masks"].get(label, []), start=1):
                mine = _mask(path)
                scores = [overlap(mine, other) for other in left]
                best = int(np.argmax(scores))
                if scores[best] < plan["rules"]["mask_overlap"]:
                    problems.append(
                        f"{case['id']}: {label} mask {number} overlaps {scores[best]:.3f}"
                    )
                left.pop(best)
    need = min(SAME_COUNT_NEEDED, plan["rules"]["masks_same_count_of_24"])
    if agree < need:
        problems.append(
            f"the same number of masks on {agree} of {len(plan['cases'])}, {need} needed"
        )
    return problems


def check_outside(plan: Mapping[str, Any], results: Mapping[str, Any]) -> list[str]:
    """The product proves this before publishing; a pass without that proof on record fails."""

    return [
        f"{r['job_id']}: no proof that pixels outside the masks are unchanged"
        for r in results["rows"]
        if not r["preserved"]
    ]


def check_black(plan: Mapping[str, Any], results: Mapping[str, Any]) -> list[str]:
    """No mask may turn black: a failed (NaN) redraw is saved as black pixels."""

    before, problems = {c["id"]: c["path"] for c in plan["cases"]}, []
    for row in results["rows"]:
        if (
            row["kind"] != "pass"
        ):  # a whole job makes its own picture, so there is no "before" to compare
            continue
        with Image.open(before[row["case"]]) as first, Image.open(row["output"]) as second:
            old, new = first.convert("RGB"), second.convert("RGB")
        for label, paths in row["masks"].items():
            for number, path in enumerate(paths, start=1):
                with Image.open(path) as mask:
                    if turned_black(old, new, mask):
                        problems.append(f"{row['job_id']}: {label} mask {number} turned black")
    return problems


def _expected_start(steps: int, denoise: float) -> int:
    """Forge's rule, written out here so it is not the product checking itself."""

    return max(0, steps - int(min(denoise, 0.999) * steps) - 1)


def _expected_size(box: Sequence[float], args: Mapping[str, Any], prefix: str) -> list[int]:
    names = (
        ("ad_use_inpaint_width_height", "ad_inpaint_width", "ad_inpaint_height")
        if prefix == "adetailer"
        else (
            "ad_hands_use_inpaint_width_height",
            "ad_hands_inpaint_width",
            "ad_hands_inpaint_height",
        )
    )
    if args.get(names[0]):
        return [int(args.get(names[1], 512)), int(args.get(names[2], 512))]
    aspect = (box[2] - box[0]) / (box[3] - box[1])
    width = math.sqrt(1024 * 1024 * aspect)
    return [round(width / 64) * 64, round(width / aspect / 64) * 64]


def _expected_loras(case: Mapping[str, Any], settings: Mapping[str, Any], label: str) -> list[Any]:
    own = str(settings.get(f"{_PASS_KEYS[label]}_prompt") or "")
    # A blank face prompt is the picture's own; the hand pass has a tagless default of its own.
    if not own.strip():
        own = case["prompt"] if label == "face" or f"{_PASS_KEYS[label]}_prompt" in settings else ""
    tags = plan_mod.lora_tags(own.replace("[PROMPT]", case["prompt"]))
    if label == "face" and case["lora_rule"]:
        tags += [t for t in plan_mod.lora_tags(case["prompt"]) if t not in tags]
    return sorted((name.casefold(), weight) for name, weight in dict.fromkeys(tags))


def _lora_name(requested: str) -> str:
    """The name without a file ending; a dot inside it, as in ``name-2.1``, stays."""

    name = Path(requested).name.casefold()
    return next((name[: -len(e)] for e in _LORA_ENDINGS if name.endswith(e)), name)


def check_recorded(plan: Mapping[str, Any], results: Mapping[str, Any]) -> list[str]:
    """ComfyUI's recorded start step, redraw size and LoRA list against what the settings ask for."""

    settings, problems = plan["settings"], []
    cases = {c["id"]: c for c in plan["cases"]}
    for row in results["rows"]:
        if row["engine"] != plan_mod.COMFY:
            continue
        record = row.get("facepass")
        if not record:
            problems.append(f"{row['job_id']}: ComfyUI recorded no face pass")
            continue
        for found in record["passes"]:
            label, where = found["label"], f"{row['job_id']} {found['label']}"
            prefix = _PASS_KEYS[label]
            start = _expected_start(
                int(settings[f"{prefix}_steps"]), float(settings[f"{prefix}_denoise"])
            )
            sizes = [
                _expected_size(b["box"], settings, prefix) for b in found["boxes"] if b["kept"]
            ]
            for mask in found["masks"]:
                if mask["start_step"] != start:
                    problems.append(f"{where}: start step {mask['start_step']}, asked {start}")
                if mask["redraw_size"] not in sizes:
                    problems.append(f"{where}: redraw size {mask['redraw_size']}, asked {sizes}")
            # A whole job makes its own picture, but from the same prompt, so the same LoRAs are asked for.
            wanted = _expected_loras(cases[row["case"]], settings, label)
            got = sorted(
                (_lora_name(item["requested"]), float(item["weight"])) for item in found["loras"]
            )
            if found["masks"] and got != wanted:
                problems.append(f"{where}: LoRAs {got}, asked {wanted}")
    return problems


def time_and_memory(results: Mapping[str, Any]) -> dict[str, Any]:
    """Reported per engine; they decide nothing."""

    found = {}
    for engine in (plan_mod.FORGE, plan_mod.COMFY):
        rows = [r for r in passes_of(results).values() if r["engine"] == engine]
        peaks = [r["peaks"] for r in rows]
        found[engine] = {
            "passes": len(rows),
            "median_seconds": statistics.median(r["seconds"] for r in rows) if rows else None,
            "peaks": {
                key: max(p[key] for p in peaks)
                for key in (peaks[0] if peaks else {})
                if "peak" in key and all(isinstance(p.get(key), int | float) for p in peaks)
            },
        }
    return found


def collect(plan: Mapping[str, Any], results: Mapping[str, Any]) -> dict[str, Any]:
    checks = {
        "1_all_complete": check_complete(plan, results),
        "2_masks": check_masks(plan, results),
        "3_outside_unchanged": check_outside(plan, results),
        "4_recorded_values": check_recorded(plan, results),
        "6_not_black": check_black(plan, results),
    }
    return {
        "passed": not any(checks.values()),
        "checks": checks,
        "hands_left_out": weak_hands(plan, results),
        "5_time_and_memory": time_and_memory(results),
    }


__all__ = [
    "check_black",
    "check_complete",
    "check_masks",
    "check_outside",
    "check_recorded",
    "collect",
    "overlap",
    "weak_hands",
]
