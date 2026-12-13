"""AUDIT-22D: "Ask AI which to do first" in the real dialog, with a fake AI service."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from src.learning.next_test_pick import NextTestPicks
from tests.gui_v2.test_next_test_surface_830 import make_window, select_first, wait_idle
from tests.learning_v2.intelligence_fixtures_830 import run
from tests.learning_v2.next_test_pick_fakes import REASON, FakeAi


@pytest.fixture
def report(tmp_path):
    return run(tmp_path)[0]


@pytest.fixture
def opened(tk_root, monkeypatch, report):
    """The Model Evidence window with the next-test dialog open over a fake AI service."""
    picks, ai = NextTestPicks(), FakeAi()
    monkeypatch.setattr("src.gui.views.next_test_ai_host.PICKS", picks)
    monkeypatch.setattr("src.gui.views.next_test_ai_host.derive", lambda c, s: report)
    monkeypatch.setattr("src.gui.views.model_evidence_window.assess_model", lambda c, s: report)
    controller = SimpleNamespace(app_controller=SimpleNamespace(ai_assist=ai))
    owner, window = make_window(tk_root, {"learning_controller": controller})
    select_first(tk_root, window)
    window._capture_planning_inputs = lambda *_row: ("inputs",)
    window._context = lambda _inputs: "context"
    window._test_next()
    wait_idle(tk_root, window)
    yield SimpleNamespace(window=window, owner=owner, ai=ai, picks=picks, report=report)
    window._close()


def titles(dialog):
    return [dialog.choices.item(item, "text") for item in dialog.choices.get_children()]


def pump(root, done, seconds=3.0):
    deadline = time.monotonic() + seconds
    while not done() and time.monotonic() < deadline:
        root.update()
        time.sleep(0.01)
    assert done()


def test_one_press_sends_one_request_and_marks_one_card_only(tk_root, opened):
    dialog = opened.window._next_dialog
    before = titles(dialog)
    assert not opened.ai.sent  # opening sends nothing
    assert dialog.ask_button.cget("text") == "Ask AI which to do first"

    dialog.ask_button.invoke()
    assert len(opened.ai.sent) == 1
    assert str(dialog.ask_button.cget("state")) == "disabled"
    assert str(dialog.open_button.cget("state")) == "normal"  # still usable
    opened.ai.reply()
    pump(tk_root, lambda: dialog.pick is not None)

    after = titles(dialog)
    assert sum("AI's pick" in title for title in after) == 1
    assert [title.replace("AI's pick · ", "") for title in after] == before
    shown = dialog.card_text.get("1.0", "end")
    assert "in the model's own words" in shown and REASON in shown and "Preview" in shown
    assert dialog.choices.selection() == ("0",) and opened.owner.calls == []
    assert str(dialog.ask_button.cget("state")) == "normal"


def test_closing_the_dialog_loses_nothing_and_reopening_sends_nothing(tk_root, opened):
    window = opened.window
    window._next_dialog.ask_button.invoke()
    window._next_dialog.close()
    opened.ai.reply()
    pump(tk_root, lambda: opened.picks.pick_for(opened.report) is not None)

    window._test_next()
    wait_idle(tk_root, window)

    assert any("AI's pick" in title for title in titles(window._next_dialog))
    assert len(opened.ai.sent) == 1


def test_a_refusal_is_said_in_the_dialog_which_works_as_before(tk_root, opened):
    opened.ai.unavailable = "Generation is running."
    dialog = opened.window._next_dialog
    dialog.ask_button.invoke()

    assert dialog.message.get() == "Generation is running." and not opened.ai.sent
    assert dialog.pick is None and str(dialog.open_button.cget("state")) == "normal"
    assert str(dialog.ask_button.cget("state")) == "normal"


def test_a_stale_dialog_cannot_ask(tk_root, opened):
    dialog = opened.window._next_dialog
    dialog.mark_stale("The selected model changed.")
    dialog._ask()

    assert str(dialog.ask_button.cget("state")) == "disabled" and not opened.ai.sent
