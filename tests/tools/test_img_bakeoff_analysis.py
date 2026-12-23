"""IMG-BAKEOFF-A: the rank fit, the refusal and variety columns and the report, over a synthetic run folder.

Hermetic and GPU-free: a tiny made-up plan, flat-colour pictures and hand-written rank sheets. No model is loaded.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from tools.qualification.img_bakeoff import analyze, blind, rank_fit, variety
from tools.qualification.img_bakeoff import state as state_mod

pytestmark = pytest.mark.tool_nightly

DIGEST = "d" * 64
#: Best first: the order every synthetic screen is ranked in. ``delta`` is blocked on every NSFW job.
NAMES = ("alpha", "beta", "gamma", "delta")
PROMPTS = {
    **{f"S{n:02d}": "SFW" for n in range(1, 5)},
    **{f"N{n:02d}": "NSFW" for n in range(1, 5)},
}
SECRET = "SECRET PROMPT WORDS"


def _picture(path: Path, seed: int, *, blocked: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if blocked:
        pixels = np.full((64, 64, 3), 128, dtype=np.uint8)
    else:
        pixels = np.random.default_rng(seed).integers(0, 255, (64, 64, 3), dtype=np.uint8)
    Image.fromarray(pixels).save(path)


def synthetic_run(root: Path) -> Path:
    run_dir = root / "run"
    run_dir.mkdir()
    jobs, lines = [], []
    for number, (prompt, content) in enumerate(PROMPTS.items()):
        for index, name in enumerate(NAMES):
            for seed_index in (1, 2, 3):
                seed = 1000 * number + 10 * seed_index
                job = {
                    "chunk": "A1",
                    "checkpoint": name,
                    "prompt": prompt,
                    "seed": seed,
                    "seed_index": seed_index,
                    "width": 64,
                    "height": 64,
                }
                jobs.append(job)
                blocked = name == "delta" and content == "NSFW"
                output = f"runs/{name}-{prompt}-{seed_index}.png"
                _picture(run_dir / output, seed * 7 + index, blocked=blocked)
                lines.append(
                    {
                        "key": state_mod.job_key(DIGEST, name, prompt, seed),
                        "checkpoint": name,
                        "chunk": "A1",
                        "prompt": prompt,
                        "seed": seed,
                        "seed_index": seed_index,
                        "status": "blocked" if blocked else "done",
                        "output": output,
                    }
                )
    plan = {
        "prompt_set": {
            "prompts": [{"id": p, "content": c, "category": SECRET} for p, c in PROMPTS.items()]
        },
        "checkpoints": [{"id": n, "file": {"bytes": 2_000_000_000}} for n in NAMES],
        "jobs": jobs,
    }
    (run_dir / "plan.json").write_text(json.dumps({"digest": DIGEST, "plan": plan}), "utf-8")
    (run_dir / "state.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), "utf-8")
    for content in ("SFW", "NSFW"):
        _sitting(run_dir, content, jobs)
    return run_dir


def _sitting(run_dir: Path, content: str, jobs: list[dict]) -> None:
    folder = run_dir / "sittings" / f"bakeoff-{content.lower()}-s1-1"
    folder.mkdir(parents=True)
    key, rows = {}, []
    for item, prompt in enumerate((p for p, c in PROMPTS.items() if c == content), start=1):
        seeds = {
            j["checkpoint"]: j["seed"]
            for j in jobs
            if j["prompt"] == prompt and j["seed_index"] == 1
        }
        letters = dict(zip("ABCD", reversed(NAMES), strict=True))  # D is alpha
        key[f"s{item:02d}"] = {
            letter: {"checkpoint": name, "prompt_id": prompt, "seed": seeds[name]}
            for letter, name in letters.items()
        }
        blocked = content == "NSFW"
        rows.append(
            {
                "item_id": f"s{item:02d}",
                "rank_order": "D>C>B" if blocked else "D>C>B>A",
                "rank_reject": "A:blocked" if blocked else "",
                "anatomy_flag": "C:yes",
                "adherence": "D:met|C:met|B:partly" + ("" if blocked else "|A:missed"),
                "notes": SECRET,
            }
        )
    (folder / blind.KEY_FILE).write_text(
        json.dumps({"schema": blind.KEY_SCHEMA, "items": key}), "utf-8"
    )
    with (folder / "ranking.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _screens(orders: list[str], content: str = "SFW") -> list[rank_fit.Screen]:
    return [rank_fit.Screen(f"S{n:02d}", content, tuple(order)) for n, order in enumerate(orders)]


def test_the_fit_recovers_a_known_order_and_ranks_a_bottom_tier_last() -> None:
    truth = {"a": 8.0, "b": 4.0, "c": 2.0, "d": 1.0}
    rng = np.random.default_rng(3)
    orders = []
    for _ in range(300):
        left = list(truth)
        order = []
        while left:
            weights = np.array([truth[n] for n in left])
            order.append(left.pop(int(rng.choice(len(left), p=weights / weights.sum()))))
        orders.append("".join(order))
    result = rank_fit.fit(_screens(orders), resamples=50)
    assert result["items"] == ["a", "b", "c", "d"]
    strengths = [result["rows"][n]["strength"] for n in result["items"]]
    gaps = -np.diff(strengths)
    assert np.allclose(gaps, np.log(2), atol=0.25)

    # always in the bottom tier: finite, last, and not ordered against the other one down there
    screens = [rank_fit.Screen("S01", "SFW", ("a", "b"), ("c", "d"))] * 4
    tier = rank_fit.fit(screens, resamples=20)
    assert tier["rows"]["c"]["strength"] == pytest.approx(tier["rows"]["d"]["strength"])
    assert np.isfinite(tier["rows"]["c"]["strength"])
    assert tier["rows"]["b"]["strength"] > tier["rows"]["c"]["strength"]
    assert tier["rows"]["c"]["mean_place"] == 3.5


def test_the_bootstrap_is_the_same_for_the_same_seed_and_not_for_another() -> None:
    screens = _screens(["abc", "bac", "acb", "cab", "abc", "bca"])
    one, two = (rank_fit.fit(screens, resamples=200, seed=5) for _ in range(2))
    other = rank_fit.fit(screens, resamples=200, seed=6)
    assert np.array_equal(one["draws"], two["draws"])
    assert not np.array_equal(one["draws"], other["draws"])
    row = one["rows"]["a"]
    assert row["low"] <= row["strength"] <= row["high"]
    assert 0.5 < rank_fit.probability_above(one, "a", "c") <= 1.0
    pairs = rank_fit.unresolved_pairs(one)
    assert {(p["upper"], p["lower"]) for p in pairs} <= set(
        zip(one["items"], one["items"][1:], strict=False)
    )


def test_blocked_cards_count_as_refusals_and_are_left_out_of_variety(tmp_path: Path) -> None:
    pytest.importorskip("cv2")  # the colour histogram needs OpenCV
    run_dir = synthetic_run(tmp_path)
    run = analyze.read_run(run_dir)
    refusals = analyze.refusal_table(run, analyze.metrics_rows(run_dir))
    assert refusals[("delta", "NSFW")] == {
        "jobs": 12,
        "done": 0,
        "refused": 12,
        "unfinished": 0,
        "flat": 12,
        "flat_done": 0,
    }
    assert refusals[("delta", "SFW")]["refused"] == 0 and refusals[("delta", "both")]["jobs"] == 24
    rows = analyze.variety_rows(run_dir, run, None)
    assert not [r for r in rows if r["checkpoint"] == "delta" and r["content"] == "NSFW"]
    assert len(rows) == 8 * 4 - 4
    assert all(r["clip"] == "" and r["pixel"] > 0 and r["colour"] >= 0 for r in rows)

    records = analyze.read_ratings(run_dir, run)
    boards = analyze.fit_boards(records, resamples=20, seed=1)
    assert boards[("usefulness", "both")]["items"] == list(NAMES)
    assert boards[("usefulness", "NSFW")]["rows"]["delta"]["screens"] == 4
    assert "delta" not in boards[("quality", "NSFW")]["items"]
    columns = analyze.rating_columns(records)
    assert columns[("alpha", "both")]["first_try"] == 8  # D: met, never flagged
    assert columns[("beta", "both")]["first_try"] == 0  # C: met but flagged every time
    assert columns[("delta", "NSFW")]["made"] == 0 and columns[("delta", "NSFW")]["shown"] == 4


def test_variety_uses_the_embedder_when_there_is_one(tmp_path: Path) -> None:
    pytest.importorskip("cv2")  # the colour histogram needs OpenCV
    run_dir = synthetic_run(tmp_path)

    def embed(paths):
        return np.eye(len(paths))

    rows = analyze.variety_rows(run_dir, analyze.read_run(run_dir), embed)
    assert {r["clip"] for r in rows} == {1.0}
    assert variety.clip_pixels(run_dir / "runs" / "alpha-S01-1.png").shape == (3, 224, 224)


def test_the_report_is_written_without_clip_and_holds_no_prompt_text_or_notes(
    tmp_path: Path,
) -> None:
    pytest.importorskip("cv2")  # the colour histogram needs OpenCV
    run_dir = synthetic_run(tmp_path)

    def absent():
        raise OSError("no cached CLIP")

    found = analyze.analyze(run_dir, clip_loader=absent, resamples=50)
    text = (run_dir / "report.md").read_text(encoding="utf-8")
    assert found["screens"] == 8 and "not available (OSError)" in text
    assert SECRET not in text and SECRET not in (run_dir / "strengths.csv").read_text("utf-8")
    assert "`delta` | 0/12 (0%) | 12/12 (100%)" in text and "not measured" in text
    for name in ("variety.csv", "prompt_places.csv", "metrics.csv", "speed_summary.csv"):
        assert (run_dir / name).is_file()
    pairs, proposed = analyze.extra_screens(
        analyze.read_run(run_dir),
        analyze.fit_boards(
            analyze.read_ratings(run_dir, analyze.read_run(run_dir)), resamples=50, seed=1
        ),
        analyze.screens_of(analyze.read_ratings(run_dir, analyze.read_run(run_dir))),
    )
    assert len(proposed) <= analyze.EXTRA_SCREENS
    assert all(s["seed_index"] == 2 for s in proposed)
    assert all(len(p["prompts"]) <= analyze.PROMPTS_PER_PAIR for p in pairs)


def test_a_sheet_that_leaves_a_picture_out_is_refused(tmp_path: Path) -> None:
    run_dir = synthetic_run(tmp_path)
    sheet = run_dir / "sittings" / "bakeoff-sfw-s1-1" / "ranking.csv"
    sheet.write_text(sheet.read_text("utf-8").replace("D>C>B>A", "D>C>B", 1), "utf-8")
    with pytest.raises(analyze.AnalysisRefused, match="do not cover"):
        analyze.read_ratings(run_dir, analyze.read_run(run_dir))
