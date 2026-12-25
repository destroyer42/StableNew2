"""CTW-3: the angle pictures of a character, from the first press to the views in its record, with a pretend job history."""

from __future__ import annotations

import json
from collections.abc import Collection
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.characters import angle_rows, coaching
from src.characters.angle_pictures import RATE_TEXT, AnglePictures
from src.characters.angle_rows import ANGLES, BY_ID, Action, angle_of, gate_met
from src.characters.step_runs import NOT_STARTED, StepRefused, StepRun
from src.characters.training_pictures import TrainingPictures
from src.generation_profiles.characters import Character, CharacterShelf
from src.image_backends import comfy_qwen_edit
from tests.characters.test_training_pictures import READY, Bench

EVERY = tuple(angle.angle_id for angle in ANGLES)
SIX = tuple(name for name in EVERY if name != "side_left")


class AngleBench(Bench):
    def open(self) -> None:
        self.pictures: Any = AnglePictures(
            self.shelf,
            entries=lambda ids: {i: self.jobs[i] for i in ids if i in self.jobs},
            rating_folder=self.ratings,
            output_dir=str(self.tmp / "output"),
        )

    def character(self) -> Character:
        found = self.shelf.latest(self.cid)
        assert found is not None
        return found

    def view(self) -> dict[str, Any]:
        return self.pictures.view(self.pictures.newest(self.cid), self.character())

    def offered(self) -> list[Action]:
        return angle_rows.actions(self.pictures.newest(self.cid), self.character())

    def prepare(self, action: Action, run_id: str | None = None) -> Any:
        run_id = self.view()["run"] if run_id is None else run_id
        return self.pictures.prepare(
            self.cid, run_id, action.act, action.rows, angle=action.angle, editor=action.editor
        )

    def press(self, action: Action | None = None) -> StepRun:
        return self.pictures.queue(self.prepare(action or self.offered()[0]), self.submit)

    def answer(self, keep: Collection[str], *failed: int) -> StepRun:
        """Let the queued jobs end and answer the sitting: the angles in ``keep`` are approved."""

        self.finish(*failed)
        run = self.pictures.sync(self.cid)
        assert run is not None
        [task] = self.pictures.open_tasks(run)
        items = self.pictures.sitting(run, task).items
        kept = {BY_ID[name].label for name in keep}
        given = {
            item["item_id"]: ("keep" if item["title"] in kept else "reject", "") for item in items
        }
        self.pictures.answer(self.cid, task, given)
        return self.run()


@pytest.fixture
def bench(tmp_path: Path) -> AngleBench:
    return AngleBench(tmp_path)


def test_one_press_queues_two_tries_of_seven_angles_from_the_front_picture(
    bench: AngleBench,
) -> None:
    assert bench.walk().next.action_id == coaching.ANGLES and not bench.jobs
    [action] = bench.offered()
    assert action.label == "Make the 14 angle pictures" and "Klein edit" in action.text

    run = bench.press()

    records = [job.record for job in bench.jobs.values()]
    assert len(records) == 14 and bench.calls == 1
    assert [angle_of(key) for key in run.rows] == [name for name in EVERY for _try in range(2)]
    assert len({record.seed for record in records}) == 14
    [source] = {record.input_image_paths[0] for record in records}
    with Image.open(source) as picture:
        assert picture.size == (768, 1024)  # the front picture, cut to a size the model takes
    items = angle_rows.items(run)
    for record, key in zip(records, run.rows, strict=True):
        assert BY_ID[angle_of(key)].words in items[key]["prompt"]
        assert record.job_id == run.rows[key]["job"]
        assert tuple(record.stage_chain_labels) == ("img2img",)
    assert run.inputs.settings["front"] == bench.character().references[0].sha256
    walk = bench.walk()
    assert (walk.current, walk.next.action_id) == (3, "wait")
    assert bench.offered() == []


def test_two_presses_or_a_restart_queue_the_set_once(bench: AngleBench) -> None:
    [action] = bench.offered()
    first, second = bench.prepare(action), bench.prepare(action)
    bench.pictures.queue(first, bench.submit)
    with pytest.raises(StepRefused):
        bench.pictures.queue(second, bench.submit)
    bench.open()
    for run_id in ("", bench.run().run_id):
        with pytest.raises(StepRefused):
            bench.prepare(action, run_id)
    assert bench.calls == 1 and len(bench.jobs) == 14


