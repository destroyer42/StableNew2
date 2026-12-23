"""MOVE-B2: the ``setup`` command, on a made-up Output folder."""

from __future__ import annotations

import json
import os
import random
from pathlib import Path

import pytest
from PIL import Image

from tools.qualification.bernini_trial.run import Layout
from tools.qualification.wan_move import __main__ as cli
from tools.qualification.wan_move import plan as plan_mod
from tools.qualification.wan_move import run as run_mod
from tools.qualification.wan_move import setup_task
from tools.qualification.wan_move import sitting as sitting_mod

pytestmark = pytest.mark.tool_nightly


def _picture(path: Path, seed: int, size: tuple[int, int] = (640, 448)) -> None:
    rng = random.Random(seed)
    small = Image.new("L", (9, 8))
    small.putdata([rng.randrange(256) for _ in range(72)])
    path.parent.mkdir(parents=True, exist_ok=True)
    small.resize(size, Image.Resampling.BILINEAR).convert("RGB").save(path)


def _library(root: Path) -> Path:
    """Six usable pictures, oldest first, and everything that must be left out."""

    output = root / "output"
    for number in range(6):
        _picture(output / "kept" / f"run{number}" / f"still{number}.png", number)
    _picture(output / "kept" / "run5" / "still5_stage.png", 5)  # the same picture again
    _picture(output / "kept" / "run0" / "small.png", 50, (200, 200))
    _picture(output / "_archive" / "gone.png", 60)
    _picture(output / ".hidden" / "frame.png", 61)
    for when, path in enumerate(sorted((output / "kept").glob("run*/still*.png")), 1_000):
        os.utime(path, (when, when))
    return output


def _run(tmp_path: Path, *extra: str) -> int:
    return cli.main(
        ["setup", "--root", str(tmp_path / "pilot"), "--output", str(tmp_path / "output"), *extra]
    )


def test_the_pool_is_the_newest_different_stills(tmp_path: Path, monkeypatch) -> None:
    _library(tmp_path)
    registered: list[Path] = []
    monkeypatch.setattr(sitting_mod, "register_sitting", registered.append)

    assert _run(tmp_path, "--pool", "5") == 0
    setup = tmp_path / "pilot" / "setup"
    index = json.loads((setup / "index.json").read_text(encoding="utf-8"))
    sources = [entry["source"] for entry in index["items"].values()]
    assert sources == [
        "kept/run5/still5_stage.png",
        "kept/run4/still4.png",
        "kept/run3/still3.png",
        "kept/run2/still2.png",
        "kept/run1/still1.png",
    ]
    spec = json.loads((setup / "rating_set.json").read_text(encoding="utf-8"))
    assert spec["form"] == "setup" and spec["task_id"] == index["task_id"]
    assert [item["reference"] for item in spec["items"]][0] == "sources/p01.png"
    assert (setup / "sources" / "p01.png").is_file()
    assert registered == []  # only --register registers

    assert _run(tmp_path, "--register") == 0
    assert registered == [setup / "rating_set.json"]


def test_setup_refuses_a_bad_pool(tmp_path: Path) -> None:
    _library(tmp_path)
    for pool in ("3", "61"):
        assert _run(tmp_path, "--pool", pool) == 1
    assert not (tmp_path / "pilot" / "setup").exists()
    for number in range(4):
        (tmp_path / "output" / "kept" / f"run{number}" / f"still{number}.png").unlink()
    assert _run(tmp_path) == 1  # fewer than four usable pictures


def _sources(tmp_path: Path) -> list[str]:
    index = json.loads((tmp_path / "pilot" / "setup" / "index.json").read_text(encoding="utf-8"))
    return [entry["source"] for entry in index["items"].values()]


def test_the_pool_leaves_out_video_frame_dumps(tmp_path: Path) -> None:
    output = _library(tmp_path)
    _picture(output / "Reprocess" / "job" / "clip_seg00_0001.png", 70)
    _picture(output / "reprocess" / "job" / "clip_SEG12_0001.png", 71)
    _picture(output / "Reprocess" / "job" / "final.png", 72)
    assert _run(tmp_path, "--pool", "8") == 0
    sources = _sources(tmp_path)
    assert "Reprocess/job/final.png" in sources
    assert not [source for source in sources if "_seg" in source.lower()]


