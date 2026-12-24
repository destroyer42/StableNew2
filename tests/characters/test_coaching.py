"""CTW-1: the training walkthrough both screens draw: steps, gates and the next action."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.characters import coaching
from src.characters.coaching import (
    EDIT,
    NOT_BUILT,
    NOT_NEEDED,
    PLAN,
    RATE,
    STEPS,
    Walk,
    gate,
    walkthrough,
)
from src.characters.step_runs import DONE, FAILED, RUNNING, WAITING, StepRunStore
from src.characters.step_runs import STEPS as STORED
from src.generation_profiles.characters import (
    FOCUS_PARTS,
    LORA_TYPES,
    LORA_TYPES_READY,
    CharacterShelf,
)
from src.generation_profiles.store import GenerationProfileStore

READY: dict[str, Any] = {
    "trigger": "chr_a",
    "class_word": "woman",
    "build_phrase": "average build",
    "confirmed_adult": True,
    "confirmed_ai_generated": True,
}


@pytest.fixture
def shelf(tmp_path: Path) -> CharacterShelf:
    return CharacterShelf(GenerationProfileStore(tmp_path / "store"))


def pictures(tmp_path: Path, count: int) -> list[Path]:
    paths = [tmp_path / f"p{number}.png" for number in range(count)]
    for number, path in enumerate(paths):
        Image.new("RGB", (8, 8), (number, 0, 0)).save(path)
    return paths


def walk_of(shelf: CharacterShelf, character_id: str) -> Walk:
    character = shelf.latest(character_id)
    assert character is not None
    return walkthrough(shelf, character, StepRunStore(shelf).overview(character))


def with_run(shelf: CharacterShelf, character_id: str, step_id: str, **changes: Any) -> Walk:
    """The walk when ``step_id``'s newest run has ``changes`` (no step past set-up makes one yet)."""

    character = shelf.latest(character_id)
    assert character is not None
    runs = StepRunStore(shelf)
    run = replace(runs.create(character_id, "reference_sheet"), step=step_id, **changes)
    views = [
        replace(view, state=run.state, run=run) if view.step.step_id == step_id else view
        for view in runs.overview(character)
        if view.step.step_id != "reference_sheet" or step_id == "reference_sheet"
    ]
    if step_id != "reference_sheet":
        done = next(v for v in runs.overview(character) if v.step.step_id == "reference_sheet")
        views.insert(1, replace(done, state=DONE, run=None))
    return walkthrough(shelf, character, views)


def test_every_step_has_words_and_no_advice_yet() -> None:
    assert len(STEPS) == 8
    assert len({step.step_id for step in STEPS}) == 8
    assert [step.step_id for step in STORED] == list(dict.fromkeys(step.stored for step in STEPS))
    for step in STEPS:
        assert step.short and step.title and step.coach
        assert step.advice == ""


def test_the_choices_are_the_records_own_and_only_one_type_is_ready() -> None:
    assert tuple(item.choice_id for item in coaching.TYPES) == LORA_TYPES
    assert tuple(item.choice_id for item in coaching.FOCUS) == FOCUS_PARTS
    assert tuple(i.choice_id for i in coaching.TYPES if not i.later) == LORA_TYPES_READY


def test_a_new_character_is_held_at_the_reference_step(shelf: CharacterShelf) -> None:
    walk = walk_of(shelf, shelf.create("Character A").character_id)

    assert (walk.current, walk.place) == (2, "Step 2 of 8")
    assert (walk.next.action_id, walk.next.button) == (EDIT, True)
    needed = [line for line in walk.steps[1].gate if line.blocks]
    assert len(needed) == 6
    assert not any(line.ok for line in needed)


