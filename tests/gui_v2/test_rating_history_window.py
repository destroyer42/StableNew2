"""TO-RATE-HISTORY: the PC's "Rating History" window."""

from __future__ import annotations

import time
from tkinter import ttk
from typing import Any

from src.gui.views.rating_history_window import PAGE, RatingHistoryWindow


def _row(number: int, **changes: Any) -> dict[str, Any]:
    return {
        "task_id": f"set-{number:03d}",
        "title": f"Placeholder {number}",
        "sent_at": "2026-11-01T12:00:00Z",
        "answered_at": "",
        "items": 2,
        "status": "open",
        "outcome": "",
        **changes,
    }


def _settle(window: RatingHistoryWindow) -> None:
    deadline = time.monotonic() + 10
    while window._poll_id is not None:
        assert time.monotonic() < deadline, window.status_var.get()
        window.update()
        time.sleep(0.01)


def test_the_window_pages_and_searches(tk_root) -> None:
    said = _row(PAGE + 5, status="outcome", outcome="Recipe B is the default now.")
    found = [_row(number) for number in range(PAGE + 5)] + [said]
    window = RatingHistoryWindow(tk_root, lambda: found)
    _settle(window)
    assert window.status_var.get() == f"1 to {PAGE} of {PAGE + 6} sets"
    assert window.tree.set("set-000", "outcome") == "Not answered"
    assert window.newer_button.instate(["disabled"])

    window.older_button.invoke()
    assert len(window.tree.get_children()) == 6
    assert window.older_button.instate(["disabled"])

    window.search_var.set("recipe")
    assert window.tree.get_children() == (said["task_id"],)
    window.tree.selection_set(said["task_id"])
    window.update()
    assert "Recipe B is the default now." in window.detail_var.get()

    window.search_var.set("no such words")
    assert window.status_var.get() == "No set matches."
    window.destroy()


def test_records_that_cannot_be_read_are_said(tk_root) -> None:
    def broken() -> list[dict[str, Any]]:
        raise OSError("placeholder")

    window = RatingHistoryWindow(tk_root, broken)
    _settle(window)
    assert "could not be read" in window.status_var.get()
    window.destroy()


def test_the_button_opens_one_window(tk_root, monkeypatch, tmp_path) -> None:
    from src.gui.views import rating_history_window
    from src.gui.views.daily_ten_window import add_rating_buttons

    monkeypatch.setenv(
        "LOCALAPPDATA", str(tmp_path)
    )  # Linux has none, and the history lies below it
    monkeypatch.setattr(rating_history_window, "rows", lambda folder: [_row(1)])
    tab: Any = ttk.Frame(tk_root)
    add_rating_buttons(tab, tab)
    tab.rating_history_button.invoke()
    window = tab._rating_history_window
    _settle(window)
    tab.rating_history_button.invoke()
    assert tab._rating_history_window is window
    _settle(window)
    assert window.tree.get_children() == ("set-001",)
    tab.destroy()
