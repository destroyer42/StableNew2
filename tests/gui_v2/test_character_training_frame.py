"""CHAR-TRAIN-2A: the Character Training tab lists characters and their six steps."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from src.characters.step_runs import RUNNING, StepRunStore
from src.generation_profiles.characters import CharacterShelf
from src.gui.views.character_training_frame import HIDDEN_NAME, NONE_YET, CharacterTrainingFrame

READY = {
    "trigger": "chr_a",
    "class_word": "woman",
    "build_phrase": "average build",
    "confirmed_adult": True,
    "confirmed_ai_generated": True,
}


@pytest.fixture
def shelf() -> CharacterShelf:
    return CharacterShelf()  # the tests' own profile directory (tests/conftest.py)


@pytest.fixture
def picture(tmp_path: Path) -> str:
    path = tmp_path / "picture.png"
    Image.new("RGB", (8, 8)).save(path)
    return str(path)


@pytest.fixture
def frame(tk_root: tk.Tk, shelf: CharacterShelf) -> Iterator[CharacterTrainingFrame]:
    built = CharacterTrainingFrame(tk_root, shelf=shelf)
    yield built
    built.destroy()


def listed(frame: CharacterTrainingFrame) -> list[tuple[str, str]]:
    tree = frame.character_list
    return [tuple(tree.item(row, "values")) for row in tree.get_children()]


def test_the_tab_opens_without_characters(frame: CharacterTrainingFrame) -> None:
    assert listed(frame) == []
    assert frame.summary_var.get() == NONE_YET
    assert frame.step_texts() == []


def test_new_character_is_created_opened_and_shows_its_steps(
    frame: CharacterTrainingFrame, shelf: CharacterShelf, picture: str
) -> None:
    frame.new_button.invoke()
    dialog = frame.dialog
    assert dialog is not None
    dialog.save_button.invoke()
    assert "needs a name" in dialog.message_var.get()
    dialog.name_var.set("Character A")
    dialog.trigger_var.set("chr_a")
    dialog.class_word_var.set("woman")
    dialog.build_phrase_var.set("average build")
    dialog.add_pictures([picture])
    dialog.save_button.invoke()
    assert not dialog.winfo_exists()

    assert listed(frame) == [("Character A", "step 1 of 6")]
    steps = frame.step_texts()
    assert len(steps) == 6
    assert steps[0].startswith("1  Set up: not started: still needed: confirmation")
    assert all("not available yet: " in step for step in steps[1:])

    assert frame.edit_button is not None
    frame.edit_button.invoke()
    dialog = frame.dialog
    assert dialog is not None
    dialog.adult_var.set(True)
    dialog.ai_var.set(True)
    dialog.save_button.invoke()
    assert listed(frame) == [("Character A", "step 2 of 6")]
    assert frame.step_texts()[0] == "1  Set up: done"
    (character,) = shelf.list_latest()
    assert character.revision == 2
    assert len(character.references) == 1


def test_an_edit_of_an_old_revision_is_refused_in_the_dialog(
    frame: CharacterTrainingFrame, shelf: CharacterShelf
) -> None:
    made = shelf.create("Character A")
    frame.open_character(made.character_id)
    assert frame.edit_button is not None
    frame.edit_button.invoke()
    shelf.save(made.character_id, expected_revision=1, notes="from elsewhere")
    dialog = frame.dialog
    assert dialog is not None
    dialog.save_button.invoke()
    assert "Not saved" in dialog.message_var.get()
    assert dialog.winfo_exists()
    dialog.destroy()
    latest = shelf.latest(made.character_id)
    assert latest is not None and latest.notes == "from elsewhere"


def test_several_characters_are_archived_and_restored(
    frame: CharacterTrainingFrame, shelf: CharacterShelf
) -> None:
    for name in ("Character B", "Character A", "Character C"):
        shelf.create(name)
    frame.refresh()
    assert [name for name, _ in listed(frame)] == ["Character A", "Character B", "Character C"]
    frame.character_list.selection_set(frame.character_list.get_children()[1])
    frame._on_select()
    assert frame.title_var.get() == "Character B"
    frame.archive_button.invoke()
    assert [name for name, _ in listed(frame)] == ["Character A", "Character C"]
    assert "Nothing was deleted" in frame.status_var.get()

    frame.show_archived_var.set(True)
    frame.refresh()
    assert listed(frame)[-1] == ("Character B", "archived")
    frame.open_character(frame.character_list.get_children()[-1])
    assert frame.edit_button is None
    frame.restore_button.invoke()
    assert [name for name, _ in listed(frame)] == ["Character A", "Character B", "Character C"]
    assert frame.title_var.get() == "Character B"


def test_step_states_come_from_job_history(
    frame: CharacterTrainingFrame, shelf: CharacterShelf, picture: str
) -> None:
    made = shelf.create("Character A", pictures=[picture], **READY)
    runs = StepRunStore(shelf)
    run = runs.create(made.character_id, "reference_sheet")
    runs.update(made.character_id, "reference_sheet", run.run_id, state=RUNNING, job_ids=["a"])
    status = SimpleNamespace(value="completed")
    history = SimpleNamespace(
        get_job_entries=lambda ids: {job_id: SimpleNamespace(status=status) for job_id in ids}
    )
    frame.app_controller = SimpleNamespace(job_service=SimpleNamespace(history_store=history))
    frame.open_character(made.character_id)
    assert frame.step_texts()[1] == "2  Reference sheet: waiting for you"
    status.value = "queued"
    frame.refresh()
    assert frame.step_texts()[1] == "2  Reference sheet: running: 0 of 1 jobs finished"


def test_sfw_mode_hides_an_adult_character(
    frame: CharacterTrainingFrame, shelf: CharacterShelf
) -> None:
    made = shelf.create("Character A")
    shelf.create("Character B", content="sfw")
    frame.app_state = SimpleNamespace(content_visibility_mode="sfw")
    frame.open_character(made.character_id)
    assert [name for name, _ in listed(frame)] == [HIDDEN_NAME, "Character B"]
    assert frame.title_var.get() == HIDDEN_NAME
    assert frame.step_texts() == []
