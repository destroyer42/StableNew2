"""PC-CATCH-UP: the "To Rate" window and the window that answers one set (pictures only, no FFmpeg, no network)."""

# ruff: noqa: F811

from __future__ import annotations

import json
from pathlib import Path
from tkinter import ttk

import pytest

from src.app import rating_desk
from src.gui.views.rate_set_window import RateSetWindow
from src.gui.views.to_rate_window import ToRateWindow
from tests.app.test_review_gateway_ratings import Env
from tests.app.test_review_gateway_ratings_ranking import TASK, _register
from tests.gui_v2.edit_work_helpers import use_manual_registry


@pytest.fixture
def env(tmp_path: Path):
    environment = Env(tmp_path)
    yield environment
    environment.rig.close()


def _state(button) -> str:
    return str(button.cget("state"))


def _texts(widget) -> list[str]:
    found = []
    for child in widget.winfo_children():
        if "text" in child.keys():
            found.append(str(child.cget("text")))
        found += _texts(child)
    return found


def _window(tk_root, env: Env, **changes) -> ToRateWindow:
    options = {"open_file": lambda path: None, "open_daily": lambda: None, **changes}
    return ToRateWindow(tk_root, env.folder, **options)


def _begin(window: ToRateWindow, task_id: str, registry) -> RateSetWindow:
    window.tree.selection_set(task_id)
    window._buttons()
    window.rate_button.invoke()
    registry.run_all()
    assert window.rating is not None
    return window.rating


def test_a_blind_set_is_answered_and_tells_which_was_which_only_afterwards(
    tk_root, env: Env, monkeypatch
) -> None:
    registry = use_manual_registry(monkeypatch)
    env.register_pairs()
    env.step()
    shown: list[str] = []
    monkeypatch.setattr(
        "src.gui.widgets.video_preview_widget_v2.VideoPreviewWidget.show",
        lambda _self, path: shown.append(path),
    )
    opened: list[Path] = []
    window = _window(tk_root, env, open_file=opened.append)
    registry.run_all()
    assert "1 open set" in window.status_var.get()

    rating = _begin(window, "demo-pairs", registry)
    rating.full_button.invoke()
    said = " ".join(
        [rating.title(), rating.head_var.get(), rating.media_var.get(), *_texts(rating)]
    )
    for secret in ("arm-secret", "caseone", "p01_A", ".mp4", "private-eval"):
        assert secret not in said, secret
    assert shown and all("p01" not in path for path in (*shown, opened[0].name))
    assert _state(rating.submit_button) == "disabled"

    rating._give(("p01", ""), "motion_better", "A")
    rating.next_button.invoke()
    registry.run_all()
    rating._give(("p02", ""), "motion_better", "tie")
    assert _state(rating.submit_button) == "normal"
    rating.submit_button.invoke()
    registry.run_all()
    assert [row["motion_better"] for row in env.rows()] == ["A", "tie"]
    assert "arm-secret-x" in _texts(rating)
    assert window.tree.get_children() == () and "Nothing to rate now" in window.status_var.get()
    window.destroy()


def test_closing_keeps_the_answers_and_a_set_answered_elsewhere_is_said(
    tk_root, env: Env, monkeypatch
) -> None:
    registry = use_manual_registry(monkeypatch)
    _register(env)
    env.step()
    window = _window(tk_root, env)
    registry.run_all()
    rating = _begin(window, TASK, registry)
    assert rating._photo is not None  # the first picture is on screen
    rating.shown_var.set("D")
    rating._show_media()
    rating._give(("s01", "D"), "reject", "bad")
    rating._note_vars[0][1].set("a hard one")
    rating.destroy()
    registry.run_all()

    rating = _begin(window, TASK, registry)
    assert rating.answers.values[("s01", "D")] == {"reject": "bad"}
    assert rating.answers.notes[("s01", "")] == "a hard one"

    state = env.folder / "state" / f"{TASK}.json"
    state.write_text(json.dumps({"status": "done"}), encoding="utf-8")
    rating.submit()
    registry.run_all()
    assert "already answered" in rating.status_var.get() and not rating.finished
    window.destroy()


def test_sfw_mode_shows_nothing_and_takes_nothing(tk_root, env: Env, monkeypatch) -> None:
    registry = use_manual_registry(monkeypatch)
    _register(env)
    env.step()
    window = _window(tk_root, env, sfw=lambda: True)
    registry.run_all()
    rating = _begin(window, TASK, registry)
    assert rating._photo is None and "Hidden" in rating.media_var.get()
    assert _state(rating.full_button) == "disabled" and _state(rating.submit_button) == "disabled"
    window.destroy()


def test_todays_ten_opens_its_own_window_and_a_drawing_stays_on_the_phone(
    tk_root, env: Env, monkeypatch
) -> None:
    registry = use_manual_registry(monkeypatch)
    env.register_pairs()
    env.step()
    [one] = rating_desk.open_sets(env.folder)
    asked: list[bool] = []
    window = _window(tk_root, env, open_daily=lambda: asked.append(True))
    registry.run_all()
    for where, usable in ((rating_desk.DAILY, "normal"), (rating_desk.PHONE, "disabled")):
        window._show(([rating_desk.OpenSet(one.spec, where)], ""))
        window.tree.selection_set("demo-pairs")
        window._buttons()
        assert _state(window.rate_button) == usable
        window.rate_chosen()
    assert asked == [True] and window.rating is None
    window.destroy()


def test_a_drawing_set_gives_the_address_of_its_page_on_the_phone(
    tk_root, env: Env, monkeypatch
) -> None:
    registry = use_manual_registry(monkeypatch)
    env.register_pairs()
    env.step()
    [one] = rating_desk.open_sets(env.folder)
    address = [""]
    window = _window(tk_root, env, phone_address=lambda: address[0])
    registry.run_all()
    window.tree.selection_set("demo-pairs")
    window._buttons()
    assert _state(window.phone_button) == "disabled"  # it is answered here

    window._show(([rating_desk.OpenSet(one.spec, rating_desk.PHONE)], ""))
    window.tree.selection_set("demo-pairs")
    window._buttons()
    assert _state(window.phone_button) == "normal"
    window.phone_button.invoke()
    registry.run_all()
    assert "no address" in window.status_var.get()

    address[0] = "https://phone.example.test/"
    window.phone_button.invoke()
    registry.run_all()
    page = "https://phone.example.test/#/rate/demo-pairs"
    assert window.clipboard_get() == page and page in window.status_var.get()
    window.destroy()


def test_the_learning_tab_has_the_button(tk_root) -> None:
    from src.gui.views.daily_ten_window import add_rating_buttons

    tab = ttk.Frame(tk_root)
    add_rating_buttons(tab, tab)
    assert str(tab.to_rate_button.cget("text")) == "To Rate"
    tab.destroy()
