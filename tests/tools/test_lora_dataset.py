"""LORA-ID-03: the command over ``src/characters/dataset``, from spec to verified export, with fake scores."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

from src.characters.dataset.export import verify_dataset
from src.characters.dataset.plan import PlanRefused, build_plan, check_caption
from tools.qualification.ident_score.score import Face
from tools.qualification.lora_dataset import __main__ as cli

pytestmark = pytest.mark.tool_nightly

YAWS = {"front": 0.0, "three_quarter": 35.0, "side": 70.0}


def _spec(count: int = 20) -> dict[str, Any]:
    return {
        "trigger": "zxq_mara",
        "class_word": "woman",
        "count": count,
        "references": ["ref.png"],
        "traits": {
            "eye_colour": "green",
            "hair_colour": "auburn",
            "hair_length": "shoulder-length",
            "build": "slim",
        },
        "outfits": [f"wearing outfit {i}" for i in range(6)],
        "settings": [f"in place {i}" for i in range(7)],
        "lights": [f"light {i}" for i in range(5)],
        "expressions": [f"mood {i}" for i in range(5)],
    }


def _run_cli(tmp_path: Path) -> tuple[Path, Path]:
    """plan, fake pictures and cull through the CLI; each picture's red value is its index."""
    Image.new("RGB", (8, 8), (255, 255, 255)).save(tmp_path / "ref.png")
    (tmp_path / "spec.json").write_text(json.dumps(_spec()), encoding="utf-8")
    plan_file, pictures = tmp_path / "plan.json", tmp_path / "pictures"
    assert cli.main(["plan", "--spec", str(tmp_path / "spec.json"), "--out", str(plan_file)]) == 0
    plan = json.loads(plan_file.read_text(encoding="utf-8"))
    pictures.mkdir()
    for index, item in enumerate(plan["items"]):
        Image.new("RGB", (8, 8), (index, 0, 0)).save(pictures / f"{item['id']}.png")

    def detector(image: np.ndarray) -> list[Face]:
        rgb = image[0, 0].tolist()
        if max(rgb) == 255 and min(rgb) == 255:
            return [Face((0, 0, 400, 400), np.array([1.0, 0.0]), 0.0, 0.0)]
        item = plan["items"][max(rgb)]
        vector = np.array([1.0, 0.001 * max(rgb)])
        return [Face((0, 0, 400, 400), vector, YAWS[item["bucket"]], 0.0)]

    arguments = ["cull", "--plan", str(plan_file), "--pictures", str(pictures)]
    arguments += ["--threshold", "0.5", "--out", str(tmp_path / "cull.json")]
    assert cli.main(arguments, detector=detector) == 0
    return plan_file, pictures


def _export(tmp_path: Path, plan_file: Path, pictures: Path, out: str) -> int:
    arguments = ["export", "--plan", str(plan_file), "--cull", str(tmp_path / "cull.json")]
    return cli.main([*arguments, "--pictures", str(pictures), "--out", str(tmp_path / out)])


def test_export_writes_pictures_captions_manifest_and_held_out(tmp_path: Path) -> None:
    plan_file, pictures = _run_cli(tmp_path)
    assert _export(tmp_path, plan_file, pictures, "set") == 0
    out = tmp_path / "set"
    manifest = verify_dataset(out)
    trained = sorted((out / "dataset").glob("*.png"))
    held = sorted((out / "held_out").glob("*.png"))
    assert len(held) == 10 and [p.stem for p in held] == manifest["held_out"]
    assert len(trained) + len(held) == len(manifest["pictures"]) == 30
    assert {p.stem for p in (out / "dataset").glob("*.txt")} == {p.stem for p in trained}
    for picture in trained:
        check_caption(picture.with_suffix(".txt").read_text(encoding="utf-8"))
    assert len(manifest["files"]) == 60 and len(trained) == 20
    assert (
        len({row["bucket"] for row in manifest["pictures"] if row["id"] in manifest["held_out"]})
        == 3
    )
    assert _export(tmp_path, plan_file, pictures, "set") == 2  # never into a used folder

    trained[0].with_suffix(".txt").write_text("changed", encoding="utf-8")
    with pytest.raises(PlanRefused):
        verify_dataset(out)


def test_export_refuses_a_picture_changed_after_scoring(tmp_path: Path) -> None:
    plan_file, pictures = _run_cli(tmp_path)
    kept = json.loads((tmp_path / "cull.json").read_text(encoding="utf-8"))["kept"]
    Image.new("RGB", (8, 8), (0, 9, 9)).save(pictures / f"{kept[0]['id']}.png")
    assert _export(tmp_path, plan_file, pictures, "set") == 2
    assert not (tmp_path / "set").exists()


def test_the_command_and_the_app_make_the_same_plan(tmp_path: Path) -> None:
    plan_file, _ = _run_cli(tmp_path)
    spec = json.loads((tmp_path / "spec.json").read_text(encoding="utf-8"))
    assert json.loads(plan_file.read_text(encoding="utf-8")) == build_plan(spec, root=tmp_path)


def test_the_command_takes_no_cut_for_a_bucket_and_refuses_a_side_number() -> None:
    assert cli.parse_cuts(["front=0.5", "three_quarter=0.4", "side=none"]) == {
        "front": 0.5,
        "three_quarter": 0.4,
        "side": None,
    }
    assert cli.parse_cuts(["0.5", "side=none"])["front"] == 0.5
    with pytest.raises(ValueError):
        cli.parse_cuts(["left=none"])