def test_a_refused_set_can_be_queued_again(bench: AngleBench) -> None:
    def refuse(_records: Any) -> None:
        raise RuntimeError("the queue is closed")

    with pytest.raises(RuntimeError, match="closed"):
        bench.pictures.queue(bench.prepare(bench.offered()[0]), refuse)
    [action] = bench.offered()
    assert len(action.rows) == 14
    bench.press(action)
    assert len(bench.jobs) == 14 and len(bench.run().rows) == 14


def test_preparing_writes_no_run(bench: AngleBench) -> None:
    bench.prepare(bench.offered()[0])
    assert bench.pictures.newest(bench.cid) is None


@pytest.mark.parametrize(
    "change",
    [
        {"act": "reference"},
        {"rows": ("front-1",)},
        {"editor": "qwen_edit"},
        {"angle": "front"},
    ],
)
def test_only_a_button_that_is_offered_can_be_pressed(
    bench: AngleBench, change: dict[str, Any]
) -> None:
    [action] = bench.offered()
    with pytest.raises(StepRefused):
        bench.prepare(Action(**{**action.shown(), "rows": action.rows, **change}))


def test_the_sitting_names_each_angle_and_says_how_to_choose(bench: AngleBench) -> None:
    bench.press()
    bench.finish()
    run = bench.pictures.sync(bench.cid)
    [task] = bench.pictures.open_tasks(run)
    sitting = bench.pictures.sitting(run, task)

    titles = [item["title"] for item in sitting.items]
    assert sorted(titles) == sorted(angle.label for angle in ANGLES for _try in range(2))
    assert sitting.data["instructions"] == RATE_TEXT
    shown = bench.view()
    assert shown["task"] == task
    assert [action["act"] for action in shown["actions"]] == ["rate"]
    assert bench.walk().next.action_id == coaching.RATE


@pytest.mark.parametrize(
    "angles, met",
    [
        ((), False),
        (EVERY[:5], False),
        (SIX, True),
        (EVERY, True),
        (tuple(name for name in EVERY if name != "three_quarter_left"), False),
        (tuple(name for name in EVERY if name != "three_quarter_right"), False),
        (("front", "three_quarter_left", "three_quarter_right", "up", "down"), False),
    ],
)
def test_the_gate_needs_six_with_both_three_quarters_and_a_side(
    angles: tuple[str, ...], met: bool
) -> None:
    assert gate_met(set(angles)) is met


def test_too_few_angles_warn_and_never_block(bench: AngleBench) -> None:
    bench.press()
    bench.answer(("front", "up"))
    walk = bench.walk()
    step = walk.steps[2]
    assert (step.state, step.label) == (NOT_STARTED, "Partly approved")
    assert "2 of 6 angles are approved" in step.note
    assert not any(line.blocks for line in step.gate)
    assert any(not line.ok for line in step.gate)

    training = TrainingPictures(bench.shelf, entries=lambda _ids: {})
    run = training.make_plan(bench.cid)
    assert run.rows and bench.walk().current == 4  # the owner went on, so the walk does too


def test_an_angle_without_an_approved_picture_gets_four_more(bench: AngleBench) -> None:
    bench.press()
    bench.answer(SIX)
    assert bench.walk().steps[2].state == "done"  # six are enough; the button is still there
    [action] = bench.offered()
    assert action.label == "Make 4 more of the left side"
    assert action.rows == tuple(f"side_left-{number}" for number in range(3, 7))

    before = set(bench.jobs)
    first, second = bench.prepare(action), bench.prepare(action)
    run = bench.pictures.queue(first, bench.submit)
    with pytest.raises(StepRefused):
        bench.pictures.queue(second, bench.submit)

    assert len(bench.jobs) - len(before) == 4 and len(run.rows) == 18
    bench.answer(("side_left",))
    assert {view.angle for view in bench.character().views} == set(EVERY)
    assert bench.offered() == []


