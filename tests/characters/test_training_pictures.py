"""CHAR-TRAIN-3B1: the picture plan, its batches, the sitting in To Rate and the answers, with a pretend job history."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.characters import coaching
from src.characters.coaching import walkthrough
from src.characters.picture_rows import count, state_of
from src.characters.step_runs import StepRefused, StepRun
from src.characters.training_pictures import STEP, TrainingPictures
from src.generation_profiles.characters import CharacterShelf
from src.generation_profiles.store import GenerationProfileStore
from src.video.video_eval_rating_task import apply_answers

READY: dict[str, Any] = {
    "trigger": "chr_a",
    "class_word": "woman",
    "build_phrase": "average build",
    "confirmed_adult": True,
    "confirmed_ai_generated": True,
}


class Bench:
    """One character, and a job history that does what the test says."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.jobs: dict[str, Any] = {}
        self.calls = 0
        picture = tmp_path / "reference.png"
        Image.new("RGB", (900, 1600), (90, 60, 30)).save(picture)
        self.shelf = CharacterShelf(GenerationProfileStore(tmp_path / "store"))
        self.cid = self.shelf.create("Character A", pictures=[picture], **READY).character_id
        self.ratings = tmp_path / "rating"
        self.ratings.mkdir()
        self.open()

    def open(self) -> None:
        """As after a restart: nothing is kept in memory."""

        self.pictures = TrainingPictures(
            self.shelf,
            entries=lambda ids: {i: self.jobs[i] for i in ids if i in self.jobs},
            rating_folder=self.ratings,
            output_dir=str(self.tmp / "output"),
        )

    def submit(self, records: Any) -> None:
        self.calls += 1
        for record in records:
            self.jobs[record.job_id] = SimpleNamespace(
                status="queued", result=None, error_message=None, record=record
            )

    def run(self) -> StepRun:
        run = self.pictures.newest(self.cid)
        assert run is not None
        return run

    def due(self, group: str = "next") -> list[str]:
        return [row["id"] for row in self.pictures.view(self.run())[group]]

    def queue(self, act: str = "queue") -> StepRun:
        if act == "missing":
            rows = [row["id"] for row in self.set()["missing"]]
        else:
            rows = self.due("failed" if act == "retry" else "next")
        batch = self.pictures.prepare(self.cid, self.run().run_id, rows, act)
        return self.pictures.queue(batch, self.submit)

    def set(self) -> dict[str, Any]:
        shown = self.pictures.set_view(self.run())
        assert shown is not None
        return shown

    def finish(self, *failed: int) -> None:
        waiting = [(key, job) for key, job in self.jobs.items() if job.status == "queued"]
        for index, (key, job) in enumerate(waiting):
            if index in failed:
                job.status, job.error_message = "failed", "Out of memory in C:/private/place.py"
                continue
            path = self.tmp / f"{key}.png"
            Image.new("RGB", (8, 8), (list(self.jobs).index(key), 0, 0)).save(path)
            job.status, job.result = "completed", {"output_paths": [str(path)]}

    def rate(self, *reasons: str, act: str = "queue") -> StepRun:
        """Queue a batch, let it end and answer it: the first ones are rejected for ``reasons``, the rest kept."""

        self.queue(act)
        self.finish()
        run = self.pictures.sync(self.cid)
        assert run is not None
        [task] = self.pictures.open_tasks(run)
        ids = [item["item_id"] for item in self.pictures.sitting(run, task).items]
        given = dict.fromkeys(ids, ("keep", ""))
        given.update({key: ("reject", why) for key, why in zip(ids, reasons, strict=False)})
        self.pictures.answer(self.cid, task, given)
        return self.run()

    def walk(self) -> coaching.Walk:
        character = self.shelf.latest(self.cid)
        assert character is not None
        views = self.pictures.runs.overview(character, self.pictures.lookup)
        return walkthrough(self.shelf, character, views)


@pytest.fixture
def bench(tmp_path: Path) -> Bench:
    return Bench(tmp_path)