def test_one_run_folder_cannot_fill_the_pool(tmp_path: Path) -> None:
    output = _library(tmp_path)
    for number in range(10):
        _picture(output / "busy" / f"b{number}.png", 100 + number)
        os.utime(output / "busy" / f"b{number}.png", (5_000 + number, 5_000 + number))
    assert _run(tmp_path, "--pool", "8") == 0
    sources = _sources(tmp_path)
    assert len([s for s in sources if s.startswith("busy/")]) == setup_task.MAX_PER_FOLDER
    assert len(sources) == 8


def test_from_limits_the_pool_to_one_subfolder(tmp_path: Path) -> None:
    output = _library(tmp_path)
    for number in range(4):
        _picture(
            output / "pipeline" / "adetailer" / f"run{number % 2}" / f"a{number}.png", 200 + number
        )
    assert _run(tmp_path, "--from", "pipeline/adetailer", "--pool", "4") == 0
    assert all(source.startswith("pipeline/adetailer/") for source in _sources(tmp_path))
    assert len(_sources(tmp_path)) == 4


def test_from_refuses_a_missing_subfolder(tmp_path: Path) -> None:
    _library(tmp_path)
    assert _run(tmp_path, "--from", "pipeline/nowhere") == 1
    assert _run(tmp_path, "--from", "..") == 1
    assert not (tmp_path / "pilot" / "setup").exists()


def _setup(prompt: str) -> dict:
    """What the phone saves for one setup on a 640x448 picture."""

    line = [{"x": 0.3, "y": 0.5}, {"x": 0.6, "y": 0.5}]
    move = {"kind": "move", "spot": {"x": 0.3, "y": 0.5, "radius": 0.12}, "line": line}
    crop = {"x": 0.0, "y": 0.08791, "width": 1.0, "height": 0.82418}
    frame = {"width": 832, "height": 480, "crop": crop}
    return {"prompt": prompt, "paths": {"version": 1, "frame": frame, "paths": [move]}}


def _submitted(tmp_path: Path, used: dict[str, int]) -> Path:
    """The pilot folder after ``setup`` and the PC's write of the submitted answers."""

    _library(tmp_path)
    assert _run(tmp_path, "--pool", "5") == 0
    setup = tmp_path / "pilot" / "setup"
    task_id = json.loads((setup / "index.json").read_text(encoding="utf-8"))["task_id"]
    answers = []
    for number in range(1, 6):
        item_id = f"p{number:02d}"
        count = used.get(item_id, 0)
        value: dict = {"use": False}
        if count:
            value = {"use": True, "setups": [_setup(f"{item_id} drifts {n}") for n in range(count)]}
        answers.append({"item_id": item_id, "clip_id": "", "values": {"setup": value}})
    (setup / "answers").mkdir()
    (setup / "answers" / f"{task_id}.json").write_text(
        json.dumps({"task_id": task_id, "answers": answers}), encoding="utf-8"
    )
    return tmp_path / "pilot"


def test_plan_setup_crosses_every_setup_with_every_arm(tmp_path: Path) -> None:
    root = _submitted(tmp_path, {"p01": 2, "p03": 1, "p04": 1})

    assert cli.main(["plan", "--setup", "--root", str(root)]) == 0
    plan = plan_mod.load_plan(root / "plan.json")
    assert plan["arms"] == ["grid", "single", "a14b"]
    clips = plan_mod.clips_of(plan)
    assert len(clips) == 2 + 3 * 4 + 2 + 1
    assert [c.arm for c in clips[-7:-5]] == ["strength0", "strength0"]  # beside the Wan-Move arms
    seeds = {(c.picture, c.path): c.seed for c in clips if c.arm == "grid"}
    assert all(c.seed == seeds[c.picture, c.path] for c in clips if c.arm in ("single", "a14b"))
    assert plan_mod.repeat_of(plan) == "p01-a-grid"
    assert plan["acceptance"]["grid_follow_of"] == 4
    plan_mod.check_inputs(plan)