def test_when_all_are_rejected_the_other_editor_or_a_better_front_is_offered(
    bench: AngleBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The Qwen edit's model files are on the owner's PC, not on a test machine.
    monkeypatch.setattr(comfy_qwen_edit, "qwen_edit_files_problem", lambda *_a: None)
    first = bench.press()
    bench.answer(())
    other, better = bench.offered()
    assert (other.act, other.editor, len(other.rows)) == ("make", "qwen_edit", 14)
    assert "Qwen edit" in other.label and better.act == angle_rows.REFERENCE
    assert bench.walk().next.label == other.label
    assert bench.character().views == ()

    second = bench.press(other)

    assert second.run_id != first.run_id and second.inputs.recipe == "qwen_edit"
    assert {row["tool"] for row in second.rows.values()} == {"qwen_edit"}
    assert len(bench.jobs) == 28
    bench.answer(())
    assert bench.offered()[0].editor == "klein_edit"


def test_failed_pictures_are_tried_again(bench: AngleBench) -> None:
    bench.press()
    bench.answer(EVERY, 0)
    retry = next(action for action in bench.offered() if action.act == angle_rows.RETRY)
    assert len(retry.rows) == 1 and "private" not in " ".join(bench.view()["lines"])
    bench.press(retry)
    assert len(bench.jobs) == 15


def test_approved_angles_are_kept_in_the_record_and_read_again(bench: AngleBench) -> None:
    before = bench.character()
    bench.press()
    run = bench.answer(SIX)

    kept = CharacterShelf(bench.shelf.store).latest(bench.cid)
    assert kept is not None and kept.revision > before.revision
    assert {view.angle for view in kept.views} == set(SIX)
    front = kept.references[0].sha256
    files = {row["sha256"] for row in run.rows.values()}
    for view in kept.views:
        assert (view.reference, view.step_run) == (front, run.run_id)
        assert view.sha256 in files
        assert bench.shelf.view_path(bench.cid, view).is_file()

    for made in bench.tmp.glob("*.png"):
        made.unlink()  # the job's own files may go; the copies stay
    training = TrainingPictures(bench.shelf, entries=lambda _ids: {})
    plan = training.make_plan(bench.cid)
    assert "there are no approved angles" not in " ".join(training.view(plan)["lines"])
    used = {Path(item["reference"]["path"]).name for item in plan.inputs.plan["items"]}
    assert len(used) > 1


def test_a_record_changed_meanwhile_is_not_overwritten(
    bench: AngleBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench.press()
    latest, changed = bench.shelf.latest, []

    def while_storing(character_id: str) -> Character | None:
        found = latest(character_id)
        if found is not None and bench.run().rows["front-1"].get("verdict") and not changed:
            changed.append(1)
            bench.shelf.save(character_id, expected_revision=found.revision, notes="Mine")
        return found

    monkeypatch.setattr(bench.shelf, "latest", while_storing)
    bench.answer(SIX)
    monkeypatch.undo()
    assert changed and bench.character().notes == "Mine"

    bench.pictures.sync(bench.cid)
    now = bench.character()
    assert now.notes == "Mine" and {view.angle for view in now.views} == set(SIX)


def test_another_front_picture_offers_a_new_set(bench: AngleBench) -> None:
    bench.press()
    bench.answer(SIX)
    better = bench.tmp / "better.jpg"
    Image.new("RGB", (900, 1600), (10, 200, 30)).save(better)
    bench.shelf.save(
        bench.cid,
        expected_revision=bench.character().revision,
        references=(),
        pictures=[better],
    )
    [action] = bench.offered()
    assert action.act == "make" and "new front picture" in action.label
    assert "earlier front picture" in " ".join(bench.view()["lines"])


def test_a_record_without_views_reads_as_before(bench: AngleBench) -> None:
    made = bench.character()
    data = json.loads(json.dumps(made.to_dict()))
    data.pop("views", None)
    old = Character.from_dict(data)
    assert old == made and old.views == ()


def test_the_view_has_no_path_and_no_prompt(bench: AngleBench) -> None:
    bench.press()
    bench.answer(SIX)
    text = str(bench.view())
    assert ".png" not in text and READY["trigger"] not in text and "Photo of" not in text
