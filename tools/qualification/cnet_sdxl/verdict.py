"""Unblind the answers and apply the pass rule of the design, per control (Canny, Depth).

Pass (per control): weight 0.9 is rated "yes" on at least ``PASS_YES_MIN`` of the references and its mean quality is no more
than ``PASS_QUALITY_DROP`` below the no-ControlNet arm's. Weight 0.5 is reported, not judged. If the no-ControlNet arm is
"yes" on more than ``BASELINE_YES_MAX`` references the prompts are too weak and the control is inconclusive.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tools.qualification.cnet_sdxl import plan as plan_mod
from tools.qualification.cnet_sdxl import sittings


def read_rows(workspace: Any) -> tuple[list[dict[str, Any]], list[str]]:
    """``(answered rows with their key, sittings still without answers)``."""

    rows: list[dict[str, Any]] = []
    waiting: list[str] = []
    for task_id in sittings.task_ids(workspace):
        key = json.loads((workspace.root / "sittings" / f"{task_id}.key.json").read_text("utf-8"))
        answers = workspace.root / "answers" / f"{task_id}.json"
        if not answers.is_file():
            waiting.append(task_id)
            continue
        for answer in json.loads(answers.read_text("utf-8"))["answers"]:
            item = key["items"].get(answer["item_id"])
            if item is None:
                continue
            values = answer["values"]
            rows.append({**item, "layout": values.get("layout"), "quality": values.get("quality")})
    return rows, waiting


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


def judge(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The per-control table and the verdict (``pass``, ``fail``, ``inconclusive`` or ``incomplete``)."""

    references = len(plan_mod.REFERENCES)
    controls: dict[str, Any] = {}
    for control in plan_mod.CONTROLS:
        arms: dict[str, Any] = {}
        for arm in plan_mod.ARMS:
            picked = [r for r in rows if r["control"] == control and r["arm"] == arm]
            qualities = [float(r["quality"]) for r in picked if r.get("quality")]
            arms[arm] = {
                "rated": len(picked),
                "yes": sum(r["layout"] == "yes" for r in picked),
                "partly": sum(r["layout"] == "partly" for r in picked),
                "no": sum(r["layout"] == "no" for r in picked),
                "mean_quality": _mean(qualities),
            }
        base, strong = arms["A0"], arms["A9"]
        if base["rated"] < references or strong["rated"] < references:
            verdict, why = (
                "incomplete",
                "not every reference of the no-ControlNet and 0.9 arms is rated",
            )
        elif base["yes"] > plan_mod.BASELINE_YES_MAX:
            verdict, why = (
                "inconclusive",
                f"the no-ControlNet arm keeps the layout on {base['yes']} of {references}: the prompts are too weak",
            )
        else:
            drop = (
                (base["mean_quality"] or 0.0) - (strong["mean_quality"] or 0.0)
                if base["mean_quality"] is not None and strong["mean_quality"] is not None
                else None
            )
            layout_ok = strong["yes"] >= plan_mod.PASS_YES_MIN
            quality_ok = drop is not None and drop <= plan_mod.PASS_QUALITY_DROP
            verdict = "pass" if layout_ok and quality_ok else "fail"
            why = (
                f"0.9 keeps the layout on {strong['yes']} of {references} "
                f"(needs {plan_mod.PASS_YES_MIN}); quality {strong['mean_quality']} against {base['mean_quality']} "
                f"(may drop {plan_mod.PASS_QUALITY_DROP})"
            )
        controls[control] = {"arms": arms, "verdict": verdict, "why": why}
    return {"controls": controls}


def report(result: dict[str, Any], waiting: list[str]) -> list[str]:
    lines = []
    if waiting:
        lines.append(f"waiting for answers: {', '.join(waiting)}")
    for control, body in result["controls"].items():
        lines.append(f"{control}: {body['verdict'].upper()} - {body['why']}")
        for arm, stats in body["arms"].items():
            lines.append(
                f"  {arm} (weight {plan_mod.ARMS[arm]}): layout yes {stats['yes']} / partly {stats['partly']} / "
                f"no {stats['no']} of {stats['rated']}, mean quality {stats['mean_quality']}"
            )
    return lines


def write(workspace: Any, result: dict[str, Any], waiting: list[str]) -> Path:
    from src.utils.atomic_io import atomic_write_json

    path = workspace.root / "verdict.json"
    atomic_write_json(path, {**result, "waiting": waiting}, indent=1)
    return path
