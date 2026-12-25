"""ANALYTICS-1: the desktop Analytics tab, built from an invented catalogue file (never the private folder).

Real Tk widgets; the file read runs on a manual spawn so each step is deterministic. No network, backend or live app.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from src.analytics import model_catalogue as mc
from src.gui.view_contracts.background_work import WorkOutcome
from src.gui.views import analytics_tab_v2
from src.gui.views.analytics_tab_v2 import AnalyticsTabFrameV2
from tests.analytics.catalogue_fixture import merged

pytestmark = pytest.mark.gui


class Manual:
    def __init__(self) -> None:
        self.queue: list[Any] = []

    def spawn(self, name: str, target: Any) -> None:
        self.queue.append(target)

    def run_all(self) -> None:
        while self.queue:
            self.queue.pop(0)()


def make(tk_root: Any, path: Path, manual: Manual, **kw: Any) -> AnalyticsTabFrameV2:
    with patch.object(analytics_tab_v2, "pooled_spawn", lambda purpose: manual.spawn):
        tab = AnalyticsTabFrameV2(tk_root, catalogue_path=path, dispatch=lambda fn: fn(), **kw)
    tab.pack()
    return tab


def write(path: Path, doc: dict[str, Any] | None = None) -> Path:
    path.write_text(json.dumps(doc or merged()), encoding="utf-8")
    return path


def test_the_file_is_read_off_the_gui_thread_and_every_section_fills(
    tk_root: Any, tmp_path: Path
) -> None:
    manual = Manual()
    tab = make(tk_root, write(tmp_path / "c.json"), manual)
    assert (
        tab.doc is None and len(manual.queue) == 1
    )  # nothing read yet: the work waits on the worker
    manual.run_all()
    assert tab.doc is not None
    names = [tab.sections.tab(i, "text") for i in range(len(tab.sections.tabs()))]
    assert names == [
        "Overview",
        "Image",
        "Video",
        "AI gateway",
        "Feature matrix",
        "Things to test",
        "Gaps",
        "Next tests",
    ]
    assert "Read-only" in tab.status_var.get()
    overview = tab.overview_text.get("1.0", "end")
    assert "Fastest recorded warm run" in overview
    image = tab._area["image"]
    assert len(image["chart"]._bars) >= 2
    assert len(image["models"].tree.get_children()) == 1
    assert tab.tests_pane.tree.get_children()
    assert tab.gaps_pane.tree.get_children() and tab.unmatched_pane.tree.get_children()
    assert tab.matrix_canvas._view.cells


def test_clicking_a_bar_shows_settings_date_host_and_source(tk_root: Any, tmp_path: Path) -> None:
    manual = Manual()
    tab = make(tk_root, write(tmp_path / "c.json"), manual)
    manual.run_all()
    state = tab._area["image"]
    state["chart"].select_index(0)
    text = state["detail"].get()
    assert "Host:" in text and "Source:" in text and "Date:" in text


def test_host_filter_redraws_the_chart(tk_root: Any, tmp_path: Path) -> None:
    manual = Manual()
    tab = make(tk_root, write(tmp_path / "c.json"), manual)
    manual.run_all()
    state = tab._area["image"]
    all_bars = len(state["chart"]._bars)
    state["host"].current(state["host"].cget("values").index("48 GB"))
    tab._redraw_area("image")
    assert 0 < len(state["chart"]._bars) < all_bars
    assert all(b.host == "48 GB" for b in state["chart"]._bars)


def test_tables_sort_on_a_heading_click_and_filter_on_text(tk_root: Any, tmp_path: Path) -> None:
    manual = Manual()
    tab = make(tk_root, write(tmp_path / "c.json"), manual)
    manual.run_all()
    pane = tab._area["image"]["timings"]
    total = len(pane.tree.get_children())
    pane._sort_by("seconds")
    first = pane.tree.set(pane.tree.get_children()[0], "seconds")
    pane._sort_by("seconds")
    assert pane.tree.set(pane.tree.get_children()[0], "seconds") != first
    pane._text.set("zzz-nothing")
    assert len(pane.tree.get_children()) == 0
    pane._text.set("")
    assert len(pane.tree.get_children()) == total


def test_a_missing_file_shows_how_to_create_it(tk_root: Any, tmp_path: Path) -> None:
    manual = Manual()
    tab = make(tk_root, tmp_path / "absent.json", manual)
    manual.run_all()
    assert tab.doc is None
    assert "tools.model_catalogue.export" in tab.status_var.get()
    assert not tab.sections.winfo_ismapped() or tab._message_label.winfo_manager() == "pack"


def test_a_broken_or_newer_file_is_a_plain_message_not_a_crash(
    tk_root: Any, tmp_path: Path
) -> None:
    manual = Manual()
    path = tmp_path / "c.json"
    path.write_text("{oops", encoding="utf-8")
    tab = make(tk_root, path, manual)
    manual.run_all()
    assert tab.doc is None and "not valid JSON" in tab.status_var.get()
    newer = merged()
    newer["version"] = 7
    write(path, newer)
    tab.reload()
    manual.run_all()
    assert tab.doc is None and "version 7" in tab.status_var.get()


def test_reload_reads_the_file_again_and_recovers(tk_root: Any, tmp_path: Path) -> None:
    manual = Manual()
    path = tmp_path / "c.json"
    tab = make(tk_root, path, manual)
    manual.run_all()
    assert tab.doc is None
    write(path)
    tab.reload()
    assert str(tab.reload_button.cget("state")) == "disabled"
    manual.run_all()
    assert tab.doc is not None and str(tab.reload_button.cget("state")) == "normal"


def test_destroying_the_tab_before_the_worker_returns_is_quiet(
    tk_root: Any, tmp_path: Path
) -> None:
    manual = Manual()
    tab = make(tk_root, write(tmp_path / "c.json"), manual)
    assert manual.queue  # the read is still waiting
    before = tab.status_var.get()
    tab.destroy()
    manual.run_all()  # delivering to a closed tab must not raise
    assert tab.status_var.get() == before


def test_the_page_never_calls_a_controller(tk_root: Any, tmp_path: Path) -> None:
    class Trap:
        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"read-only page touched {name}")

    manual = Manual()
    tab = make(tk_root, write(tmp_path / "c.json"), manual, app_controller=Trap(), app_state=Trap())
    manual.run_all()
    assert tab.doc is not None
    assert mc.SCHEMA in json.dumps(tab.doc)


def test_a_missing_file_offers_engine_settings(tk_root: Any, tmp_path: Path) -> None:
    opened: list[bool] = []

    class Controller:
        def on_open_settings(self) -> None:
            opened.append(True)

    tab = AnalyticsTabFrameV2(
        tk_root,
        app_controller=Controller(),
        catalogue_path=tmp_path / "absent.json",
        autoload=False,
    )
    try:
        tab._loaded(WorkOutcome(value=mc.load_catalogue(tmp_path / "absent.json")))
        assert tab.settings_button.winfo_manager() == "pack"
        tab.settings_button.invoke()
        assert opened == [True]
    finally:
        tab.destroy()
