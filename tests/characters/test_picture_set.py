"""CHAR-TRAIN-3B2: what a kept set lacks, what the next pictures are, and the checked training folder."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

from src.characters import coaching, picture_export
from src.characters.dataset.plan import PlanRefused
from src.characters.picture_jobs import EXPRESSIONS, LIGHTS
from src.characters.picture_rows import BATCH, count
from src.characters.picture_set import (
    RATE_CEILING,
    RATE_FLOOR,
    STEERING,
    missing_items,
    next_items,
    picture_set,
    reasons_used,
)
from src.characters.step_runs import StepRefused, StepRun
from tests.characters.test_training_pictures import Bench

SPEC = {"trigger": "chr_a", "class_word": "woman", "traits": ["average build"]}


@pytest.fixture
def bench(tmp_path: Path) -> Bench:
    made = Bench(tmp_path)
    made.pictures.make_plan(made.cid)
    return made


def answered(run: StepRun, kept: int, rejected: int = 0, reason: str = "") -> dict[str, Any]:
    """The run's rows with the plan's first pictures answered."""

    rows = {key: dict(row) for key, row in run.rows.items()}
    for index, key in enumerate(list(rows)[: kept + rejected]):
        keep = index < kept
        rows[key].update(job=f"job-{index}", file="x.png", sha256=f"{index:064x}")
        rows[key].update(verdict="keep" if keep else "reject", reason="" if keep else reason)
    return rows


def lists(bench: Bench) -> Any:
    chosen = bench.run().inputs.settings
    return {
        "outfits": chosen["outfits"],
        "settings": chosen["settings"],
        "lights": LIGHTS,
        "expressions": EXPRESSIONS,
    }


# ------------------------------------------------------------------ the gaps and the number to make


def test_the_gaps_are_the_plans_mix_of_fifty_less_what_is_kept(bench: Bench) -> None:
    assert bench.pictures.set_view(bench.run()) is None  # nothing was made yet
    bench.rate()
    shown = bench.set()
    assert sum(gap["wanted"] for gap in shown["gaps"]) == 50
    assert sum(gap["kept"] for gap in shown["gaps"]) == 25
    assert all(gap["missing"] == gap["wanted"] - gap["kept"] for gap in shown["gaps"])
    assert "25 of 50 kept" in shown["lines"][0]


def test_the_keep_rate_is_the_characters_own_between_a_floor_and_a_ceiling(bench: Bench) -> None:
    run = bench.run()
    plan = run.inputs.plan
    assert picture_set(plan, answered(run, 20)).rate == RATE_CEILING
    assert picture_set(plan, answered(run, 2, 18)).rate == RATE_FLOOR
    half = picture_set(plan, answered(run, 20, 20))
    assert half.rate == 0.5 and half.to_make == 2 * half.missing


def test_exact_copies_count_once(bench: Bench) -> None:
    run = bench.run()
    rows = answered(run, 10)
    for key in list(rows)[:3]:
        rows[key]["sha256"] = "a" * 64
    assert len(picture_set(run.inputs.plan, rows).kept) == 8


def test_a_large_need_is_one_batch_at_a_time_and_says_so(bench: Bench) -> None:
    bench.rate(*["odd_body"] * 15)
    shown = bench.set()
    assert len(shown["missing"]) == BATCH
    assert "You kept 10 of 25 rated pictures (40%)" in shown["missing_text"]
    assert "This makes the first 25" in shown["missing_text"]


# ------------------------------------------------------------------ the press


def near_the_goal(bench: Bench) -> StepRun:
    """45 kept and 5 rejected: the rest fits one batch."""

    bench.rate()
    return bench.rate(*["odd_body"] * 5)


def test_the_missing_pictures_are_queued_once_and_exactly_as_shown(bench: Bench) -> None:
    run = near_the_goal(bench)
    walk = bench.walk()
    shown = [row["id"] for row in bench.set()["missing"]]
    assert walk.next.action_id == coaching.FILL and f"({len(shown)})" in walk.next.label
    first, second = (
        bench.pictures.prepare(bench.cid, run.run_id, shown, "missing") for _ in range(2)
    )
    before = len(bench.jobs)

    bench.pictures.queue(first, bench.submit)
    with pytest.raises(StepRefused, match="already queued"):
        bench.pictures.queue(second, bench.submit)
    bench.open()
    assert bench.set()["missing"] == []
    with pytest.raises(StepRefused):
        bench.pictures.prepare(bench.cid, run.run_id, shown, "missing")

    assert len(bench.jobs) - before == len(shown)
    now = bench.run()
    assert [now.rows[key]["job"] for key in shown] == list(bench.jobs)[before:]


def test_new_pictures_follow_the_plan_when_its_rows_are_used_up(bench: Bench) -> None:
    run = bench.run()
    rows = answered(run, 40, 60, "odd_body")
    items = missing_items(run.inputs.plan, rows, lists(bench), SPEC)
    assert items and items == missing_items(run.inputs.plan, rows, lists(bench), SPEC)
    ids = [item["id"] for item in items]
    assert len(set(ids)) == len(ids) and not set(ids) & set(run.rows)
    seeds = [item["seed"] for item in (*run.inputs.plan["items"], *items)]
    assert len(set(seeds)) == len(seeds)
    now = picture_set(run.inputs.plan, rows)
    lacking = {gap.framing for gap in now.gaps if gap.missing}
    assert {item["framing"] for item in items} == lacking


def test_new_rows_are_taken_back_when_the_queue_refuses(bench: Bench) -> None:
    run = bench.run()
    done = answered(run, 40, 60, "odd_body")
    bench.pictures.runs.change_rows(
        bench.cid, run.step, run.run_id, lambda rows: rows.update(done), start=True
    )
    shown = bench.set()["missing"]
    assert shown

    def refuse(_records: Any) -> None:
        raise RuntimeError("the queue said no")

    batch = bench.pictures.prepare(bench.cid, run.run_id, [row["id"] for row in shown], "missing")
    with pytest.raises(RuntimeError):
        bench.pictures.queue(batch, refuse)
    assert set(bench.run().rows) == set(run.rows) and bench.set()["missing"] == shown
    bench.queue("missing")
    assert len(bench.run().rows) == len(run.rows) + len(shown)
    assert all(bench.run().rows[row["id"]]["item"]["prompt"] for row in shown)


def test_nothing_is_missing_while_a_picture_waits_for_its_answer(bench: Bench) -> None:
    bench.rate()
    bench.queue()
    assert bench.set()["missing"] == []
    bench.finish()
    bench.pictures.sync(bench.cid)
    assert bench.set()["missing"] == []


# ------------------------------------------------------------------ the reject reasons


def test_one_use_of_a_reason_changes_nothing_and_two_are_the_most_that_steer(bench: Bench) -> None:
    run = bench.run()
    assert reasons_used(answered(run, 5, 1, "blurry")) == []
    rows = answered(run, 0, 9, "blurry")
    for key, reason in zip(list(rows), ["bad_hands"] * 4 + ["odd_body"] * 2, strict=False):
        rows[key]["reason"] = reason
    assert [key for key, _uses in reasons_used(rows)] == ["bad_hands", "blurry"]


@pytest.mark.parametrize("reason", sorted(STEERING))
def test_each_reason_changes_the_next_pictures_as_it_says(bench: Bench, reason: str) -> None:
    run = bench.run()
    steer = STEERING[reason]
    planned = {item["id"]: item for item in run.inputs.plan["items"]}
    items = next_items(run.inputs.plan, answered(run, 10, 5, reason), lists(bench), SPEC)
    assert len(items) == BATCH
    for item in items:
        if item["framing"] not in steer.framings:
            assert item == planned[item["id"]]
            continue
        assert item["prompt"].endswith(steer.words)
        assert all(item[key] not in avoided for key, avoided in steer.avoid.items())
        assert item["seed"] == planned[item["id"]]["seed"]
    if steer.fresh:
        used = list(planned.values())[:15]
        uses = Counter(item["setting"] for item in (*used, *items))
        before = Counter(planned[item["id"]]["setting"] for item in (*used, *items))
        # The plan is shuffled by the character's id: a place the made pictures already have more often stays so.
        made = Counter(item["setting"] for item in used)
        assert max(uses.values()) <= max(min(uses.values()) + 1, *made.values())
        assert uses != before


def test_the_screens_say_the_reason_and_the_job_gets_the_words(bench: Bench) -> None:
    bench.rate("blurry", "blurry", "blurry")
    assert any('"Blurry" was the reason 3 times' in line for line in bench.set()["lines"])
    before = len(bench.jobs)
    bench.queue()
    records = [job.record for job in list(bench.jobs.values())[before:]]
    assert all("Sharp focus" in str(record.to_queue_snapshot()) for record in records)


# ------------------------------------------------------------------ the training folder


def test_at_the_goal_the_folder_is_made_and_checked_once_by_itself(bench: Bench) -> None:
    bench.rate()
    run = bench.rate()
    originals = {
        row["file"]: Path(row["file"]).read_bytes() for row in run.rows.values() if row.get("file")
    }
    assert "The set is ready" in bench.set()["lines"][0] and bench.set()["missing"] == []
    assert bench.pictures.needs_sync(run)
    bench.open()
    bench.pictures.sync(bench.cid)

    run = bench.run()
    [entry] = run.exports
    assert (entry["state"], entry["early"], entry["held_out"]) == ("ready", False, 10), entry
    assert not bench.pictures.needs_sync(run) and not bench.set()["export"]
    folder = bench.pictures.export_folder(run)
    assert folder is not None and folder.is_dir()
    manifest = json.loads((folder / "manifest.json").read_text("utf-8"))
    assert (len(manifest["pictures"]), len(manifest["held_out"])) == (50, 10)
    for one in manifest["pictures"]:
        assert {"file", "sha256", "caption", "framing", "seed", "job"} <= set(one)
        row = run.rows[one["id"]]
        assert (one["job"], one["sha256"]) == (row["job"], row["sha256"])
    assert {file: Path(file).read_bytes() for file in originals} == originals
    walk = bench.walk()
    assert walk.steps[4].state == "done"
    assert "40 pictures to train, 10 held out" in bench.set()["exports"][0]["text"]


def test_an_early_folder_warns_is_marked_and_does_not_stop_the_full_one(bench: Bench) -> None:
    bench.rate("odd_body")
    with pytest.raises(StepRefused, match="training folder early"):
        bench.pictures.export(bench.cid, bench.run().run_id)
    bench.rate(*["odd_body"] * 5)  # 44 kept
    shown = bench.set()
    assert shown["export"] and "This is early: 50 are better" in shown["export_text"]
    bench.pictures.export(bench.cid, bench.run().run_id)
    with pytest.raises(StepRefused, match="being made"):
        bench.pictures.export(bench.cid, bench.run().run_id)
    bench.pictures.sync(bench.cid)
    [entry] = bench.run().exports
    assert (entry["state"], entry["early"], len(entry["pictures"])) == ("ready", True, 44)
    assert "early" in bench.set()["exports"][0]["text"]
    first = bench.pictures.export_folder(bench.run())

    bench.rate(act="missing")
    bench.pictures.sync(bench.cid)
    run = bench.run()
    assert [one["early"] for one in run.exports] == [True, False], bench.set()["lines"]
    assert bench.pictures.export_folder(run) != first and first is not None and first.is_dir()


def test_a_stop_in_the_middle_makes_a_new_folder_and_never_writes_over_one(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench.rate()
    bench.rate()

    class Stopped(BaseException):
        pass

    def stop(*_args: Any, **_more: Any) -> None:
        raise Stopped

    monkeypatch.setattr(picture_export, "verify_dataset", stop)
    with pytest.raises(Stopped):
        bench.pictures.sync(bench.cid)
    monkeypatch.undo()
    assert bench.run().exports[0]["state"] == "asked"
    assert "being made" in bench.set()["exports"][0]["text"]
    bench.open()
    assert bench.pictures.needs_sync(bench.run())
    bench.pictures.sync(bench.cid)
    [entry] = bench.run().exports
    assert (entry["state"], entry["folder"]) == ("ready", "export-0001-2")


def test_a_failed_check_names_the_picture_and_leaves_the_folder_not_ready(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench.rate()
    bench.rate()
    good = picture_export.verify_dataset

    def damaged(folder: Path) -> Any:
        next(folder.rglob("*.png")).write_bytes(b"odd_body")
        return good(folder)

    monkeypatch.setattr(picture_export, "verify_dataset", damaged)
    bench.pictures.sync(bench.cid)
    run = bench.run()
    [entry] = run.exports
    assert entry["state"] == "not_ready" and ".png" in entry["problem"]
    assert bench.pictures.export_folder(run) is None
    assert not bench.pictures.needs_sync(run)  # not again and again by itself
    assert bench.set()["export"] and "not ready" in bench.set()["exports"][0]["text"]
    with pytest.raises(PlanRefused):
        good(next(bench.tmp.rglob("export-0001")))


def test_a_missing_file_blocks_and_is_named(bench: Bench) -> None:
    run = near_the_goal(bench)
    key, row = next((k, r) for k, r in run.rows.items() if r.get("verdict") == "keep")
    Path(row["file"]).unlink()
    with pytest.raises(StepRefused, match=key):
        bench.pictures.export(bench.cid, run.run_id)
    assert bench.run().exports == ()


# ------------------------------------------------------------------ the record


def test_the_same_plan_again_starts_without_the_added_pictures(bench: Bench) -> None:
    run = bench.run()
    done = answered(run, 40, 60, "odd_body")
    bench.pictures.runs.change_rows(
        bench.cid, run.step, run.run_id, lambda rows: rows.update(done), start=True
    )
    bench.queue("missing")
    again = bench.pictures.runs.repeat(bench.cid, run.step, run.run_id)
    assert set(again.rows) == {item["id"] for item in run.inputs.plan["items"]}
    assert again.exports == () and count(again.rows).queued == 0


def test_a_run_of_an_older_app_reads_as_one_without_folders(bench: Bench) -> None:
    run = bench.rate()
    record = asdict(run)
    record.pop("exports", None)
    assert StepRun.from_dict(record).exports == ()


def test_the_set_names_no_path_and_no_prompt(bench: Bench) -> None:
    bench.rate("blurry", "blurry")
    bench.rate()
    bench.pictures.sync(bench.cid)
    text = json.dumps(bench.set())
    assert bench.tmp.name not in text and "Photo of" not in text and "chr_a" not in text