def test_the_neutral_arm_and_the_blind_sitting(tmp_path: Path) -> None:
    root = _submitted(tmp_path, {"p01": 1, "p02": 1, "p03": 1, "p04": 1})
    argv = ["plan", "--setup", "--root", str(root), "--neutral-prompt", "natural motion"]
    assert cli.main(argv) == 0
    plan = plan_mod.load_plan(root / "plan.json")
    assert plan["arms"] == ["grid", "grid-neutral", "single", "a14b"]
    by_id = {c.clip_id: c for c in plan_mod.clips_of(plan)}
    neutral, tracks = plan_mod.build_graph(plan, by_id["p01-a-grid-neutral"])
    grid, grid_tracks = plan_mod.build_graph(plan, by_id["p01-a-grid"])
    assert tracks == grid_tracks and neutral != grid
    assert "natural motion" in json.dumps(neutral) and "p01 drifts" not in json.dumps(neutral)

    layout = Layout(root / "run")
    run_mod.prepare_inputs(plan, layout)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"not a video")
    rows = [
        {
            "clip_id": c,
            "status": "completed",
            "path": str(clip),
            "peaks": {"vram_used_mib": 9000},
            "frames_sha256": "a" * 64,
        }
        for c in by_id
    ]
    sitting, keys = layout.root / "sitting", layout.root / "keys"
    built = sitting_mod.build_sitting(
        plan,
        layout,
        {"plan_digest": plan_mod.plan_digest(plan), "rows": rows},
        sitting,
        keys,
        encode=lambda source, target: target.write_bytes(source.read_bytes()),
    )
    assert (built["items"], built["missing"]) == (4 * 4 + 2, 0)
    spec = json.loads((sitting / "rating_set.json").read_text(encoding="utf-8"))
    assert spec["task_id"] == "wan-move-pilot-2" and "neutral" not in json.dumps(spec["items"])

    key = json.loads((keys / "singles_key.json").read_text(encoding="utf-8"))["key"]
    answers = [
        {"item_id": item_id, "values": {"followed": "yes", "looks_right": "partly"}}
        for item_id in key
    ]
    (sitting / "answers").mkdir()
    (sitting / "answers" / "wan-move-pilot-2.json").write_text(
        json.dumps({"answers": answers}), encoding="utf-8"
    )
    counted = sitting_mod.tallies(sitting, keys)
    assert counted["grid-neutral"] == {
        "clips": 4,
        "answered": 4,
        "followed_yes": 4,
        "looks_points": 2.0,
    }
    results = {"plan_digest": plan_mod.plan_digest(plan), "rows": rows}
    assert sitting_mod.precheck(plan, results) == []
    rows[0]["peaks"]["vram_used_mib"] = 11931
    rows[-1]["frames_sha256"] = "b" * 64
    reasons = sitting_mod.precheck(plan, results)
    assert len(reasons) == 2
    assert "11776" in reasons[0] and "frame hashes differ" in reasons[1]
    with pytest.raises(sitting_mod.SittingRefused, match="frame hashes differ"):
        sitting_mod.build_sitting(plan, layout, results, tmp_path / "refused", tmp_path / "newkeys")
    assert not (tmp_path / "refused").exists()


def test_plan_setup_refuses_too_few_setups_and_a_changed_picture(tmp_path: Path, capsys) -> None:
    root = _submitted(tmp_path, {"p01": 2, "p02": 1})
    assert cli.main(["plan", "--setup", "--root", str(root)]) == 1
    assert "there are 3" in capsys.readouterr().out
    _picture(root / "setup" / "sources" / "p01.png", 99)
    assert cli.main(["plan", "--setup", "--root", str(root)]) == 1
    assert "p01" in capsys.readouterr().out
    assert cli.main(["plan", "--root", str(root)]) == 1  # neither --inputs nor --setup
