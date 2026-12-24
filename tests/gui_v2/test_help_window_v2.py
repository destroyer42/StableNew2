"""HELP-WIKI HW-4: the PC's Help window, F1 and the guidance tick."""

from __future__ import annotations

import dataclasses
import tkinter as tk
from types import SimpleNamespace

import pytest

from src.gui import help_window_v2
from src.gui.app_state_v2 import AppStateV2
from src.gui.help_tooltip import MORE, attach_help, hover_text
from src.gui.help_window_v2 import HelpHost, HelpWindow
from src.gui.views.video_workflow_finish_panel_v2 import FinishOptionsPanel
from src.gui.widgets.action_explainer_panel_v2 import ActionExplainerContent, ActionExplainerPanel
from src.help_wiki import all_pages, get, page_of, pages

EVENT = SimpleNamespace()


@pytest.fixture
def host(tk_root, monkeypatch) -> HelpHost:
    """The pointer rests on nothing unless a test says so."""

    monkeypatch.setattr(tk_root, "winfo_containing", lambda *_args: None)
    monkeypatch.setattr(tk_root, "focus_get", lambda: None)
    return HelpHost(tk_root, AppStateV2())


@pytest.fixture
def opened(tk_root):
    links: list[str] = []
    window = HelpWindow(tk_root, AppStateV2(), open_link=links.append)
    yield window, links
    if window.winfo_exists():
        window.destroy()


def shown(window: HelpWindow) -> str:
    return window.text.get("1.0", "end")


def link(window: HelpWindow, words: str) -> int:
    for number in range(len(window._links)):
        start, end = window.text.tag_ranges(f"link-{number}")[:2]
        if window.text.get(start, end) == words:
            return number
    raise AssertionError(f"no link {words!r}")


def test_f1_on_deflicker_opens_its_page(tk_root, host, monkeypatch) -> None:
    panel = FinishOptionsPanel(tk_root, on_change=lambda: None)
    monkeypatch.setattr(tk_root, "winfo_containing", lambda *_args: panel.deflicker_check)
    monkeypatch.setattr(tk_root, "focus_get", lambda: panel.upscale_check)
    host._on_f1(EVENT)
    assert host.window is not None
    assert host.window.current == "video.deflicker"
    page = page_of("video.deflicker")
    assert page is not None
    text = shown(host.window)
    assert all(line in text for line in page.entry.lines)
    assert "What to expect" in text and "Checked 23 December 2026" in text


def test_f1_uses_the_focused_control_when_the_pointer_is_on_nothing(
    tk_root, host, monkeypatch
) -> None:
    panel = FinishOptionsPanel(tk_root, on_change=lambda: None)
    monkeypatch.setattr(tk_root, "winfo_containing", lambda *_args: tk_root)
    monkeypatch.setattr(tk_root, "focus_get", lambda: panel.deflicker_check)
    host._on_f1(EVENT)
    assert host.window is not None and host.window.current == "video.deflicker"


def test_f1_survives_a_combobox_list_under_the_pointer(tk_root, host, monkeypatch) -> None:
    def popdown(*_args):
        raise KeyError("popdown")

    monkeypatch.setattr(tk_root, "winfo_containing", popdown)
    host._on_f1(EVENT)
    assert host.window is not None and host.window.current is None


def test_f1_does_nothing_while_a_dialog_holds_the_grab(tk_root, host) -> None:
    dialog = tk.Toplevel(tk_root)
    dialog.wait_visibility()
    dialog.grab_set()
    try:
        host._on_f1(EVENT)
        assert host.window is None
    finally:
        dialog.grab_release()


def test_the_button_opens_one_window_and_f1_is_bound(tk_root, host) -> None:
    button = help_window_v2.ttk.Button(tk_root, text="Help")
    host.install(button)
    assert tk_root.bind_all("<F1>")
    button.invoke()
    first = host.window
    assert first is not None
    first.open_page("video.deflicker")
    button.invoke()
    assert host.window is first and first.current == "video.deflicker"
    first.destroy()
    button.invoke()
    assert host.window is not first
    last = host.window
    button.destroy()
    assert not tk_root.bind_all("<F1>")
    assert last is not None and not last.winfo_exists()


