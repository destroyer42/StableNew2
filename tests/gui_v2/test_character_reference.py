"""CTW-2: step 2 of the Character Training tab: the reference pictures, their checks and the ways to add one."""

from __future__ import annotations

import json
import time
import tkinter as tk
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from src.generation_profiles.characters import Character, CharacterShelf
from src.gui import character_reference_actions
from src.gui.kept_picture_picker import KeptPicturePicker
from src.gui.views.character_training_frame import CharacterTrainingFrame


@pytest.fixture(autouse=True)
def app_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))


def picture(folder: Path, number: int, size: tuple[int, int] = (768, 1024)) -> str:
    path = folder / f"picture{number}.png"
    Image.new("RGB", size, (number, 0, 0)).save(path)
    return str(path)


@pytest.fixture
def shelf() -> CharacterShelf:
    return CharacterShelf()


@pytest.fixture
def made(shelf: CharacterShelf) -> Character:
    return shelf.create("Character A", trigger="chr_a", class_word="woman")


@pytest.fixture
def records(tmp_path: Path) -> Path:
    path = tmp_path / "records.jsonl"
    rows = [
        {
            "metadata": {
                "record_kind": "review_disposition",
                "review_disposition": "retain",
                "artifact_sha256": f"{number:064x}",
                "image_path": picture(tmp_path, number),
            }
        }
        for number in (1, 2, 3)
    ]
    path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    return path


@pytest.fixture
def frame(
    tk_root: tk.Tk, shelf: CharacterShelf, made: Character, records: Path
) -> Iterator[CharacterTrainingFrame]:
    built = CharacterTrainingFrame(tk_root, shelf=shelf)
    opened: list[str] = []
    built.app_controller = SimpleNamespace(
        main_window=SimpleNamespace(
            review_tab=SimpleNamespace(_evidence_records_path=lambda: records),
            select_tab=lambda name: opened.append(name) or True,
        )
    )
    built.opened = opened
    built.open_character(made.character_id)
    built.show_step(2)
    yield built
    built.destroy()


def loaded(picker: KeptPicturePicker) -> KeptPicturePicker:
    until = time.monotonic() + 10
    while not picker.tiles and time.monotonic() < until:
        picker.update()
        time.sleep(0.01)
    assert picker.tiles
    return picker


def test_files_are_added_with_their_checks_and_one_is_taken_off(
    frame: CharacterTrainingFrame,
    shelf: CharacterShelf,
    made: Character,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    files = (picture(tmp_path, 1), picture(tmp_path, 2, (300, 300)))
    monkeypatch.setattr(
        character_reference_actions.filedialog, "askopenfilenames", lambda **_: files
    )
    frame.reference_panel.buttons["files"].invoke()

    now = shelf.latest(made.character_id)
    assert now is not None and len(now.references) == 2
    assert [check.ok for check in frame.reference_panel.checks] == [True, False]
    assert "2 reference pictures added." in frame.status_var.get()

    frame.reference_panel.buttons["files"].invoke()
    assert "Already a reference picture" in frame.status_var.get()
    frame.reference_panel.buttons[f"remove:{now.references[0].sha256}"].invoke()
    left = shelf.latest(made.character_id)
    assert left is not None and left.references == now.references[1:] and left.revision == 3


def test_kept_pictures_are_chosen(
    frame: CharacterTrainingFrame, shelf: CharacterShelf, made: Character
) -> None:
    frame.reference_panel.buttons["choose"].invoke()
    picker = loaded(frame.reference_actions.picker)
    assert picker.use_button.instate(["disabled"])
    names = list(picker.tiles)
    assert [Path(name).name for name in names] == ["picture3.png", "picture2.png", "picture1.png"]
    picker.toggle(names[0])
    picker.toggle(names[1])
    picker.toggle(names[1])
    picker.use_button.invoke()

    assert not picker.winfo_exists()
    now = shelf.latest(made.character_id)
    assert now is not None and len(now.references) == 1


def test_a_character_changed_meanwhile_is_not_overwritten(
    frame: CharacterTrainingFrame, shelf: CharacterShelf, made: Character
) -> None:
    frame.reference_panel.buttons["choose"].invoke()
    picker = loaded(frame.reference_actions.picker)
    shelf.save(made.character_id, expected_revision=1, notes="from the phone")
    picker.toggle(next(iter(picker.tiles)))
    picker.use_button.invoke()

    assert picker.winfo_exists() and "Nothing was added" in picker.message_var.get()
    now = shelf.latest(made.character_id)
    assert now is not None and (now.revision, now.references) == (2, ())
    picker.destroy()


def test_no_more_than_there_is_room_for(tk_root: tk.Tk, records: Path) -> None:
    picker = loaded(KeptPicturePicker(tk_root, records, room=1, use=lambda _paths: ""))
    first, second, _third = picker.tiles
    picker.toggle(first)
    picker.toggle(second)
    assert picker.chosen == [first] and "room for 1" in picker.message_var.get()
    picker.destroy()


def test_make_one_opens_generate_and_sfw_shows_no_kept_pictures(
    frame: CharacterTrainingFrame, made: Character
) -> None:
    frame.reference_panel.buttons["make"].invoke()
    assert frame.opened == ["generate"]

    frame.app_state = SimpleNamespace(content_visibility_mode="sfw")
    frame.reference_actions.choose(made)
    assert frame.reference_actions.picker is None
    assert "SFW" in frame.status_var.get()


def test_eight_pictures_leave_no_room(
    tk_root: tk.Tk, shelf: CharacterShelf, made: Character, tmp_path: Path
) -> None:
    shelf.save(
        made.character_id,
        expected_revision=1,
        pictures=[picture(tmp_path, number) for number in range(8)],
    )
    built = CharacterTrainingFrame(tk_root, shelf=shelf)
    try:
        built.open_character(made.character_id)
        built.show_step(2)
        assert built.reference_panel.buttons["choose"].instate(["disabled"])
        assert built.reference_panel.buttons["make"].instate(["!disabled"])
    finally:
        built.destroy()
