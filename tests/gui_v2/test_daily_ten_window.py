"""LEARNING-DAILY-TEN: the PC's "Today's ten" window."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from src.gui.views.daily_ten_window import DailyTenWindow
from src.review.review_scores import OVERALL
from tests.learning.daily_ten_samples import Rig


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


def _settle(window: DailyTenWindow) -> None:
    deadline = time.monotonic() + 10
    while window._working:
        assert time.monotonic() < deadline, window.status_var.get()
        window.update()
        time.sleep(0.01)


def _state(button) -> str:
    return str(button.cget("state"))


def test_rate_the_day_and_close_it(tk_root, rig: Rig) -> None:
    rig.add(3)
    window = DailyTenWindow(tk_root, rig.daily)
    _settle(window)
    assert window.status_var.get() == "Picture 1 of 3; 0 rated."
    assert window._photo is not None
    assert _state(window.save_button) == "disabled"

    window._scores[OVERALL].set("4")
    window._buttons()
    assert _state(window.save_button) == "normal"
    window.save()
    _settle(window)
    assert window.status_var.get() == "Picture 2 of 3; 1 rated."

    window.previous_button.invoke()
    _settle(window)
    assert "This one is rated" in window.status_var.get()
    assert not window._scores

    window.finish_button.invoke()
    _settle(window)
    assert window.status_var.get() == "Nothing to rate now."
    window.destroy()


def test_the_switch_stops_the_daily_set(tk_root, rig: Rig) -> None:
    window = DailyTenWindow(tk_root, rig.daily)
    _settle(window)
    window.switch.invoke()
    _settle(window)
    assert not rig.again().enabled()
    assert "off" in window.status_var.get()
    window.destroy()


def test_no_set_is_made_while_a_job_runs_and_sfw_hides_the_picture(tk_root, rig: Rig) -> None:
    rig.add(2)
    window = DailyTenWindow(tk_root, rig.daily, busy=lambda: True, sfw=lambda: True)
    _settle(window)
    assert window._view.items == ()
    rig.daily.step(busy=False)
    window.reload()
    _settle(window)
    assert len(window._view.items) == 2 and window._photo is None
    window.destroy()


def test_an_item_rated_on_the_other_side_meanwhile_says_so(tk_root, rig: Rig) -> None:
    rig.add(2)
    window = DailyTenWindow(tk_root, rig.daily)
    _settle(window)
    rig.again().rate(window._view.task_id, window._item_id, {OVERALL: 5})
    window._scores[OVERALL].set("1")
    window.save()
    _settle(window)
    assert "already rated" in window.status_var.get()
    assert "1 rated" in window.status_var.get()
    window.destroy()


def test_the_learning_tab_button_opens_one_window(tk_root, rig: Rig, monkeypatch) -> None:
    from tkinter import ttk

    from src.app import daily_ten_source
    from src.gui.views.daily_ten_window import add_rating_buttons

    monkeypatch.setattr(daily_ten_source, "daily_ten_of", lambda app, records=None: rig.daily)
    tab = ttk.Frame(tk_root)
    add_rating_buttons(tab, tab)
    tab.daily_ten_button.invoke()
    window = tab._daily_ten_window
    _settle(window)
    tab.daily_ten_button.invoke()
    assert tab._daily_ten_window is window
    _settle(window)
    tab.destroy()


def test_a_set_that_cannot_be_read_is_said_and_the_window_stays_usable(tk_root, rig: Rig) -> None:
    rig.daily.set_enabled(True)
    (rig.folder / "daily_ten" / "state.json").write_text("{", encoding="utf-8")
    window = DailyTenWindow(tk_root, rig.daily)
    _settle(window)
    assert window.status_var.get() == "This did not work. Try again."
    assert _state(window.switch) == "normal"
    window.destroy()


def test_an_empty_window_says_why_no_other_set_is_there(tk_root, rig: Rig) -> None:
    window = DailyTenWindow(tk_root, rig.daily, phone_sets=lambda: "No set is prepared.")
    _settle(window)
    assert window.status_var.get() == "Nothing to rate now. Other sets: No set is prepared."
    window.destroy()


def test_the_prompt_stands_beside_the_picture_and_sfw_hides_it(tk_root, rig: Rig) -> None:
    rig.add(1, prompt="a lighthouse at dusk")
    hidden = [False]
    window = DailyTenWindow(tk_root, rig.daily, sfw=lambda: hidden[0])
    _settle(window)
    assert window.asked_text.get("1.0", "end-1c") == "Prompt: a lighthouse at dusk"
    assert window.asked_frame.winfo_manager() == "pack"
    assert str(window.asked_text.cget("state")) == "disabled"
    hidden[0] = True
    window.reload()
    _settle(window)
    assert window.asked_text.get("1.0", "end-1c") == ""
    assert window.asked_frame.winfo_manager() == ""
    window.destroy()