def test_related_pages_open_inside_and_back_returns(opened) -> None:
    window, links = opened
    assert window.back_button.instate(["disabled"])
    window.open_page("video.deflicker")
    window._links[link(window, get("video.smoothing").name)]()
    assert window.current == "video.smoothing"
    window.back_button.invoke()
    assert window.current == "video.deflicker"
    window._on_back_key(EVENT)
    assert window.current is None and window.back_button.instate(["disabled"])
    assert links == []


def test_outside_links_open_in_the_browser(opened) -> None:
    window, links = opened
    window.open_page("video.deflicker")
    row = page_of("video.deflicker").header["links"][0]
    window._links[link(window, row["title"])]()
    assert links == [row["url"]] and window.current == "video.deflicker"


def test_links_are_reached_and_followed_by_keyboard(opened) -> None:
    window, _links = opened
    window.open_page("video.deflicker")
    wanted = link(window, get("video.finishing").name)
    for _ in range(wanted + 1):
        assert window._step_link(1) == "break"
    window._follow_focused()
    assert window.current == "video.finishing"
    for _ in window._links:
        assert window._step_link(1) == "break"
    assert window._step_link(1) is None  # past the last link, Tab leaves the page


def test_search_lists_matches_and_opens_a_setting_on_its_page(opened) -> None:
    window, _links = opened
    window.search_var.set("deflicker strength")
    assert window.page_list.get_children() == ("video.deflicker.strength",)
    window._open_first(EVENT)
    assert window.current == "video.deflicker.strength"
    assert shown(window).startswith("Deflicker\n")
    window.search_var.set("zzzz")
    (row,) = window.page_list.get_children()
    window.page_list.selection_set(row)
    window._open_selected()
    assert window.current == "video.deflicker.strength"


def test_every_page_is_listed_under_its_area_and_can_be_drawn(opened) -> None:
    window, _links = opened
    areas = window.page_list.get_children()
    listed = [row for area in areas for row in window.page_list.get_children(area)]
    assert sorted(listed) == sorted(page.id for page in all_pages())
    assert "Video" in [window.page_list.item(area, "text") for area in areas]
    for help_id in listed:
        window.page_list.selection_set(help_id)
        window._open_selected()
        assert shown(window).startswith(get(help_id).name)


def test_a_broken_page_is_left_out(tmp_path, caplog) -> None:
    (tmp_path / "video").mkdir()
    (tmp_path / "video/broken.md").write_text("no header", encoding="utf-8")
    assert pages.load_pages(tmp_path) == {}
    assert "broken.md" in caplog.text


def test_the_tick_unfolds_the_panels_and_is_remembered(tk_root) -> None:
    state = AppStateV2()
    panel = ActionExplainerPanel(
        tk_root,
        content=ActionExplainerContent(title="T", summary="S", bullets=("b",)),
        app_state=state,
    )
    window = HelpWindow(tk_root, state)
    window.guidance_tick.invoke()
    assert state.help_mode_enabled is True and panel.is_expanded()
    window.destroy()
    again = HelpWindow(tk_root, state)
    assert again.guidance_var.get() is True
    again.guidance_tick.invoke()
    assert state.help_mode_enabled is False and not panel.is_expanded()
    state.set_help_mode_enabled(True)
    assert again.guidance_var.get() is True


def test_the_hover_offers_f1_only_when_the_page_says_more(tk_root, monkeypatch) -> None:
    assert hover_text("video.deflicker").endswith(MORE)
    assert hover_text("video.deflicker.strength").endswith(MORE)
    page = page_of("video.deflicker")
    bare = {key: page.header[key] for key in ("id", "name", "what", "where", "checked")}
    short = dataclasses.replace(page, header=bare, blocks=(), settings=())
    monkeypatch.setattr("src.gui.help_tooltip.page_of", lambda _help_id: short)
    assert MORE not in hover_text("video.deflicker")
    label = help_window_v2.ttk.Label(tk_root, text="x")
    assert attach_help(label, "video.deflicker") is not None
