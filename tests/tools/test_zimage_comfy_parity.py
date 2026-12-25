"""COMFY-ZIMAGE-LEG comparison tool: the same twelve jobs on both engines, a gated run, seconds and peak memory."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from src.image_backends.exact_model_profile import validate_profile_njr
from tools.qualification.zimage_comfy import __main__ as cli
from tools.qualification.zimage_comfy import study

pytestmark = pytest.mark.tool_nightly


def test_both_arms_ask_for_the_same_twelve_pictures(tmp_path: Path) -> None:
    forge = study.build_records(study.FORGE, tmp_path)
    comfy = study.build_records(study.COMFY, tmp_path)
    assert len(forge) == len(comfy) == 12
    for f, c in zip(forge, comfy, strict=True):
        validate_profile_njr(f)
        validate_profile_njr(c)
        assert f.backend_options["image"]["backend_id"] == "forge_webui"
        assert c.backend_options["image"]["backend_id"] == "comfyui"
        assert f.positive_prompt == c.positive_prompt and f.seed == c.seed
        (fs,), (cs,) = f.stage_chain, c.stage_chain
        assert (fs.steps, fs.cfg_scale) == (cs.steps, cs.cfg_scale) == (9, 1.0)
        assert fs.sampler_name.lower() == cs.sampler_name.lower() == "euler"
        assert fs.scheduler.lower() == cs.scheduler.lower() == "beta"
    assert sum("<lora:" in record.positive_prompt for record in comfy) == 2


def test_a_run_needs_the_printed_digest(tmp_path: Path, capsys: Any) -> None:
    called: list[Any] = []

    def executor(*args: Any) -> list[dict]:
        called.append(args)
        return [{"status": "completed"}] * 12

    run = ["run", "--root", str(tmp_path), "--arm", "comfy"]
    assert cli.main(run, executor=executor) == 0
    digest = json.loads(capsys.readouterr().out)["plan_sha256"]
    assert cli.main([*run, "--approved-plan-sha256", "0" * 64], executor=executor) == 1
    assert not called
    assert cli.main([*run, "--approved-plan-sha256", digest], executor=executor) == 0
    assert len(called) == 1


def test_the_report_leaves_the_first_job_out_of_the_median(tmp_path: Path) -> None:
    for arm, seconds in ((study.FORGE, 10.0), (study.COMFY, 8.0)):
        folder = study.phase_dir(tmp_path, arm)
        folder.mkdir(parents=True)
        rows = [
            {
                "entry_id": entry.entry_id,
                "status": "completed",
                "wall_seconds": 99.0 if index == 0 else seconds,
                "vram_peak_mib": 9000 + index,
                "path": "x.png",
            }
            for index, entry in enumerate(study.ENTRIES)
        ]
        (folder / "results.json").write_text(json.dumps({"jobs": rows}), encoding="utf-8")
    facts = cli.report(tmp_path)
    assert facts["summary"]["forge"] == {
        "completed": 12,
        "median_seconds_without_first": 10.0,
        "vram_peak_mib": 9011,
    }
    assert facts["summary"]["comfy"]["median_seconds_without_first"] == 8.0
    assert len(facts["pairs"]) == 12
