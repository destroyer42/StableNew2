"""MOVE-B2: the ``setup`` command, on a made-up Output folder."""

from __future__ import annotations

import json
import os
import random
from pathlib import Path

from PIL import Image

from tools.qualification.wan_move import __main__ as cli
from tools.qualification.wan_move import sitting as sitting_mod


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
        _picture(output / "kept" / f"still{number}.png", number)
    _picture(output / "kept" / "still5_stage.png", 5)  # the same picture again
    _picture(output / "kept" / "small.png", 50, (200, 200))
    _picture(output / "_archive" / "gone.png", 60)
    _picture(output / ".hidden" / "frame.png", 61)
    for when, path in enumerate(sorted((output / "kept").glob("still*.png")), 1_000):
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
        "kept/still5_stage.png",
        "kept/still4.png",
        "kept/still3.png",
        "kept/still2.png",
        "kept/still1.png",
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
        (tmp_path / "output" / "kept" / f"still{number}.png").unlink()
    assert _run(tmp_path) == 1  # fewer than four usable pictures
