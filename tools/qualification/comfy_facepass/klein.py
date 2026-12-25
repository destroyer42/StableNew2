"""KLEIN-FACE-PASS: the Klein trial. Each picture is made without the face pass and once per arm, from the same seed.

Every job is a whole job (picture plus pass) on ComfyUI, so the picture before the pass is the same in every arm and a
pair differs only by the pass. The arms compare three denoise values of the ``masked`` redraw and the second-best method,
``reference``, which starts from pure noise.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from tools.qualification.comfy_facepass import plan as plan_mod

TRIAL = "klein"
OFF = "off"
#: arm -> (redraw method, denoise)
ARMS: dict[str, tuple[str, float]] = {
    "masked15": ("masked", 0.15),
    "masked25": ("masked", 0.25),
    "masked35": ("masked", 0.35),
    "reference": ("reference", 1.0),
}
CASE_KEYS = ("id", "prompt", "seed", "width", "height")
MIN_CASES = 4
#: Guesses for one job and for the start of ComfyUI with its first load; the run records the real times.
JOB_SECONDS, START_SECONDS = 25, 150
RULES = {
    "extra_broken_at_most": 0,
    "text": (
        "Every job completes, every mask is redrawn and no pixel outside the authorized region changes. Then, in the "
        "blind sitting, a 'same' is half a point for each side. An arm passes if it has more than half of the points "
        "against 'off' and no more broken pictures than 'off'. The passing arm with the most points is proposed."
    ),
}


def is_klein(plan: Mapping[str, Any]) -> bool:
    return plan.get("trial") == TRIAL


def build_plan(cases: Sequence[Mapping[str, Any]], settings: Mapping[str, Any]) -> dict[str, Any]:
    """``cases``: pictures to make, each with ``CASE_KEYS`` and perhaps ``negative_prompt``."""

    missing = [key for key in plan_mod.REQUIRED_SETTINGS if key not in settings]
    if missing:
        raise plan_mod.PlanRefused("the settings file does not name " + ", ".join(missing))
    for case in cases:
        absent = [key for key in CASE_KEYS if case.get(key) in (None, "")]
        if absent:
            raise plan_mod.PlanRefused(f"case {case.get('id')!r} does not name {', '.join(absent)}")
    if len({case["id"] for case in cases}) != len(cases) or len(cases) < MIN_CASES:
        raise plan_mod.PlanRefused(f"the trial needs at least {MIN_CASES} cases with their own id")
    return {
        "trial": TRIAL,
        "rules": RULES,
        "arms": {name: list(arm) for name, arm in ARMS.items()},
        "settings": dict(settings),
        "cases": [{"negative_prompt": "", **case} for case in cases],
        "unfilled": {},
    }


def jobs(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Picture by picture, all arms after each other; the first arm moves on by one, so no arm is always first."""

    names = [OFF, *plan["arms"]]
    found = []
    for number, case in enumerate(plan["cases"]):
        turn = number % len(names)
        found += [
            {
                "job_id": f"{arm}-{case['id']}",
                "engine": plan_mod.COMFY,
                "kind": "klein",
                "case": case,
                "arm": arm,
            }
            for arm in names[turn:] + names[:turn]
        ]
    return found


def estimate_minutes(plan: Mapping[str, Any]) -> int:
    return round(((len(jobs(plan)) + 1) * JOB_SECONDS + START_SECONDS) / 60)


def job_config(plan: Mapping[str, Any], case: Mapping[str, Any], arm: str) -> dict[str, Any]:
    from src.image_backends.comfy_klein_face_pass import METHOD_KEY
    from src.image_backends.comfy_klein_profile import (
        KLEIN_COMFY_FACE_PASS_PROFILE,
        LATEST_KLEIN_COMFY_PROFILE,
    )
    from src.pipeline.adetailer_localized import stamp_fresh_execution_mode
    from src.pipeline.klein_face_pass import KEY

    on = arm != OFF
    profile = KLEIN_COMFY_FACE_PASS_PROFILE if on else LATEST_KLEIN_COMFY_PROFILE
    config: dict[str, Any] = {
        "model": profile.model_name,
        "seed": case["seed"],
        "backend_options": {
            "image": {"backend_id": profile.backend_id, "model_profile": profile.reference()}
        },
        "pipeline": {"adetailer_enabled": on},
        "txt2img": {
            "model": profile.model_name,
            "seed": case["seed"],
            "width": case["width"],
            "height": case["height"],
            "steps": profile.steps,
            "cfg_scale": profile.cfg_scale,
            "sampler_name": profile.sampler,
            "scheduler": profile.scheduler,
            "negative_prompt": case["negative_prompt"],
            "batch_size": 1,
            "n_iter": 1,
            "enable_hr": False,
            "prompt_optimizer": {"enabled": False},
        },
    }
    if on:
        method, denoise = plan["arms"][arm]
        section = {
            **plan["settings"],
            "seed": case["seed"],
            "adetailer_denoise": denoise,
            "adetailer_hands_denoise": denoise,
            METHOD_KEY: method,
            KEY: True,
        }
        config["adetailer"] = stamp_fresh_execution_mode(section)
    return config


