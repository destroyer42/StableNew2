"""CHAR-TRAIN-2A: the Character Training tab lists characters and walks through the training steps (CTW-1)."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from src.characters.step_runs import DONE, RUNNING, WAITING, StepRunStore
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
    assert frame.walk is None
    assert frame.step_buttons == []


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

    assert listed(frame) == [("Character A", "Step 2 of 8")]
    assert len(frame.step_buttons) == 8
    shown = frame.shown_texts()
    assert "○ Confirmed: an adult (needed to go on)" in shown
    assert "✓ Trigger word" in shown

    frame.edit_button.invoke()
    dialog = frame.dialog
    assert dialog is not None
    dialog.adult_var.set(True)
    dialog.ai_var.set(True)
    dialog.save_button.invoke()
    assert listed(frame) == [("Character A", "Step 3 of 8")]
    assert frame.walk is not None and frame.walk.steps[1].state == DONE
    (character,) = shelf.list_latest()
    assert character.revision == 2
    assert len(character.references) == 1


def test_an_edit_of_an_old_revision_is_refused_in_the_dialog(
    frame: CharacterTrainingFrame, shelf: CharacterShelf
) -> None:
    made = shelf.create("Character A")
    frame.open_character(made.character_id)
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
    assert not frame.edit_button.winfo_manager()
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
    assert frame.walk is not None and frame.walk.next.action_id == "rate"
    status.value = "queued"
    frame.refresh()
    assert frame.walk.steps[2].state == RUNNING
    assert "0 of 1 jobs finished" in " ".join(frame.shown_texts())


def test_sfw_mode_hides_an_adult_character(
    frame: CharacterTrainingFrame, shelf: CharacterShelf
) -> None:
    made = shelf.create("Character A")
    shelf.create("Character B", content="sfw")
    frame.app_state = SimpleNamespace(content_visibility_mode="sfw")
    frame.open_character(made.character_id)
    assert [name for name, _ in listed(frame)] == [HIDDEN_NAME, "Character B"]
    assert frame.title_var.get() == HIDDEN_NAME
    assert frame.walk is None
    assert frame.step_buttons == []


def test_the_main_button_does_the_next_action(
    frame: CharacterTrainingFrame, shelf: CharacterShelf
) -> None:
    made = shelf.create("Character A")
    frame.open_character(made.character_id)
    assert frame.next_button is not None
    assert frame.next_button.cget("text") == "Finish the set-up"
    frame.next_button.invoke()
    assert frame.dialog is not None and frame.dialog.winfo_exists()
    frame.dialog.destroy()


def test_rating_opens_the_review_tab(
    frame: CharacterTrainingFrame, shelf: CharacterShelf, picture: str
) -> None:
    made = shelf.create("Character A", pictures=[picture], **READY)
    runs = StepRunStore(shelf)
    run = runs.create(made.character_id, "reference_sheet")
    runs.update(made.character_id, "reference_sheet", run.run_id, state=WAITING)
    opened: list[str] = []
    frame.app_controller = SimpleNamespace(main_window=SimpleNamespace(select_tab=opened.append))
    frame.open_character(made.character_id)
    assert frame.next_button is not None
    frame.next_button.invoke()
    assert opened == ["review"]


def test_a_step_that_is_not_built_says_so_without_a_button(
    frame: CharacterTrainingFrame, shelf: CharacterShelf, tmp_path: Path
) -> None:
    paths = []
    for number in range(3):
        path = tmp_path / f"{number}.png"
        Image.new("RGB", (8, 8), (number, 0, 0)).save(path)
        paths.append(str(path))
    made = shelf.create("Character A", pictures=paths, **READY)
    frame.open_character(made.character_id)
    assert frame.next_button is None
    for number in (3, 4, 5, 7, 8):
        frame.show_step(number)
        assert any("Not built yet" in text for text in frame.shown_texts())


def test_what_is_trained_is_saved_and_a_redraw_keeps_an_unsaved_tick(
    frame: CharacterTrainingFrame, shelf: CharacterShelf
) -> None:
    made = shelf.create("Character A")
    frame.open_character(made.character_id)
    frame.show_step(1)
    frame.focus_vars["hands"].set(True)
    frame.use_var.set("video")
    frame.refresh()
    assert frame.focus_vars["hands"].get()
    assert frame.save_choice_button is not None
    frame.save_choice_button.invoke()
    saved = shelf.latest(made.character_id)
    assert saved is not None
    assert (saved.revision, saved.focus, saved.use) == (2, ("face", "body", "hands"), "video")


def test_the_ai_advice_is_not_shown_while_it_is_empty(
    frame: CharacterTrainingFrame, shelf: CharacterShelf
) -> None:
    frame.open_character(shelf.create("Character A").character_id)
    for number in range(1, 9):
        frame.show_step(number)
        assert not any("advice" in text.lower() for text in frame.shown_texts())
