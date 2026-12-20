"""The character data set: mix, held-out pictures, caption rule, cull order and side views, with fake scores."""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.characters.dataset.cull import check_thresholds, cull
from src.characters.dataset.export import held_out_ids
from src.characters.dataset.plan import (
    BODY_OUTFITS,
    FRAMING_SHARE,
    PlanRefused,
    build_plan,
    caption_for,
    check_caption,
    keep_count,
)

THRESHOLDS = {"front": 0.5, "three_quarter": 0.4, "side": None}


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
        item["id"]: _record(item["bucket"], 0.6 + (i * 37 % 101) / 1000)
        for i, item in enumerate(plan["items"])
    }


@pytest.mark.parametrize("count", [10, 20, 40, 47])
def test_the_plan_doubles_training_plus_held_out_and_keeps_the_mix(
    tmp_path: Path, count: int
) -> None:
    plan = _plan(tmp_path, count)
    items = plan["items"]
    total = len(items)
    assert plan["count"] == count and plan["held_out"] == 10 and total == 2 * (count + 10)
    assert plan["framing_share"] == {"close_up": 0.2, "waist_up": 0.35, "body": 0.45}
    framing = Counter(item["framing"] for item in items)
    for name, share in plan["framing_share"].items():
        assert abs(framing[name] - total * share) < 1
    buckets = Counter(item["bucket"] for item in items)
    assert buckets["three_quarter"] >= 0.25 * total and buckets["side"] >= 0.15 * total
    for key in ("clothes", "setting", "light", "expression"):
        assert max(Counter(item[key] for item in items).values()) <= 0.25 * total
    for item in items:
        assert (item["clothes"] in BODY_OUTFITS) == (item["framing"] == "body")
        assert "green eyes" in item["prompt"] and "auburn hair" in item["prompt"]
        assert "slim build" in item["prompt"]
        assert item["reference"]["path"].endswith("ref.png")


def test_the_body_preset_is_fitted_opaque_sportswear_and_passes_the_word_check() -> None:
    for outfit in BODY_OUTFITS:
        assert "fitted thin opaque" in outfit and check_caption(outfit) == outfit


def test_a_spec_may_choose_its_own_body_outfits(tmp_path: Path) -> None:
    _plan(tmp_path)
    own = [f"wearing own outfit {i}" for i in range(4)]
    items = build_plan({**_spec(), "body_outfits": own}, root=tmp_path)["items"]
    assert {item["clothes"] for item in items if item["framing"] == "body"} == set(own)


def test_forty_training_and_ten_held_out_are_kept_of_a_hundred(tmp_path: Path) -> None:
    plan = _plan(tmp_path, 40)
    result = cull(plan, _good_records(plan), THRESHOLDS)
    assert len(plan["items"]) == 100 and keep_count(plan) == 50 == len(result["kept"])
    assert result["balance_problems"] == [] and result["shortfall"] == {}
    framing = Counter(row["framing"] for row in result["kept"])
    assert framing["close_up"] == 10 and framing["body"] in (22, 23)
    held = held_out_ids(result["kept"], plan["held_out"], plan["seed"])
    trained = {row["id"] for row in result["kept"]} - set(held)
    assert len(held) == 10 and len(trained) == 40


def test_a_plan_without_saved_shares_keeps_the_mix_it_was_made_with(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patched:
        old = {"close_up": 0.20, "waist_up": 0.50, "body": 0.30}
        for framing, share in old.items():
            patched.setitem(FRAMING_SHARE, framing, share)
        plan = _plan(tmp_path, 40)
    del plan["framing_share"], plan["held_out"]
    result = cull(plan, _good_records(plan), THRESHOLDS)
    assert keep_count(plan) == 40 == len(result["kept"])
    framing = Counter(row["framing"] for row in result["kept"])
    assert framing == {"close_up": 8, "waist_up": 20, "body": 12}
    assert result["balance_problems"] == []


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


def test_there_is_no_built_in_threshold_and_no_cut_on_side_views() -> None:
    for missing in (None, {"front": 0.5}, {"side": None}):
        with pytest.raises(PlanRefused):
            check_thresholds(missing)
    assert check_thresholds(0.5) == {"front": 0.5, "three_quarter": 0.5, "side": None}
    assert check_thresholds({"front": 0.5, "three_quarter": 0.4}) == THRESHOLDS
    with pytest.raises(PlanRefused):
        check_thresholds({**THRESHOLDS, "side": 0.3})


def test_side_views_pass_unsorted_whatever_they_score(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    records = _good_records(plan)
    side = [item["id"] for item in plan["items"] if item["bucket"] == "side"]
    for i, name in enumerate(side):
        records[name] = _record("side", -0.5 + i / 100)
    result = cull(plan, records, THRESHOLDS)
    reasons = {result["dropped"].get(name) for name in side}
    assert reasons <= {None, "surplus", "value_over_25_percent"}
    assert result["unsorted"] == sorted(side)
    kept = [row for row in result["kept"] if row["bucket"] == "side"]
    # The lowest scorers, which come first by id, are kept: the score did not order them.
    assert kept and side[0] in {row["id"] for row in kept}
    assert all(row["unsorted"] for row in kept)
    assert not any("unsorted" in row for row in result["kept"] if row["bucket"] != "side")


def test_the_cull_applies_its_rules_in_order(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    records = _good_records(plan)
    close = [item["id"] for item in plan["items"] if item["framing"] == "close_up"]
    body = [item["id"] for item in plan["items"] if item["framing"] == "body"]
    records[close[0]] = _record("front", faces=0)
    records[close[1]] = _record("front", faces=2)
    records[close[2]] = _record("front", score=0.45, height=100)
    records[close[3]] = _record("front", height=299)
    records[close[4]] = _record("side", score=0.05)  # far under the front cut; side has none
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
    # Every side picture scores below every front one; none of them may go for that.
    for i, item in enumerate(plan["items"]):
        if item["bucket"] == "side":
            records[item["id"]] = _record("side", 0.31 + i / 1000)
    result = cull(plan, records, THRESHOLDS)
    for bucket in ("front", "three_quarter", "side"):
        share = 0 if bucket == "side" else 0.15
        ids = [item["id"] for item in plan["items"] if item["bucket"] == bucket]
        lowest = [i for i in ids if result["dropped"].get(i) == "lowest_15_percent"]
        assert len(lowest) == int(len(ids) * share)
    assert result["balance_problems"] == [] and result["shortfall"] == {}
    assert len(result["kept"]) == 30
    buckets = Counter(row["bucket"] for row in result["kept"])
    assert buckets["three_quarter"] >= 8 and buckets["side"] >= 5


def test_a_missing_bucket_is_reported_not_filled_from_another(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    records = {item["id"]: _record("front") for item in plan["items"]}
    result = cull(plan, records, THRESHOLDS)
    assert any(key.endswith("/side") for key in result["shortfall"])
    assert any("side" in problem for problem in result["balance_problems"])
    assert all(row["bucket"] == "front" for row in result["kept"])


def test_the_app_code_never_imports_from_tools() -> None:
    folder = Path(__file__).resolve().parents[2] / "src" / "characters"
    for path in folder.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith("tools"), path
            elif isinstance(node, ast.Import):
                assert not any(alias.name.startswith("tools") for alias in node.names), path
