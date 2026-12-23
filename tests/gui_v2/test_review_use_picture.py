"""PHONE-PICTURE-TOOLS slice 3: Review's "Use this picture" button and dialog."""

# ruff: noqa: F811, F401  (the Review batch fixtures are reused from test_review_batch_200)

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control import use_picture
from src.gui import use_picture_dialog
from src.gui.use_picture_dialog import UsePictureDialog, parse_value
from src.pipeline.policy_warnings import PolicyWarning
from tests.app.test_phone_use_picture import desk
from tests.gui_v2.test_review_batch_200 import images, workflow


class Held:
    """A runner that holds each unit of work until the test lets it run."""

    def __init__(self) -> None:
        self.held: list[tuple[str, Any, Any]] = []

    def start(self, name: str, work: Any, done: Any) -> None:
        self.held.append((name, work, done))

    def run(self) -> None:
        while self.held:
            _name, work, done = self.held.pop(0)
            done(work())


def _dialog(tk_root: Any, desk: Any, **kwargs: Any) -> tuple[UsePictureDialog, Held]:
    runner = Held()
    controller = SimpleNamespace(
        app_state=SimpleNamespace(resources={"models": list(desk.models)}),
        extract_reprocess_baseline=lambda _path: dict(desk.baseline),
        job_service=kwargs.pop("jobs", None),
    )
    dialog = UsePictureDialog(
        tk_root,
        source_path=desk.image,
        controller=controller,
        open_larger=kwargs.pop("open_larger", lambda _path: None),
        open_part=kwargs.pop("open_part", lambda _path: None),
        runner=runner,
    )
    return dialog, runner


@pytest.mark.gui
def test_opening_reads_nothing_on_the_ui_thread(tk_root, desk, monkeypatch) -> None:
    def touched(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("disk work on the UI thread")

    for name in ("tool_problem", "usable_models", "_registry"):
        monkeypatch.setattr(use_picture, name, touched)
    monkeypatch.setattr(use_picture_dialog, "wording", touched)

    dialog, runner = _dialog(tk_root, desk)

    assert [name for name, _work, _done in runner.held] == ["UsePictureCards"]
    dialog.destroy()


@pytest.mark.gui
def test_a_tool_that_cannot_run_is_greyed_and_says_why(tk_root, desk) -> None:
    desk.faces.clear()
    dialog, runner = _dialog(tk_root, desk)

    runner.run()

    assert dialog.card_buttons["face"].instate(["disabled"])
    assert dialog.card_buttons["pose"].instate(["!disabled"])
    texts = [
        str(child.cget("text"))
        for box in dialog.body.winfo_children()
        for child in box.winfo_children()
    ]
    assert "The PC has no face model." in texts
    dialog.destroy()


@pytest.mark.gui
def test_check_then_queue_sends_the_job(tk_root, desk) -> None:
    admitted: list[Any] = []
    jobs = SimpleNamespace(submit_njrs=lambda records, _policy: admitted.extend(records) or ["one"])
    dialog, runner = _dialog(tk_root, desk, jobs=jobs)
    runner.run()
    dialog.choose("face")
    runner.run()

    dialog.fields["steps"].set("22")
    assert dialog.settings()["steps"] == 22
    assert "cfg" not in dialog.settings()  # only what was changed is sent, as from the phone
    assert dialog.queue_button.instate(["disabled"])
    dialog.check()
    runner.run()
    assert dialog.queue_button.instate(["!disabled"])
    dialog.queue_job()
    dialog.queue_job()
    runner.run()

    assert len(admitted) == 1
    assert dialog.status.get() == "The new picture shows up in the inbox when it is done."
    dialog.destroy()


@pytest.mark.gui
def test_the_check_shows_the_warnings_of_the_job(tk_root, desk) -> None:
    dialog, runner = _dialog(tk_root, desk)
    runner.run()
    dialog.choose("face")
    runner.run()
    warning = PolicyWarning(code="c", subject="s", title="Slow", why="It takes long.")

    dialog._show_checked(SimpleNamespace(lines=("One line.",), warnings=(warning,)))

    assert dialog.details.cget("text").splitlines() == ["One line.", "Slow: It takes long."]
    dialog.destroy()


@pytest.mark.gui
def test_make_it_larger_opens_the_pcs_editor_for_this_picture(tk_root, desk) -> None:
    opened: list[Any] = []
    dialog, runner = _dialog(tk_root, desk, open_larger=opened.append)
    runner.run()

    dialog.choose("larger")

    assert opened == [desk.image]
    assert not dialog.winfo_exists()


@pytest.mark.gui
def test_review_has_the_button_and_it_opens_the_dialog_for_the_picture_shown(
    workflow, tmp_path, monkeypatch
) -> None:
    _controller, _repository, tab = workflow
    paths = images(tmp_path, 2)
    tab._set_selected_images(paths)
    opened: list[Any] = []
    monkeypatch.setattr(
        use_picture_dialog, "UsePictureDialog", lambda _master, **kwargs: opened.append(kwargs)
    )

    tab.use_picture_button.invoke()

    assert str(tab.use_picture_button.cget("text")) == "Use this picture..."
    assert [kwargs["source_path"] for kwargs in opened] == [paths[0]]


def test_change_a_part_closes_the_cards_and_opens_the_mask_editor_on_that_picture(
    tk_root, desk
) -> None:
    opened: list[Any] = []
    dialog, runner = _dialog(tk_root, desk, open_part=opened.append)
    runner.run()

    card = dialog.card_buttons["part"]
    assert str(card.cget("text")) == "Change a part"
    assert list(dialog.card_buttons)[-2:] == ["part", "larger"]
    card.invoke()

    assert opened == [desk.image]
    assert not dialog.winfo_exists() and not runner.held


@pytest.mark.gui
def test_review_hands_change_a_part_to_its_own_mask_editor(workflow, tmp_path, monkeypatch) -> None:
    _controller, _repository, tab = workflow
    paths = images(tmp_path, 2)
    tab._set_selected_images(paths)
    cards: list[Any] = []
    editors: list[Any] = []
    monkeypatch.setattr(
        use_picture_dialog, "UsePictureDialog", lambda _master, **kwargs: cards.append(kwargs)
    )
    monkeypatch.setattr(
        "src.gui.mask_editor_dialog.MaskEditorDialog",
        lambda _master, **kwargs: editors.append(kwargs),
    )

    tab.use_picture_button.invoke()
    cards[0]["open_part"](paths[1])

    assert [(e["source_path"], e["controller"]) for e in editors] == [
        (paths[1], tab.app_controller)
    ]


def test_numbers_are_read_as_the_form_types_them() -> None:
    assert parse_value({"kind": "seed"}, "random") == "random"
    assert parse_value({"kind": "integer"}, " 22 ") == 22
    assert parse_value({"kind": "number"}, "5.5") == 5.5
    with pytest.raises(ValueError):
        parse_value({"kind": "number"}, "many")
