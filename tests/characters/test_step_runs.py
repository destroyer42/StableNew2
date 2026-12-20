"""CHAR-TRAIN-2A: step runs, their state after a restart, and repeats."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest
from PIL import Image

from src.characters.step_runs import (
    CANCELLED,
    DONE,
    FAILED,
    NOT_STARTED,
    RUNNING,
    STEPS,
    WAITING,
    JobLookup,
    StepRefused,
    StepRunStore,
)
from src.generation_profiles.characters import Character, CharacterShelf
from src.generation_profiles.store import GenerationProfileStore, RecipeGone

STILLS = "training_stills"


@pytest.fixture
def shelf(tmp_path: Path) -> CharacterShelf:
    return CharacterShelf(GenerationProfileStore(tmp_path / "store"))


def ready(shelf: CharacterShelf, tmp_path: Path, **changes: object) -> Character:
    source = tmp_path / "picture.png"
    Image.new("RGB", (8, 8)).save(source)
    values: dict = {
        "trigger": "chr_a",
        "class_word": "woman",
        "build_phrase": "average build",
        "confirmed_adult": True,
        "confirmed_ai_generated": True,
        **changes,
    }
    return shelf.create("Character A", pictures=[source], **values)


def history(**states: str) -> JobLookup:
    def lookup(job_ids: Sequence[str]) -> Mapping[str, str]:
        return {job_id: states[job_id] for job_id in job_ids if job_id in states}

    return lookup


@pytest.mark.parametrize("field", ["confirmed_adult", "confirmed_ai_generated"])
def test_no_step_starts_without_both_confirmations(
    shelf: CharacterShelf, tmp_path: Path, field: str
) -> None:
    character = ready(shelf, tmp_path, **{field: False})
    runs = StepRunStore(shelf)
    for step in STEPS[1:]:
        with pytest.raises(StepRefused, match="confirmation"):
            runs.create(character.character_id, step.step_id)
    assert not (shelf.home(character.character_id) / "steps").exists()


def test_a_withdrawn_confirmation_stops_starting_and_repeating(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    character = ready(shelf, tmp_path)
    runs = StepRunStore(shelf)
    run = runs.create(character.character_id, STILLS)
    shelf.save(character.character_id, expected_revision=1, confirmed_adult=False)
    with pytest.raises(StepRefused, match="adult"):
        runs.update(character.character_id, STILLS, run.run_id, state=RUNNING, job_ids=["a"])
    with pytest.raises(StepRefused, match="adult"):
        runs.repeat(character.character_id, STILLS, run.run_id)
    assert len(runs.runs(character.character_id, STILLS)) == 1


def test_a_changed_reference_or_an_archived_character_starts_nothing(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    character = ready(shelf, tmp_path)
    runs = StepRunStore(shelf)
    copy = shelf.reference_path(character.character_id, character.references[0])
    data = copy.read_bytes()
    copy.write_bytes(b"other")
    with pytest.raises(StepRefused, match=copy.name):
        runs.create(character.character_id, STILLS)
    copy.write_bytes(data)
    shelf.archive(character.character_id, expected_revision=1)
    with pytest.raises(RecipeGone):
        runs.create(character.character_id, STILLS)


@pytest.mark.parametrize(
    ("states", "expected", "reason"),
    [
        ({"a": "queued", "b": "failed"}, RUNNING, "0 of 2"),
        ({"a": "completed", "b": "running"}, RUNNING, "1 of 2"),
        ({"a": "completed", "b": "completed"}, WAITING, ""),
        ({"a": "completed", "b": "failed"}, FAILED, "1 of 2 jobs failed"),
        ({"a": "completed"}, FAILED, "no longer in job history"),
        ({}, FAILED, "2 of 2 jobs are no longer"),
        ({"a": "completed", "b": "cancelled"}, CANCELLED, "1 of 2 jobs were cancelled"),
    ],
)
def test_running_is_worked_out_from_job_history_after_a_restart(
    shelf: CharacterShelf, tmp_path: Path, states: dict, expected: str, reason: str
) -> None:
    cid = ready(shelf, tmp_path).character_id
    runs = StepRunStore(shelf)
    run = runs.create(cid, STILLS)
    runs.update(cid, STILLS, run.run_id, state=RUNNING, job_ids=["a", "b"])
    restarted = StepRunStore(CharacterShelf(GenerationProfileStore(shelf.store.root)))
    now = restarted.load(cid, STILLS, run.run_id, history(**states))
    assert now.state == expected
    assert reason in now.reason
    assert bool(now.reason) == bool(reason)


def test_finished_training_is_done_and_an_unreadable_history_is_said(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    cid = ready(shelf, tmp_path).character_id
    runs = StepRunStore(shelf)
    run = runs.create(cid, "training")
    runs.update(cid, "training", run.run_id, state=RUNNING, job_ids=["a"])
    assert runs.load(cid, "training", run.run_id, history(a="completed")).state == DONE

    def broken(_ids: Sequence[str]) -> Mapping[str, str]:
        raise OSError("locked")

    for lookup in (None, broken):
        now = runs.load(cid, "training", run.run_id, lookup)
        assert now.state == RUNNING
        assert "out of date" in now.reason


def test_repeat_copies_the_inputs_and_keeps_the_old_run(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    character = ready(shelf, tmp_path)
    cid = character.character_id
    runs = StepRunStore(shelf)
    outside = tmp_path / "model.safetensors"
    outside.write_bytes(b"weights")
    inside = shelf.reference_path(cid, character.references[0])
    first = runs.create(
        cid, STILLS, files=[inside, outside], plan={"mix": [20, 35, 45]}, seeds=[1, 2], recipe="r"
    )
    assert first.inputs.files[0].path == f"refs/{inside.name}"
    runs.update(cid, STILLS, first.run_id, state=FAILED, reason="broken")
    second = runs.repeat(cid, STILLS, first.run_id)
    assert second.inputs == first.inputs
    assert (second.state, second.repeated_from) == (NOT_STARTED, first.run_id)
    assert second.run_id != first.run_id
    assert [run.state for run in runs.runs(cid, STILLS)] == [FAILED, NOT_STARTED]

    outside.write_bytes(b"changed")
    with pytest.raises(StepRefused, match=r"model\.safetensors has changed"):
        runs.repeat(cid, STILLS, first.run_id)
    outside.unlink()
    with pytest.raises(StepRefused, match=r"model\.safetensors is missing"):
        runs.repeat(cid, STILLS, first.run_id)
    assert len(runs.runs(cid, STILLS)) == 2


def test_update_refuses_what_a_run_cannot_do(shelf: CharacterShelf, tmp_path: Path) -> None:
    cid = ready(shelf, tmp_path).character_id
    runs = StepRunStore(shelf)
    run_id = runs.create(cid, STILLS).run_id
    with pytest.raises(StepRefused, match="job ids"):
        runs.update(cid, STILLS, run_id, state=RUNNING)
    with pytest.raises(StepRefused, match="not a state"):
        runs.update(cid, STILLS, run_id, state="paused")
    runs.update(cid, STILLS, run_id, state=WAITING, rating_task_id="task")
    with pytest.raises(StepRefused, match="already started"):
        runs.update(cid, STILLS, run_id, state=NOT_STARTED)
    runs.update(cid, STILLS, run_id, state=DONE, outputs=["set"])
    with pytest.raises(StepRefused, match="has ended"):
        runs.update(cid, STILLS, run_id, state=RUNNING, job_ids=["a"])
    for step in ("set_up", "other"):
        with pytest.raises(StepRefused):
            runs.create(cid, step)


def test_the_overview_shows_six_steps_and_an_unreadable_run(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    character = ready(shelf, tmp_path)
    runs = StepRunStore(shelf)
    views = runs.overview(character)
    assert [view.state for view in views] == [DONE, *[NOT_STARTED] * 5]
    run = runs.create(character.character_id, STILLS)
    path = shelf.home(character.character_id) / "steps" / STILLS / run.run_id / "run.json"
    path.write_text("{", encoding="utf-8")
    view = runs.overview(character)[2]
    assert view.state == FAILED
    assert "could not be read" in view.detail
