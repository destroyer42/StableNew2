"""Unblind the answers and build the result table: per model x strength, the owner's ratings next to the automatic pose score.

Pass rule (per model, judged at its best strength): the pose is rated "yes" on at least ``PASS_YES_SHARE`` of the rated maps and the
mean quality is no more than ``PASS_QUALITY_DROP`` below the no-ControlNet arm's. Other strengths are reported, not judged.
If the no-ControlNet arm is "yes" on more than ``BASELINE_YES_SHARE`` of the maps the prompts say too much about the pose and
the study is inconclusive. The automatic score (``pck``: share of skeleton points within 10% of the figure's height) is shown
for the first and second seed and never changes the verdict.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from tools.qualification.cnet_pose import plan as plan_mod
from tools.qualification.cnet_pose import score as score_mod
from tools.qualification.cnet_pose import sittings

PASS_YES_SHARE = 0.7
PASS_QUALITY_DROP = 1.0
BASELINE_YES_SHARE = 0.3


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
            rows.append(
                {**item, "pose": values.get(sittings.POSE), "quality": values.get(sittings.QUALITY)}
            )
    return rows, waiting


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) if values else None


def table(
    collected: dict[str, Any], scores: dict[str, Any], rated: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """``{arm: stats}`` over all real jobs: completed, failed, seconds, automatic score, ratings."""

    by_arm: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for job in collected["jobs"]:
        if not job["warmup"]:
            by_arm[job["arm"]].append(job)
    out: dict[str, dict[str, Any]] = {}
    for arm, jobs in by_arm.items():
        done = [j for j in jobs if j.get("picture")]
        seconds = [j["wall_seconds"] for j in done if j.get("wall_seconds")]
        scored = {
            index: [
                scores["rows"][j["job_id"]]
                for j in done
                if j["seed_index"] == index and j["job_id"] in scores["rows"]
            ]
            for index in (0, 1)
        }
        picked = [r for r in rated if r["arm"] == arm]
        qualities = [float(r["quality"]) for r in picked if r.get("quality")]
        out[arm] = {
            "model": jobs[0].get("model"),
            "strength": jobs[0].get("strength"),
            "jobs": len(jobs),
            "completed": len(done),
            "failed": len(jobs) - len(done),
            "mean_seconds": _mean(seconds),
            "score_seed1": score_mod.summarize(scored[0]),
            "score_seed2": score_mod.summarize(scored[1]),
            "rated": len(picked),
            "yes": sum(r["pose"] == "yes" for r in picked),
            "partly": sum(r["pose"] == "partly" for r in picked),
            "no": sum(r["pose"] == "no" for r in picked),
            "mean_quality": _mean(qualities),
        }
    return out


def judge(arms: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The per-model verdict from a ``table``: ``pass``, ``fail``, ``inconclusive`` or ``incomplete``."""

    control = arms.get(plan_mod.CONTROL_ARM)
    models = sorted({a["model"] for a in arms.values() if a["model"]})
    verdicts: dict[str, Any] = {}
    for model in models:
        mine = {k: v for k, v in arms.items() if v["model"] == model}
        if control is None or not control["rated"] or not any(v["rated"] for v in mine.values()):
            verdicts[model] = {"verdict": "incomplete", "why": "the arms are not rated yet"}
            continue
        if control["yes"] > BASELINE_YES_SHARE * control["rated"]:
            verdicts[model] = {
                "verdict": "inconclusive",
                "why": f"the no-ControlNet arm takes the pose on {control['yes']} of {control['rated']}: the prompts say too much",
            }
            continue
        best_arm, best = max(
            mine.items(),
            key=lambda kv: (
                kv[1]["yes"] / kv[1]["rated"] if kv[1]["rated"] else -1,
                kv[1]["mean_quality"] or 0,
            ),
        )
        drop = (
            (control["mean_quality"] or 0.0) - (best["mean_quality"] or 0.0)
            if control["mean_quality"] is not None and best["mean_quality"] is not None
            else None
        )
        pose_ok = best["rated"] > 0 and best["yes"] / best["rated"] >= PASS_YES_SHARE
        quality_ok = drop is not None and drop <= PASS_QUALITY_DROP
        verdicts[model] = {
            "verdict": "pass" if pose_ok and quality_ok else "fail",
            "best_arm": best_arm,
            "why": (
                f"best strength {best['strength']}: pose yes on {best['yes']} of {best['rated']} "
                f"(needs {PASS_YES_SHARE:.0%}); quality {best['mean_quality']} against {control['mean_quality']} "
                f"(may drop {PASS_QUALITY_DROP})"
            ),
        }
    return verdicts


def report(
    arms: dict[str, dict[str, Any]], verdicts: dict[str, Any], waiting: list[str]
) -> list[str]:
    lines = []
    if waiting:
        lines.append(f"waiting for answers: {', '.join(waiting)}")
    for model, body in verdicts.items():
        lines.append(f"{model}: {body['verdict'].upper()} - {body['why']}")
    for arm, a in arms.items():
        s1, s2 = a["score_seed1"], a["score_seed2"]
        lines.append(
            f"  {arm:<22} done {a['completed']}/{a['jobs']}  {a['mean_seconds']} s  "
            f"pck seed1 {s1['mean_pck']} seed2 {s2['mean_pck']}  rated yes/partly/no {a['yes']}/{a['partly']}/{a['no']}  "
            f"quality {a['mean_quality']}"
        )
    return lines


def write(
    workspace: Any, arms: dict[str, Any], verdicts: dict[str, Any], waiting: list[str]
) -> Path:
    from src.utils.atomic_io import atomic_write_json

    path = workspace.root / "verdict.json"
    atomic_write_json(path, {"arms": arms, "verdicts": verdicts, "waiting": waiting}, indent=1)
    return path
