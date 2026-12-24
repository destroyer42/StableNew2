"""CTW-3: step 3 of the Character Training tab: the angle pictures, their buttons and the sitting."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from src.app.character_pictures import connected_angles
from src.app.phone_control.character_angles import angles_section
from src.characters.angle_pictures import RATE_TEXT
from src.generation_profiles.characters import CharacterShelf
from src.gui.views.character_training_frame import CharacterTrainingFrame
from tests.characters.test_training_pictures import READY


@pytest.fixture
def studio(
    tk_root: tk.Tk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[SimpleNamespace]:
    """A tab at step 3 with a pretend queue; results are taken in at once, without face match."""

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    jobs: dict[str, SimpleNamespace] = {}

    def submit_njrs(records: list, _policy: object) -> list[str]:
        for record in records:
            jobs[record.job_id] = SimpleNamespace(
                status=SimpleNamespace(value="queued"), result=None, error_message=None
            )
        return [record.job_id for record in records]

    def read(ids: list[str]) -> dict[str, SimpleNamespace]:
        return {job_id: jobs[job_id] for job_id in ids if job_id in jobs}

    rating = tmp_path / "rating"
    rating.mkdir()
    monkeypatch.setattr("src.app.character_pictures.default_rating_folder", lambda: rating)
    monkeypatch.setattr(
        "src.gui.character_angles_panel.take_results",
        lambda angles, ids: [angles.sync(one) for one in ids],
    )
    source = tmp_path / "reference.png"
    Image.new("RGB", (768, 1024), (80, 60, 40)).save(source)
    shelf = CharacterShelf()
    character = shelf.create("Character A", pictures=[source], **READY)
    service = SimpleNamespace(
        submit_njrs=submit_njrs, history_store=SimpleNamespace(get_job_entries=read)
    )
    frame = CharacterTrainingFrame(
        tk_root, shelf=shelf, app_controller=SimpleNamespace(job_service=service)
    )
    frame.open_character(character.character_id)
    yield SimpleNamespace(
        frame=frame, jobs=jobs, folder=tmp_path, shelf=shelf, cid=character.character_id
    )
    frame.destroy()


def finish(studio: SimpleNamespace) -> None:
    for number, (job_id, job) in enumerate(studio.jobs.items()):
        path = studio.folder / f"{job_id}.png"
        Image.new("RGB", (8, 8), (number, 0, 0)).save(path)
        job.status, job.result = SimpleNamespace(value="completed"), {"output_paths": [str(path)]}
    studio.frame.refresh()
    studio.frame.refresh()


def test_the_main_button_queues_the_set_once(studio: SimpleNamespace) -> None:
    frame = studio.frame
    assert frame.walk.current == 3
    assert frame.next_button.cget("text") == "Make the 14 angle pictures"
    assert frame.angles_panel is not None
    frame.next_button.invoke()
    assert len(studio.jobs) == 14 and "14 pictures are in the queue" in frame.status_var.get()
    assert frame.angles_panel.buttons == [] and frame.next_button is None

    frame.angle_actions.press(
        studio.cid,
        "",
        {"act": "make", "rows": ["front-1"], "angle": "", "editor": "klein_edit"},
    )
    assert frame.status_var.get().startswith("Not done: ") and len(studio.jobs) == 14


def test_the_sitting_is_rated_in_the_tab_and_the_views_are_kept(studio: SimpleNamespace) -> None:
    frame = studio.frame
    frame.next_button.invoke()
    finish(studio)
    assert frame.angles_panel.buttons[0].cget("text") == "Rate the angle pictures"
    frame.next_button.invoke()
    dialog = frame.rating_dialog
    texts = [str(child.cget("text")) for child in dialog.winfo_children() if "text" in child.keys()]
    assert RATE_TEXT in texts
    for _ in range(14):
        dialog.keep_button.invoke()
    dialog.save_button.invoke()

    assert not dialog.winfo_exists() and frame.walk.current == 4
    now = studio.shelf.latest(studio.cid)
    assert len({view.angle for view in now.views}) == 7 and len(now.views) == 14


def test_a_better_front_picture_is_chosen_in_step_two(studio: SimpleNamespace) -> None:
    frame = studio.frame
    frame.next_button.invoke()
    finish(studio)
    frame.angles_panel.buttons[0].invoke()
    dialog = frame.rating_dialog
    for _ in range(14):
        dialog.reject_button.invoke()
    dialog.save_button.invoke()

    other, better = frame.angles_panel.buttons
    assert other.cget("text") == "Try the other editor (Qwen edit)"
    better.invoke()
    assert frame.reference_panel is not None


def test_the_tab_and_the_phone_say_the_same(studio: SimpleNamespace) -> None:
    frame = studio.frame
    frame.next_button.invoke()
    finish(studio)
    angles = connected_angles(studio.shelf, frame.app_controller)
    [one] = angles_section(angles)[0].body["characters"]

    texts = frame.shown_texts()
    assert all(line in texts for line in one["lines"])
    assert [button.cget("text") for button in frame.angles_panel.buttons] == [
        action["label"] for action in one["actions"]
    ]
    table = frame.angles_panel.table
    assert [table.item(row, "values")[0] for row in table.get_children()] == [
        line["label"] for line in one["table"]
    ]
