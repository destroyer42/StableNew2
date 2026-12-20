"""LORA-ID-03: the dataset mix, cull order, caption rule and export manifest, with fake scores."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

from tools.qualification.ident_score.score import Face
from tools.qualification.lora_dataset import __main__ as cli
from tools.qualification.lora_dataset.cull import check_thresholds, cull
from tools.qualification.lora_dataset.export import verify_dataset
from tools.qualification.lora_dataset.plan import (
    PlanRefused,
    build_plan,
    caption_for,
    check_caption,
)

THRESHOLDS = {"front": 0.5, "three_quarter": 0.4, "side": 0.3}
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


def _plan(tmp_path: Path, count: int = 20) -> dict[str, Any]:
    Image.new("RGB", (8, 8), (255, 255, 255)).save(tmp_path / "ref.png")
    return build_plan(_spec(count), root=tmp_path, seed=3)


def _record(bucket: str, score: float = 0.8, height: float = 400, faces: int = 1) -> dict[str, Any]:
    flags = [] if faces == 1 else ["no_face" if not faces else "multiple_faces"]
    return {
        "faces": faces,
        "flags": flags,
        "bucket": bucket if faces else None,
        "score": score if faces else None,
        "box": {"x": 0, "y": 0, "w": height, "h": height} if faces else None,
    }


def _good_records(plan: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        item["id"]: _record(item["bucket"], 0.6 + i / 1000) for i, item in enumerate(plan["items"])
    }


@pytest.mark.parametrize("count", [10, 20, 37])
def test_the_plan_doubles_the_count_and_keeps_the_mix(tmp_path: Path, count: int) -> None:
    items = _plan(tmp_path, count)["items"]
    total = len(items)
    assert total == 2 * count
    framing = Counter(item["framing"] for item in items)
    for name, share in (("close_up", 0.2), ("waist_up", 0.5), ("body", 0.3)):
        assert abs(framing[name] - total * share) < 1
    buckets = Counter(item["bucket"] for item in items)
    assert buckets["three_quarter"] >= 0.25 * total and buckets["side"] >= 0.15 * total
    for key in ("clothes", "setting", "light", "expression"):
        assert max(Counter(item[key] for item in items).values()) <= 0.25 * total
    for item in items:
        assert "green eyes" in item["prompt"] and "auburn hair" in item["prompt"]
        assert "slim build" in item["prompt"]
        assert item["reference"]["path"].endswith("ref.png")


def test_captions_follow_the_template_and_refuse_face_words(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    item = plan["items"][0]
    assert caption_for(plan, item, "side") == (
        f"zxq_mara woman, side view, {item['framing_words']}, {item['expression']}, "
        f"{item['clothes']}, {item['setting']}, {item['light']}"
    )
    for bad in ("green eyes", "auburn hair", "slim", "a wide smile with closed mouth"):
        with pytest.raises(PlanRefused):
            check_caption(f"zxq_mara woman, {bad}")
    check_caption("short-sleeved shirt, on the surface of a lake")
    spec = {**_spec(), "expressions": [f"eyes closed {i}" for i in range(5)]}
    with pytest.raises(PlanRefused):
        build_plan(spec, root=tmp_path)


def test_the_spec_is_refused_when_one_value_would_pass_a_quarter(tmp_path: Path) -> None:
    Image.new("RGB", (8, 8)).save(tmp_path / "ref.png")
    for change in ({"lights": ["a", "b", "c"]}, {"class_word": "girl"}, {"references": []}):
        with pytest.raises(PlanRefused):
            build_plan({**_spec(), **change}, root=tmp_path)


def test_there_is_no_built_in_threshold() -> None:
    for missing in (None, {"front": 0.5}):
        with pytest.raises(PlanRefused):
            check_thresholds(missing)


def test_the_cull_applies_its_rules_in_order(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    records = _good_records(plan)
    close = [item["id"] for item in plan["items"] if item["framing"] == "close_up"]
    body = [item["id"] for item in plan["items"] if item["framing"] == "body"]
    records[close[0]] = _record("front", faces=0)
    records[close[1]] = _record("front", faces=2)
    records[close[2]] = _record("front", score=0.45, height=100)
    records[close[3]] = _record("front", height=299)
    records[close[4]] = _record("side", score=0.35)  # over the side threshold, under the front one
    records[body[0]] = _record("front", score=0.7, height=80)
    del records[body[1]]
    dropped = cull(plan, records, THRESHOLDS)["dropped"]
    assert dropped[close[0]] == "no_face"
    assert dropped[close[1]] == "second_face"
    assert dropped[close[2]] == "under_threshold"
    assert dropped[close[3]] == "small_face"
    assert dropped.get(close[4]) != "under_threshold"
    assert dropped.get(body[0]) != "small_face"
    assert dropped[body[1]] == "not_generated"


def test_the_lowest_share_is_taken_inside_each_bucket_then_the_mix_is_balanced(
    tmp_path: Path,
) -> None:
    plan = _plan(tmp_path)
    records = _good_records(plan)
    # Every side picture scores below every front one; only its own worst 15% may go.
    for i, item in enumerate(plan["items"]):
        if item["bucket"] == "side":
            records[item["id"]] = _record("side", 0.31 + i / 1000)
    result = cull(plan, records, THRESHOLDS)
    for bucket in ("front", "three_quarter", "side"):
        ids = [item["id"] for item in plan["items"] if item["bucket"] == bucket]
        lowest = [i for i in ids if result["dropped"].get(i) == "lowest_15_percent"]
        assert len(lowest) == int(len(ids) * 0.15)
    assert result["balance_problems"] == [] and result["shortfall"] == {}
    assert len(result["kept"]) == 20
    buckets = Counter(row["bucket"] for row in result["kept"])
    assert buckets["three_quarter"] >= 5 and buckets["side"] >= 3


def test_a_missing_bucket_is_reported_not_filled_from_another(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    records = {item["id"]: _record("front") for item in plan["items"]}
    result = cull(plan, records, THRESHOLDS)
    assert any(key.endswith("/side") for key in result["shortfall"])
    assert any("side" in problem for problem in result["balance_problems"])
    assert all(row["bucket"] == "front" for row in result["kept"])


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
    assert len(held) == 4 and [p.stem for p in held] == manifest["held_out"]
    assert len(trained) + len(held) == len(manifest["pictures"]) == 20
    assert {p.stem for p in (out / "dataset").glob("*.txt")} == {p.stem for p in trained}
    for picture in trained:
        check_caption(picture.with_suffix(".txt").read_text(encoding="utf-8"))
    assert len(manifest["files"]) == 40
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
