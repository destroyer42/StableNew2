"""EYE-REPAIR-PASS on the PC: the ADetailer card's Eyes tab, and Review's dialog."""

# ruff: noqa: F811, F401  (the Review batch fixtures are reused from test_review_batch_200)

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from src.gui import eye_repair_dialog
from src.gui.eye_repair_dialog import EyeRepairDialog
from src.gui.stage_cards_v2.adetailer_stage_card_v2 import ADetailerStageCardV2
from src.pipeline import eye_repair
from tests.gui_v2.test_review_batch_200 import images, workflow
from tests.gui_v2.test_review_use_picture import Held

KEYS = {
    eye_repair.KEY,
    eye_repair.STRENGTH_KEY,
    eye_repair.PROMPT_KEY,
    eye_repair.NEGATIVE_KEY,
}


@pytest.mark.gui
def test_an_untouched_card_saves_nothing_new_and_shows_the_standard_words(tk_root) -> None:
    card = ADetailerStageCardV2(tk_root)
    assert not KEYS & set(card.to_config_dict())
    assert card.eyes.text_vars[eye_repair.PROMPT_KEY].get() == eye_repair.DEFAULT_PROMPT
    assert "Eye repair: off" in card.effective_summary()


@pytest.mark.gui
def test_the_switch_strength_and_texts_are_saved_and_loaded(tk_root) -> None:
    card = ADetailerStageCardV2(tk_root)
    card.eyes.enabled_var.set(True)
    card.eyes.strength_var.set(0.35)
    card.eyes.text_vars[eye_repair.PROMPT_KEY].set("green eyes")
    saved = card.to_config_dict()
    assert {key: saved[key] for key in KEYS & set(saved)} == {
        eye_repair.KEY: True,
        eye_repair.STRENGTH_KEY: 0.35,
        eye_repair.PROMPT_KEY: "green eyes",
    }
    other = ADetailerStageCardV2(tk_root)
    other.load_from_dict(saved)
    assert other.to_config_dict() == saved
    other.load_from_dict({"adetailer_confidence": 0.4})  # a saved setup from before the repair
    assert not KEYS & set(other.to_config_dict())


@pytest.mark.gui
def test_with_only_the_eyes_on_the_card_does_not_say_that_nothing_runs(tk_root) -> None:
    card = ADetailerStageCardV2(tk_root)
    card.enable_face_pass_var.set(False)
    card.enable_hands_pass_var.set(False)
    assert "No correction will run" in card.effective_summary()
    card.eyes.enabled_var.set(True)
    assert "No correction will run" not in card.effective_summary()


@pytest.mark.gui
def test_the_tab_hides_for_other_models_but_never_while_it_is_on(tk_root) -> None:
    card = ADetailerStageCardV2(tk_root)

    def state(fits: bool) -> str:
        card.eyes.show(fits)
        return str(card._notebook.tab(card.eyes.frame, "state"))

    assert (state(True), state(False), state(True)) == ("normal", "hidden", "normal")
    card.eyes.enabled_var.set(True)
    assert state(False) == "normal"


def _dialog(tk_root: Any, tmp_path: Any, submitted: Any) -> tuple[EyeRepairDialog, Held]:
    runner = Held()
    controller = SimpleNamespace(
        build_reprocess_config=lambda stages: {"adetailer": {"stages": stages}},
        submit_review_reprocess_batch=submitted,
    )
    dialog = EyeRepairDialog(
        tk_root, source_path=tmp_path / "a.png", controller=controller, runner=runner
    )
    return dialog, runner


@pytest.mark.gui
def test_queue_sends_the_strength_and_the_words(tk_root, tmp_path, monkeypatch) -> None:
    asked: list[Any] = []
    monkeypatch.setattr(
        eye_repair_dialog,
        "prepare_eye_repair",
        lambda _controller, path, fallback, **more: asked.append((path, fallback, more)) or "job",
    )
    sent: list[Any] = []
    dialog, runner = _dialog(tk_root, tmp_path, lambda preview: sent.append(preview) or 1)
    dialog.strength_var.set(0.4)
    dialog.words.insert("end", ", green")
    dialog.queue_job()
    assert not asked and dialog.queue_button.instate(["disabled"])  # not on the UI thread
    runner.run()
    [(path, fallback, more)] = asked
    assert path.name == "a.png" and fallback == {"adetailer": {"stages": ["adetailer"]}}
    assert more["strength"] == 0.4 and more["prompt"].endswith("sharp, green")
    assert sent == ["job"] and dialog.status.get().startswith("Queued.")
    dialog.destroy()


@pytest.mark.gui
def test_a_refusal_and_a_wrong_number_say_why_and_queue_nothing(
    tk_root, tmp_path, monkeypatch
) -> None:
    def refuse(*_args: Any, **_more: Any) -> Any:
        raise ValueError(f"{eye_repair.NOT_SDXL}.")

    monkeypatch.setattr(eye_repair_dialog, "prepare_eye_repair", refuse)
    sent: list[Any] = []
    dialog, runner = _dialog(tk_root, tmp_path, sent.append)
    dialog.queue_job()
    runner.run()
    assert dialog.status.get() == f"Not queued. {eye_repair.NOT_SDXL}."
    dialog.strength_var.set(3)
    dialog.queue_job()
    assert "from 0.05 to 1" in dialog.status.get() and not runner.held and not sent
    dialog.destroy()


@pytest.mark.gui
def test_review_offers_it_for_the_picture_shown(workflow, monkeypatch) -> None:
    from src.gui.views.review_picture_actions_v2 import open_eye_repair

    _controller, _repository, tab = workflow
    menu = tab.edit_image_menu
    labels = [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)]
    assert "Repair eyes..." in labels
    opened: list[Any] = []
    monkeypatch.setattr(
        eye_repair_dialog, "EyeRepairDialog", lambda _tab, **more: opened.append(more)
    )
    monkeypatch.setattr(tab, "_shown_tool_path", lambda _title: "shown.png")
    monkeypatch.setattr(tab, "app_controller", SimpleNamespace())
    open_eye_repair(tab)
    assert opened[0]["source_path"] == "shown.png"