def test_the_default_plan_is_a_hundred_pictures_and_queues_nothing(bench: Bench) -> None:
    assert bench.walk().next.action_id == coaching.ANGLES  # step 3 comes first (CTW-3)
    run = bench.pictures.make_plan(bench.cid)

    view = bench.pictures.view(run)
    assert [line["planned"] for line in view["table"]] == [20, 35, 45]
    assert view["editable"] and len(view["next"]) == 25 and not bench.jobs
    assert "there are no approved angles" in " ".join(view["lines"])
    assert {row["tool"] for row in run.rows.values()} == {"klein_edit"}
    assert run.inputs.seeds and all(item.sha256 for item in run.inputs.files)
    walk = bench.walk()
    assert (walk.current, walk.next.label) == (4, "Make the next 25")


def test_a_batch_holds_about_the_plans_mix(bench: Bench) -> None:
    run = bench.pictures.make_plan(bench.cid)
    items = {item["id"]: item for item in run.inputs.plan["items"]}
    framings = [items[key]["framing"] for key in bench.due()]
    assert 4 <= framings.count("close_up") <= 6
    assert 7 <= framings.count("waist_up") <= 10


def test_lists_can_be_edited_and_rows_switched_off_before_the_first_batch(bench: Bench) -> None:
    first = bench.pictures.make_plan(bench.cid)
    outfits = ["wearing a blue shirt", "wearing a red coat", "wearing a green sweater"]
    run = bench.pictures.make_plan(bench.cid, made=50, outfits=outfits, seen=first.run_id)
    assert len(run.rows) == 50
    assert bench.pictures.view(run)["outfits"] == outfits
    with pytest.raises(StepRefused, match="has changed"):
        bench.pictures.make_plan(bench.cid, seen="")

    off = bench.due()[:2]
    run = bench.pictures.switch(bench.cid, run.run_id, off, True)
    assert count(run.rows).off == 2 and not set(off) & set(bench.due())
    bench.pictures.switch(bench.cid, run.run_id, off[:1], False)
    assert off[0] in bench.due()

    bench.queue()
    with pytest.raises(StepRefused, match="no longer be changed"):
        bench.pictures.make_plan(bench.cid, seen=bench.run().run_id)


def test_a_plan_the_planner_refuses_says_why_and_changes_nothing(bench: Bench) -> None:
    run = bench.pictures.make_plan(bench.cid)
    with pytest.raises(StepRefused, match="No plan was made"):
        bench.pictures.make_plan(bench.cid, outfits=["one"], seen=run.run_id)
    assert bench.run().run_id == run.run_id


def test_a_batch_is_ordinary_edit_jobs_with_the_plans_seeds(bench: Bench) -> None:
    run = bench.pictures.make_plan(bench.cid)
    rows = bench.due()
    bench.queue()

    items = {item["id"]: item for item in run.inputs.plan["items"]}
    records = [job.record for job in bench.jobs.values()]
    assert len(records) == 25
    assert [record.seed for record in records] == [items[key]["seed"] for key in rows]
    with Image.open(records[0].input_image_paths[0]) as picture:
        assert picture.size == (768, 1024)
    now = bench.run()
    assert [now.rows[key]["job"] for key in rows] == list(bench.jobs)
    assert now.state == "running" and bench.walk().next.action_id == "wait"


def test_a_double_tap_or_a_restart_never_queues_a_row_twice(bench: Bench) -> None:
    run = bench.pictures.make_plan(bench.cid)
    rows = bench.due()
    first = bench.pictures.prepare(bench.cid, run.run_id, rows)
    second = bench.pictures.prepare(bench.cid, run.run_id, rows)
    bench.pictures.queue(first, bench.submit)
    with pytest.raises(StepRefused, match="already queued"):
        bench.pictures.queue(second, bench.submit)
    bench.open()
    for again in (rows, bench.due()):
        with pytest.raises(StepRefused):
            bench.pictures.prepare(bench.cid, run.run_id, again)
    assert bench.calls == 1 and len(bench.jobs) == 25


