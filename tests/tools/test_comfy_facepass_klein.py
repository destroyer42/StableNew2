"""KLEIN-FACE-PASS: the Klein trial of the face pass harness (no engine, GPU or job database)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from tests.tools.test_comfy_facepass_6 import SETTINGS
from tools.qualification.comfy_facepass import __main__ as cli
from tools.qualification.comfy_facepass import klein, sitting
from tools.qualification.comfy_facepass import plan as plan_mod
from tools.qualification.comfy_facepass import run as run_mod

pytestmark = pytest.mark.tool_nightly

CASES = [
    {"id": f"c{n}", "prompt": "a person in a park", "seed": n + 1, "width": 1024, "height": 1024}
    for n in range(5)
]
SECTION = {**SETTINGS, "adetailer_model": "face_yolov8n.pt"}


def _results(tmp_path: Path, plan: dict) -> dict:
    picture = tmp_path / "out.png"
    Image.new("RGB", (8, 8), "red").save(picture)
    return {
        "rows": [
            {
                "job_id": job["job_id"],
                "seconds": 9,
                "output": str(picture),
                "masks": {} if job["arm"] == klein.OFF else {"face": ["m.png"]},
                "preserved": job["arm"] != klein.OFF,
                "facepass": {"redraw_method": plan["arms"].get(job["arm"], [""])[0]},
            }
            for job in klein.jobs(plan)
        ]
    }


def test_every_picture_is_made_once_per_arm_and_no_arm_is_always_first() -> None:
    plan = klein.build_plan(CASES, SECTION)
    ((name, engine, jobs),) = run_mod.blocks(plan)
    assert (name, engine) == ("klein", plan_mod.COMFY)
    arms = [klein.OFF, *klein.ARMS]
    assert len(jobs) == len({job["job_id"] for job in jobs}) == len(CASES) * len(arms)
    assert {job["arm"] for job in jobs[:: len(arms)]} == set(arms)
    plan_mod.require_full(plan)


def test_a_plan_needs_whole_cases() -> None:
    with pytest.raises(plan_mod.PlanRefused, match="seed"):
        klein.build_plan([{**CASES[0], "seed": None}, *CASES[1:]], SECTION)
    with pytest.raises(plan_mod.PlanRefused, match="at least"):
        klein.build_plan(CASES[:2], SECTION)


def test_the_jobs_differ_only_by_the_pass(tmp_path: Path) -> None:
    from src.image_backends.comfy_klein_face_pass import METHOD_KEY
    from src.image_backends.comfy_klein_profile import frozen_klein_comfy_profile

    plan = klein.build_plan(CASES, SECTION)
    made = {
        job["arm"]: run_mod.build_njr(plan, job, tmp_path, job["job_id"])
        for job in klein.jobs(plan)[:5]
    }
    off = made.pop(klein.OFF)
    assert [stage.stage_type for stage in off.stage_chain] == ["txt2img"]
    for arm, njr in made.items():
        assert [stage.stage_type for stage in njr.stage_chain] == ["txt2img", "adetailer"]
        profile = frozen_klein_comfy_profile(njr.to_dict()["backend_options"])
        assert profile is not None and profile.supports_face_pass
        section = klein.job_config(plan, CASES[0], arm)["adetailer"]
        assert (section[METHOD_KEY], section["adetailer_denoise"]) == klein.ARMS[arm]


def test_the_sitting_is_blind_and_scored_per_arm(tmp_path: Path) -> None:
    plan = klein.build_plan(CASES, SECTION)
    results = _results(tmp_path, plan)
    assert klein.collect(plan, results)["passed"]
    folder, key_file = tmp_path / "sitting", tmp_path / "key.json"
    made = klein.build_sitting(plan, results, folder, key_file, "klein-face")
    assert made["items"] == len(CASES) * len(klein.ARMS)
    spec = json.loads((folder / "rating_set.json").read_text(encoding="utf-8"))
    shown = json.dumps(spec["items"]).lower()
    assert not any(arm in shown for arm in klein.ARMS)

    key = json.loads(key_file.read_text(encoding="utf-8"))["key"]
    answers = []
    for item_id, entry in key.items():
        side = next(s for s, arm in entry["engines"].items() if arm != klein.OFF)
        other = "B" if side == "A" else "A"
        better = side if entry["engines"][side] == "masked25" else other
        answers.append({"item_id": item_id, "values": {"better": better, "broken": "none"}})
    (folder / "answers").mkdir()
    (folder / spec["result"]["path"]).write_text(json.dumps({"answers": answers}), encoding="utf-8")
    found = klein.score(plan, sitting.read_answers(folder, key_file), True)
    assert found["proposed"] == "masked25"
    assert found["arms"]["masked15"]["passes"] is False


def test_a_missing_mask_or_job_does_not_pass(tmp_path: Path) -> None:
    plan = klein.build_plan(CASES, SECTION)
    results = _results(tmp_path, plan)
    on = next(row for row in results["rows"] if row["masks"])
    on["masks"] = {}
    assert klein.collect(plan, results)["problems"]
    results["rows"].remove(on)
    assert klein.collect(plan, results)["missing"] == [on["job_id"]]


def test_the_command_makes_the_plan(tmp_path: Path) -> None:
    cases, settings, root = tmp_path / "cases.json", tmp_path / "pass.json", tmp_path / "root"
    cases.write_text(json.dumps(CASES), encoding="utf-8")
    settings.write_text(json.dumps(SECTION), encoding="utf-8")
    args = ["plan", "--root", str(root), "--klein-cases", str(cases), "--settings", str(settings)]
    assert cli.main([*args, "--dry"]) == 0 and not root.exists()
    assert cli.main(args) == 0
    assert klein.is_klein(json.loads((root / "plan.json").read_text(encoding="utf-8")))
    assert cli.main(["run", "--root", str(root), "--dry"]) == 0
