"""Four PC windows fit a 1366x768 screen: their action buttons are on it, the rest scrolls."""

from __future__ import annotations

import tkinter as tk
from types import SimpleNamespace

import pytest

from src.gui import screen_fit
from src.gui.mask_editor_dialog import MaskEditorDialog
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner
from src.gui.views.motion_batch_dialog import MotionBatchDialog
from src.gui.views.motion_conversion_dialog import MotionConversionDialog
from src.gui.views.video_eval_motion_review_window import VideoEvalMotionReviewWindow

#: A 1366x768 screen less a 40 pixel taskbar.
_AREA = (0, 0, 1366, 728)
_BOTTOM = _AREA[3]


class _Never(BackgroundWorkRunner):
    """Work is started and never finishes, so only the window itself is measured."""

    def __init__(self) -> None:
        super().__init__(spawn=lambda _name, _target: None, dispatch=lambda fn: fn())


@pytest.fixture(autouse=True)
def small_screen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(screen_fit, "work_area", lambda _widget: _AREA)


@pytest.fixture
def owner(tk_root: tk.Tk):
    """A window that is shown: a transient dialog of the hidden test root is never mapped."""

    window = tk.Toplevel(tk_root)
    window.update()
    yield window
    window.destroy()


def _buttons(widget: tk.Misc) -> dict[str, tk.Misc]:
    found: dict[str, tk.Misc] = {}
    for child in widget.winfo_children():
        if child.winfo_class() in ("TButton", "Button"):
            found[str(child.cget("text"))] = child
        found |= _buttons(child)
    return found


def _assert_on_screen(window: tk.Toplevel, *buttons: tk.Misc) -> None:
    window.update()
    assert window.winfo_height() <= _BOTTOM - 48
    top, bottom = window.winfo_rooty(), window.winfo_rooty() + window.winfo_height()
    for button in buttons:
        where = f"{button.cget('text')!r} in {window.winfo_class()} {window.title()!r}"
        assert button.winfo_ismapped(), where
        assert button.winfo_height() >= button.winfo_reqheight(), where
        assert top <= button.winfo_rooty(), where
        assert button.winfo_rooty() + button.winfo_height() <= bottom, where


@pytest.mark.gui
def test_batch_convert_motion_shows_its_action_buttons(owner, tmp_path) -> None:
    from tests.gui_v2.test_pr_vid_motion_356_batch_dialog import _env

    dialog = MotionBatchDialog(owner, ports=_env(tmp_path).ports, runner=_Never())
    try:
        dialog.warnings_label.configure(text="\n".join(["A long warning"] * 20))
        _assert_on_screen(
            dialog,
            dialog.sample_button,
            dialog.remaining_button,
            dialog.cancel_button,
            dialog.copy_button,
        )
    finally:
        dialog.destroy()


@pytest.mark.gui
def test_convert_motion_shows_its_action_buttons(owner, tmp_path, monkeypatch) -> None:
    from tests.gui_v2.test_pr_vid_motion_354_convert_dialog import _env

    env = _env(tmp_path, monkeypatch)
    dialog = MotionConversionDialog(owner, ports=env.session._ports, runner=_Never())
    try:
        _assert_on_screen(
            dialog,
            dialog.preview_button,
            dialog.convert_button,
            dialog.condition_button,
            dialog.cancel_button,
            dialog.copy_report_button,
            dialog.open_report_button,
            dialog.accept_button,
        )
    finally:
        dialog.destroy()


@pytest.mark.gui
def test_motion_review_shows_its_playback_buttons(tk_root, tmp_path) -> None:
    window = VideoEvalMotionReviewWindow(tk_root, run_dir=tmp_path, runner=_Never())
    try:
        buttons = _buttons(window)
        _assert_on_screen(window, buttons["|<"], buttons["<"], buttons[">"], buttons["Play"])
    finally:
        window.destroy()


@pytest.mark.gui
def test_mask_editor_shows_its_action_buttons(tk_root, tmp_path) -> None:
    editor = MaskEditorDialog(
        tk_root, source_path=tmp_path / "picture.png", controller=object(), runner=_Never()
    )
    try:
        buttons = _buttons(editor)
        _assert_on_screen(
            editor, editor.preview_button, editor.queue_button, buttons["Close"], buttons["Fit"]
        )
    finally:
        editor.destroy()