def test_a_refused_batch_frees_its_rows_and_a_stop_in_between_shows_retry(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = bench.pictures.make_plan(bench.cid)
    rows = bench.due()

    def refuse(_records: Any) -> None:
        raise RuntimeError("the queue said no")

    with pytest.raises(RuntimeError):
        bench.pictures.queue(bench.pictures.prepare(bench.cid, run.run_id, rows), refuse)
    assert bench.due() == rows

    class Stopped(BaseException):
        pass

    def stop(_records: Any) -> None:
        raise Stopped

    with pytest.raises(Stopped):
        bench.pictures.queue(bench.pictures.prepare(bench.cid, run.run_id, rows), stop)
    assert count(bench.run().rows).queued == 25  # it may still be on its way
    monkeypatch.setattr(bench.shelf.store, "now", lambda: "2099-01-01T00:00:00+00:00")
    failed = bench.pictures.view(bench.run())["failed"]
    assert len(failed) == 25 and "no longer in job history" in failed[0]["reason"]
    bench.queue("retry")
    assert len(bench.jobs) == 25


def test_a_failed_row_is_listed_with_the_reason_and_can_be_tried_again(bench: Bench) -> None:
    bench.pictures.make_plan(bench.cid)
    bench.queue()
    bench.finish(0, 3)
    run = bench.pictures.sync(bench.cid)
    assert run is not None and count(run.rows).failed == 2
    [first, _second] = bench.pictures.view(run)["failed"]
    assert first["reason"] == "Out of memory in"  # the place on this PC is left out

    assert count(bench.queue("retry").rows).queued == 2
    assert len(bench.jobs) == 27
    bench.finish()
    run = bench.pictures.sync(bench.cid)
    assert run is not None and count(run.rows).unrated == 25
    assert len(bench.pictures.open_tasks(run)) == 2


def test_an_ended_batch_is_one_sitting_sorted_by_face_with_side_views_last(bench: Bench) -> None:
    run = bench.pictures.make_plan(bench.cid)
    bench.queue()
    bench.finish()
    scores: dict[str, float] = {}

    def score(path: Path, _references: Any) -> float:
        return scores.setdefault(path.stem, (len(scores) * 7 % 25) / 25)

    assert bench.pictures.needs_sync(bench.run())
    after = bench.pictures.sync(bench.cid, score)
    assert after is not None
    [task] = bench.pictures.open_tasks(after)
    spec = bench.pictures.sitting(after, task)
    assert len(spec.items) == 25 and count(after.rows).unrated == 25
    buckets = {item["id"]: item["bucket"] for item in run.inputs.plan["items"]}
    order = [item["item_id"] for item in spec.items]
    front = [key for key in order if buckets[key] != "side"]
    assert order[: len(front)] == front and len(front) < 25
    shown = [after.rows[key]["score"] for key in front]
    assert shown == sorted(shown, reverse=True)
    assert all("score" not in after.rows[key] for key in order[len(front) :])
    assert not bench.pictures.needs_sync(after)

    text = json.dumps(json.loads((bench.ratings / f"{task}.json").read_bytes()))
    assert "distance" in text and "Bad hands" in text
    walk = bench.walk()
    assert (walk.current, walk.next.action_id) == (5, coaching.RATE)


def test_a_scorer_that_fails_leaves_the_sitting_unsorted(bench: Bench) -> None:
    bench.pictures.make_plan(bench.cid)
    bench.queue()
    bench.finish()

    def broken(_path: Path, _references: Any) -> float:
        raise OSError("no model")

    run = bench.pictures.sync(bench.cid, broken)
    assert run is not None and count(run.rows).unrated == 25
    assert not any("score" in row for row in run.rows.values())


def test_closing_the_app_during_the_scoring_leaves_the_sitting_for_the_next_look(
    bench: Bench,
) -> None:
    from src.app.face_match.scorer import ScoreStopped

    bench.pictures.make_plan(bench.cid)
    bench.queue()
    bench.finish()

    def closing(_path: Path, _references: Any) -> float:
        raise ScoreStopped

    with pytest.raises(ScoreStopped):
        bench.pictures.sync(bench.cid, closing)
    assert not count(bench.run().rows).unrated
    run = bench.pictures.sync(bench.cid)
    assert run is not None and count(run.rows).unrated


@pytest.mark.parametrize("on_pc", [True, False])
def test_answers_from_either_screen_come_back(bench: Bench, on_pc: bool) -> None:
    bench.pictures.make_plan(bench.cid)
    bench.queue()
    bench.finish()
    run = bench.pictures.sync(bench.cid)
    assert run is not None
    [task] = bench.pictures.open_tasks(run)
    spec = bench.pictures.sitting(run, task)
    ids = [item["item_id"] for item in spec.items]
    if on_pc:
        given = {key: ("reject", "blurry") if key == ids[0] else ("keep", "") for key in ids}
        bench.pictures.answer(bench.cid, task, given)
    else:
        given_rows = [
            {
                "item_id": key,
                "clip_id": "",
                "values": {"verdict": "reject", "reason": "blurry"}
                if key == ids[0]
                else {"verdict": "keep"},
                "notes": "",
            }
            for key in ids
        ]
        apply_answers(spec, given_rows)
        assert bench.pictures.needs_sync(bench.run())
        bench.pictures.sync(bench.cid)

    run = bench.run()
    assert (count(run.rows).kept, count(run.rows).rejected) == (24, 1)
    assert run.rows[ids[0]]["reason"] == "blurry"
    assert sum(line["kept"] for line in bench.pictures.view(run)["table"]) == 24
    assert not bench.pictures.open_tasks(run) and not bench.pictures.needs_sync(run)
    walk = bench.walk()
    assert (walk.current, walk.next.label) == (4, "Make the next 25")
    assert "Kept pictures: 24 of 50" in [line.text for line in walk.steps[4].gate]


def test_a_sitting_registered_just_before_a_stop_is_used_again(bench: Bench) -> None:
    bench.pictures.make_plan(bench.cid)
    bench.queue()
    bench.finish()
    run = bench.pictures.sync(bench.cid)
    assert run is not None
    before = {path.name: path.read_bytes() for path in bench.ratings.glob("*.json")}

    def forget(rows: dict[str, dict[str, Any]]) -> None:
        for row in rows.values():
            row.pop("task", None)

    bench.pictures.runs.change_rows(bench.cid, STEP, run.run_id, forget)
    run = bench.pictures.sync(bench.cid, lambda _path, _references: 0.5)
    assert run is not None and count(run.rows).unrated == 25
    assert {path.name: path.read_bytes() for path in bench.ratings.glob("*.json")} == before


def test_a_history_that_cannot_be_read_holds_the_batch(bench: Bench) -> None:
    run = bench.pictures.make_plan(bench.cid)
    rows = bench.due()
    bench.queue()
    bench.finish(*range(25))
    bench.pictures = TrainingPictures(bench.shelf, rating_folder=bench.ratings)
    assert {state_of(row) for key, row in bench.run().rows.items() if key in rows} == {"queued"}
    with pytest.raises(StepRefused, match="still in the queue"):
        bench.pictures.prepare(bench.cid, run.run_id, rows)


def test_set_up_and_the_references_are_checked_again_at_the_batch(bench: Bench) -> None:
    run = bench.pictures.make_plan(bench.cid)
    bench.shelf.save(bench.cid, expected_revision=1, build_phrase="slim build")
    with pytest.raises(StepRefused, match="Make the plan again"):
        bench.queue()
    run = bench.pictures.make_plan(bench.cid, seen=run.run_id)
    Path(run.inputs.plan["items"][0]["reference"]["path"]).write_bytes(b"other")
    with pytest.raises(StepRefused, match="gone or changed"):
        bench.queue()
    assert not bench.jobs


def test_the_view_names_no_path_and_no_prompt(bench: Bench) -> None:
    run = bench.pictures.make_plan(bench.cid)
    text = json.dumps(bench.pictures.view(run))
    assert str(bench.tmp.name) not in text and "Photo of" not in text
    assert len(text) < 9000
