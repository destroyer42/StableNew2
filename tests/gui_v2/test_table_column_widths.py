"""Job History column widths on a real Tk table: scroll bar, dragging, lock, reset, and what is saved."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import pytest

from src.gui.app_state_v2 import AppStateV2
from src.gui.job_history_panel_v2 import JobHistoryPanelV2
from src.gui.view_contracts.job_summary_contract import HISTORY_COLUMN_WIDTHS
from src.gui.widgets.table_column_widths import (
    MAX_WIDTH,
    MIN_WIDTH,
    STATE_KEY,
    TableColumnWidths,
    valid_widths,
)
from src.services.ui_state_store import UIStateStore, get_ui_state_store

DEFAULTS = {"one": 100, "two": 120, "three": 140}


@pytest.fixture
def store(tmp_path):
    return UIStateStore(tmp_path / "ui_state.json")


def _table(root, store, *, width: int = 200, table: str = "demo") -> TableColumnWidths:
    window = tk.Toplevel(root)
    window.geometry(f"{width}x240+20+20")
    frame = ttk.Frame(window)
    frame.pack(fill="both", expand=True)
    frame.rowconfigure(0, weight=1)
    frame.columnconfigure(0, weight=1)
    tree = ttk.Treeview(frame, columns=tuple(DEFAULTS), show="headings", height=4)
    for column in DEFAULTS:
        tree.heading(column, text=column)
    tree.grid(row=0, column=0, sticky="nsew")
    widths = TableColumnWidths(tree, table, DEFAULTS, scroll_row=1, controls_row=2, store=store)
    window.update()
    assert tree.winfo_ismapped()
    return widths


def _shown(widths: TableColumnWidths) -> dict[str, int]:
    return {column: int(widths.tree.column(column, "width")) for column in widths.defaults}


def _border(widths: TableColumnWidths, column: str) -> int:
    """The x of the right border of ``column`` in the table as it is scrolled now."""

    names = list(widths.defaults)
    shown = _shown(widths)
    offset = round(float(widths.tree.xview()[0]) * sum(shown.values()))
    return sum(shown[name] for name in names[: names.index(column) + 1]) - offset - 1


def _drag(widths: TableColumnWidths, column: str, by: int) -> None:
    tree = widths.tree
    x = _border(widths, column)
    assert str(tree.identify_region(x, 6)) == "separator"
    tree.event_generate("<Button-1>", x=x, y=6)
    for step in (by // 2, by):
        tree.event_generate("<B1-Motion>", x=x + step, y=6)
    tree.event_generate("<ButtonRelease-1>", x=x + by, y=6)
    tree.update()


def test_a_drag_moves_only_its_own_column_and_is_saved(tk_root, store) -> None:
    widths = _table(tk_root, store, width=600)
    _drag(widths, "two", 45)
    assert _shown(widths) == {"one": 100, "two": 165, "three": 140}
    assert store.load_state()[STATE_KEY]["demo"]["widths"] == _shown(widths)


def test_a_column_shrinks_to_a_sliver_that_can_be_grabbed_again(tk_root, store) -> None:
    widths = _table(tk_root, store, width=600)
    _drag(widths, "one", -300)
    assert _shown(widths) == {"one": MIN_WIDTH, "two": 120, "three": 140}
    _drag(widths, "one", 30)
    assert _shown(widths)["one"] == MIN_WIDTH + 30


def test_resizing_the_window_leaves_the_widths_alone(tk_root, store) -> None:
    widths = _table(tk_root, store, width=200)
    for size in ("700x240", "150x240"):
        widths.tree.winfo_toplevel().geometry(size)
        widths.tree.update()
        assert _shown(widths) == DEFAULTS


def test_the_scroll_bar_shows_only_when_the_columns_do_not_fit(tk_root, store) -> None:
    narrow = _table(tk_root, store, width=200)
    assert narrow.bar.winfo_ismapped()
    assert not _table(tk_root, store, width=600, table="other").bar.winfo_ismapped()
    narrow.tree.xview_moveto(1.0)
    narrow.tree.update()
    assert float(narrow.tree.xview()[1]) == pytest.approx(1.0)
    assert narrow.tree.identify_column(narrow.tree.winfo_width() - 10) == "#3"


def test_saved_widths_and_lock_come_back_without_widening_the_window(tk_root, store) -> None:
    saved = {"one": 700, "two": 25, "three": 140}
    store.save_state({STATE_KEY: {"demo": {"widths": saved, "locked": True}}})
    widths = _table(tk_root, store)
    assert _shown(widths) == saved
    assert widths.locked
    assert widths.tree.winfo_reqwidth() < 700  # the panes beside the table keep their room


def test_locked_widths_cannot_be_dragged_or_reset(tk_root, store) -> None:
    widths = _table(tk_root, store, width=600)
    _drag(widths, "one", 20)
    widths.lock_check.invoke()
    assert store.load_state()[STATE_KEY]["demo"]["locked"] is True
    _drag(widths, "one", 50)
    widths.reset()
    assert str(widths.reset_button.cget("state")) == "disabled"
    assert _shown(widths) == {**DEFAULTS, "one": 120}
    widths.lock_check.invoke()
    _drag(widths, "one", 10)
    assert _shown(widths)["one"] == 130


def test_reset_returns_to_the_defaults_and_saves_them(tk_root, store) -> None:
    widths = _table(tk_root, store, width=600)
    _drag(widths, "three", 60)
    widths.reset_button.invoke()
    widths.tree.update()
    assert _shown(widths) == DEFAULTS
    assert store.load_state()[STATE_KEY]["demo"] == {"widths": DEFAULTS, "locked": False}


@pytest.mark.parametrize(
    "bad", ["90", None, True, -5, 0, MIN_WIDTH - 1, MAX_WIDTH + 1, float("nan"), float("inf"), []]
)
def test_a_bad_saved_width_falls_back_for_that_column_only(bad) -> None:
    assert valid_widths({"one": bad, "two": 77, "gone": 50}, DEFAULTS) == {**DEFAULTS, "two": 77}


@pytest.mark.parametrize("tables", [None, "text", [1], {"demo": 3}, {"demo": {"widths": "x"}}])
def test_an_unusable_saved_entry_gives_the_defaults(tk_root, store, tables) -> None:
    store.save_state({STATE_KEY: tables})
    widths = _table(tk_root, store)
    assert _shown(widths) == DEFAULTS
    assert not widths.locked


def test_saving_keeps_other_tables_and_other_state(tk_root, store) -> None:
    other = {"widths": {"a": 50}, "locked": True}
    store.save_state({"svd": {"keep": 1}, STATE_KEY: {"other": other}})
    _drag(_table(tk_root, store, width=600), "one", 15)
    state = store.load_state()
    assert state["svd"] == {"keep": 1}
    assert state[STATE_KEY]["other"] == other


def test_open_copies_of_a_table_follow_each_other(tk_root, store) -> None:
    first, second = _table(tk_root, store, width=600), _table(tk_root, store, width=600)
    _drag(first, "one", 33)
    first.lock_check.invoke()
    assert _shown(second) == _shown(first) == {**DEFAULTS, "one": 133}
    assert second.locked
    second.tree.winfo_toplevel().destroy()
    first.lock_check.invoke()  # a closed copy is no trouble
    assert not first.locked


def test_every_job_history_column_can_be_reached_in_a_narrow_pane(tk_root) -> None:
    window = tk.Toplevel(tk_root)
    window.geometry("420x900+20+20")
    panel = JobHistoryPanelV2(window, app_state=AppStateV2())
    panel.pack(fill="both", expand=True)
    window.update()
    widths = panel.column_widths
    assert _shown(widths) == HISTORY_COLUMN_WIDTHS
    assert widths.bar.winfo_ismapped()
    panel.history_tree.xview_moveto(1.0)
    window.update()
    right = panel.history_tree.identify_column(panel.history_tree.winfo_width() - 10)
    assert panel.history_tree.column(right, "id") == "name"
    panel.history_tree.xview_moveto(0.0)
    window.update()
    _drag(widths, "time", -300)
    assert _shown(widths) == {**HISTORY_COLUMN_WIDTHS, "time": MIN_WIDTH}
    saved = get_ui_state_store().load_state()[STATE_KEY]["job_history"]
    assert saved["widths"]["time"] == MIN_WIDTH
    window.destroy()