def test_a_complete_set_up_passes_and_one_picture_only_warns(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    made = shelf.create("Character A", pictures=pictures(tmp_path, 1), **READY)
    walk = walk_of(shelf, made.character_id)

    reference = walk.steps[1]
    assert reference.state == DONE
    assert [(line.text, line.blocks) for line in reference.gate if not line.ok] == [
        ("Reference pictures advised: 1 of 3", False)
    ]
    # The angles step is not built, so the walk goes on to the pictures and says what would be better.
    assert walk.current == 4
    assert walk.next.action_id == PLAN and "3 are better" in walk.next.text


def test_a_step_that_is_not_built_says_so_and_is_passed_over(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    made = shelf.create("Character A", pictures=pictures(tmp_path, 3), **READY)
    walk = walk_of(shelf, made.character_id)

    assert (walk.current, walk.next.action_id, walk.next.button) == (4, PLAN, True)
    for step in walk.steps[2:]:
        if step.step.step_id in ("pictures", "rate"):
            assert step.label == "Not started"
        elif step.step.step_id != "clips":
            assert step.label == NOT_BUILT and step.note.startswith("Not built yet: ")


def test_a_missing_picture_file_is_what_to_mend_first(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    made = shelf.create("Character A", pictures=pictures(tmp_path, 3), **READY)
    for path in (shelf.store.root).rglob("*.png"):
        path.unlink()
        break
    walk = walk_of(shelf, made.character_id)

    assert walk.next.action_id == EDIT and "gone" in walk.next.text
    assert "Picture files still there: 2 of 3" in [line.text for line in walk.steps[1].gate]


@pytest.mark.parametrize(
    "state, action, button",
    [(RUNNING, "wait", False), (WAITING, RATE, True), (FAILED, "look", False)],
)
def test_the_next_action_follows_the_state(
    shelf: CharacterShelf, tmp_path: Path, state: str, action: str, button: bool
) -> None:
    made = shelf.create("Character A", pictures=pictures(tmp_path, 3), **READY)
    walk = with_run(shelf, made.character_id, "reference_sheet", state=state)

    assert walk.current == 3
    assert (walk.next.action_id, walk.next.button) == (action, button)


def test_the_training_pictures_are_two_steps_over_one_stored_state(
    shelf: CharacterShelf, tmp_path: Path
) -> None:
    made = shelf.create("Character A", pictures=pictures(tmp_path, 3), **READY)
    states = {}
    for state in (RUNNING, WAITING):
        walk = with_run(shelf, made.character_id, "training_stills", state=state)
        states[state] = (walk.steps[3].state, walk.steps[4].state, walk.current)

    assert states[RUNNING] == (RUNNING, "not_started", 4)
    assert states[WAITING] == (DONE, WAITING, 5)


@pytest.mark.parametrize(
    "kept, full, early",
    [(0, False, False), (24, False, False), (25, False, True), (50, True, True)],
)
def test_training_early_is_allowed_from_25_kept_pictures(
    shelf: CharacterShelf, tmp_path: Path, kept: int, full: bool, early: bool
) -> None:
    made = shelf.create("Character A", pictures=pictures(tmp_path, 1), **READY)
    lines = gate(made, "rate", kept=kept)

    assert [line.ok for line in lines] == [full, early]
    assert not any(line.blocks for line in lines)
    assert coaching.may_train_early(kept) is early

    names = tuple(f"{number}.png" for number in range(kept))
    walk = with_run(shelf, made.character_id, "training_stills", state=DONE, outputs=names)
    assert ("may train early" in walk.steps[6].note) is (early and not full)


def test_the_clips_step_stays_in_the_list(shelf: CharacterShelf, tmp_path: Path) -> None:
    made = shelf.create("Character A", pictures=pictures(tmp_path, 3), **READY)
    clips = walk_of(shelf, made.character_id).steps[5]
    assert (clips.state, clips.label, clips.gate) == (NOT_NEEDED, "Not needed", ())

    shelf.save(made.character_id, expected_revision=1, use="video")
    clips = walk_of(shelf, made.character_id).steps[5]
    assert clips.label == NOT_BUILT
    assert [line.text for line in clips.gate] == ["Clips are kept"]


def test_working_it_out_writes_nothing(shelf: CharacterShelf, tmp_path: Path) -> None:
    made = shelf.create("Character A", pictures=pictures(tmp_path, 1), **READY)
    before = sorted(str(path) for path in tmp_path.rglob("*"))
    walk_of(shelf, made.character_id)
    assert sorted(str(path) for path in tmp_path.rglob("*")) == before
