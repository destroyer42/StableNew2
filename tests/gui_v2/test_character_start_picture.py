"""REFPACK-MOTION-LIB: a character's start picture on the PC: chosen in the Edit window, used from the Source card."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.generation_profiles.characters import CharacterShelf, start_picture
from src.generation_profiles.store import GenerationProfileStore
from src.gui.character_dialog import CharacterDialog
from src.gui.views.video_workflow_driver_host_v2 import DriverClipHost, DriverInputs, job_shape
from src.gui.views.video_workflow_source_card_v2 import fill_character_menu


@pytest.fixture
def shelf(tmp_path: Path) -> CharacterShelf:
    shelf = CharacterShelf(GenerationProfileStore(tmp_path / "store"))
    pictures = []
    for color in ("navy", "red"):
        pictures.append(tmp_path / f"{color}.png")
        Image.new("RGB", (48, 64), color).save(pictures[-1])
    shelf.create(
        "Character A",
        pictures=pictures,
        trigger="chr_a",
        class_word="woman",
        build_phrase="average build",
        confirmed_adult=True,
        confirmed_ai_generated=True,
    )
    return shelf


@pytest.mark.gui
def test_the_edit_window_puts_the_chosen_picture_first(tk_root, shelf: CharacterShelf) -> None:
    (character,) = shelf.list_latest()
    first, second = character.references
    dialog = CharacterDialog(tk_root, character, on_save=lambda values, pictures: None)
    try:
        assert "(start picture)" in dialog.picture_list.get(0)
        dialog.picture_list.selection_set(1)
        dialog.start_button.invoke()
        assert dialog._kept == [second, first]
        assert "(start picture)" not in dialog.picture_list.get(1)
    finally:
        dialog.destroy()

    saved = shelf.save(
        character.character_id, expected_revision=character.revision, references=(second, first)
    )
    assert start_picture(saved) == second


@pytest.mark.gui
def test_the_source_card_menu_uses_the_start_picture(tk_root, shelf: CharacterShelf) -> None:
    (character,) = shelf.list_latest()
    written: list[tuple[str, str]] = []
    mode = {"value": "nsfw"}
    tab = SimpleNamespace(
        status_var=tk.StringVar(master=tk_root),
        _content_mode=lambda: mode["value"],
        _write_source=lambda path, origin: written.append((path, origin)),
    )
    menu = tk.Menu(tk_root, tearoff=False)
    try:
        fill_character_menu(tab, menu, shelf)
        assert menu.entrycget(0, "label") == "Character A"
        menu.invoke(0)
        path = shelf.start_picture_path(character)
        assert written == [(str(path), "Character A's start picture")]

        path.unlink()
        menu.invoke(0)
        assert len(written) == 1 and "missing or has changed" in tab.status_var.get()
    finally:
        menu.destroy()


def test_a_ready_made_movement_is_drawn_for_the_forms_picture_and_length() -> None:
    nothing: Any = lambda *_args: None  # noqa: E731
    host = DriverClipHost(
        nothing,
        read_inputs=lambda: DriverInputs(True, "", "C:/pictures/start.png", {}),
        inspect=nothing,
        prep_panel=SimpleNamespace(),
        apply_frames=nothing,
        on_change=nothing,
    )

    assert job_shape(host) == ("C:/pictures/start.png", None), "the whole movement"
    host.requested_seconds = 2.0
    assert job_shape(host) == ("C:/pictures/start.png", 2.0)
    assert job_shape(None) == ("", None)