def collect(plan: Mapping[str, Any], results: Mapping[str, Any]) -> dict[str, Any]:
    """The machine checks and the times per arm."""

    rows = {row["job_id"]: row for row in results["rows"]}
    wanted = jobs(plan)
    missing = [job["job_id"] for job in wanted if job["job_id"] not in rows]
    problems, seconds = [], {}
    for job in wanted:
        row = rows.get(job["job_id"])
        if row is None:
            continue
        seconds.setdefault(job["arm"], []).append(row["seconds"])
        if job["arm"] == OFF:
            continue
        if not any(row["masks"].values()):
            problems.append(f"{job['job_id']}: no face or hand was found")
        elif not row["preserved"]:
            problems.append(
                f"{job['job_id']}: the picture outside the masks is not proven unchanged"
            )
        elif (row["facepass"] or {}).get("redraw_method") != plan["arms"][job["arm"]][0]:
            problems.append(f"{job['job_id']}: the record names another redraw method")
    return {
        "missing": missing,
        "problems": problems,
        "median_seconds": {arm: sorted(found)[len(found) // 2] for arm, found in seconds.items()},
        "passed": not missing and not problems,
    }


def build_sitting(
    plan: Mapping[str, Any],
    results: Mapping[str, Any],
    folder: Path,
    key_file: Path,
    task_id: str,
) -> dict[str, Any]:
    """One blind pair per picture and arm: without the pass and with it."""

    from tools.qualification.comfy_facepass.sitting import write_pairs

    made = {row["job_id"]: row["output"] for row in results["rows"]}
    pairs = [
        (
            f"{case['id']}-{arm}",
            {OFF: made[f"{OFF}-{case['id']}"], arm: made[f"{arm}-{case['id']}"]},
        )
        for case in plan["cases"]
        for arm in plan["arms"]
    ]
    return write_pairs(
        pairs,
        plan_mod.plan_digest(plan),
        folder,
        key_file,
        task_id,
        title="The same picture twice",
        instructions="Each pair is one picture in two versions. Look at the faces and hands.",
    )


def score(
    plan: Mapping[str, Any], answers: Sequence[Mapping[str, Any]], machine_passed: bool
) -> dict[str, Any]:
    """Per arm against ``off``; ``passes`` is ``None`` until every pair of the arm is answered."""

    arms = {}
    for arm in plan["arms"]:
        found = [a for a in answers if arm in a["engines"].values()]
        points = broken = broken_off = 0.0
        for answer in found:
            side = next(s for s, name in answer["engines"].items() if name == arm)
            points += {"same": 0.5, side: 1.0}.get(answer["better"], 0.0)
            broken += answer["broken"] in (side, "both")
            broken_off += answer["broken"] in ("both", "B" if side == "A" else "A")
        passes = None
        if len(found) == len(plan["cases"]):
            passes = (
                machine_passed
                and points > len(found) / 2
                and broken - broken_off <= plan["rules"]["extra_broken_at_most"]
            )
        arms[arm] = {
            "answered": len(found),
            "points": points,
            "broken": int(broken),
            "broken_off": int(broken_off),
            "passes": passes,
        }
    passing = [arm for arm, found in arms.items() if found["passes"]]
    return {
        "arms": arms,
        "machine_checks_passed": machine_passed,
        "proposed": max(passing, key=lambda arm: arms[arm]["points"], default=None),
    }


def read_cases(path: Path) -> list[dict[str, Any]]:
    found = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(found, list) or not all(isinstance(case, dict) for case in found):
        raise plan_mod.PlanRefused(f"{path} is not a list of cases")
    return found


__all__ = [
    "ARMS",
    "OFF",
    "RULES",
    "build_plan",
    "build_sitting",
    "collect",
    "estimate_minutes",
    "is_klein",
    "job_config",
    "jobs",
    "read_cases",
    "score",
]
