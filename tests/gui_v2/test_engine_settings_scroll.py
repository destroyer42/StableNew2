"""The Engine Settings window scrolls: at any height every section and button can be reached and none overlap."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace

import pytest

from src.gui.engine_settings_dialog import IMAGE_BACKEND_HELP, EngineSettingsDialog
from src.gui.widgets import scrollable_frame_v2
from src.utils.config import ConfigManager

_PINNED = ("Restore Defaults", "Cancel", "Save & Close")


def _descendants(widget: tk.Misc):
    for child in widget.winfo_children():
        yield child
        yield from _descendants(child)


def _open(tk_root: tk.Tk, tmp_path, height: int) -> tuple[tk.Toplevel, EngineSettingsDialog]:
    window = tk.Toplevel(tk_root)
    dialog = EngineSettingsDialog(
        window,
        config_manager=ConfigManager(str(tmp_path / "settings.json")),
        status_text="disconnected",
        mac_pilot_desk=object(),
    )
    dialog.pack(fill="both", expand=True)
    window.geometry(f"900x{height}+0+0")
    tk_root.update()
    return window, dialog


def _parts(dialog: EngineSettingsDialog) -> dict[str, tk.Misc]:
    parts: dict[str, tk.Misc] = {}
    for widget in _descendants(dialog):
        if isinstance(widget, ttk.LabelFrame | ttk.Button):
            parts[str(widget.cget("text"))] = widget
    return parts


def _box(widget: tk.Misc) -> tuple[int, int, int, int]:
    x, y = widget.winfo_rootx(), widget.winfo_rooty()
    return x, y, x + widget.winfo_width(), y + widget.winfo_height()


def _clip(box, bounds):
    left, top = max(box[0], bounds[0]), max(box[1], bounds[1])
    right, bottom = min(box[2], bounds[2]), min(box[3], bounds[3])
    return (left, top, right, bottom) if right > left and bottom > top else None


def _scroll_frame(widget: tk.Misc):
    node = widget.master
    while node is not None and not isinstance(node, scrollable_frame_v2.ScrollableFrame):
        node = node.master
    return node


def _visible(widget: tk.Misc, window: tk.Misc):
    """The part of ``widget`` a person can see: clipped to the window and to the scroll viewport."""

    box = _clip(_box(widget), _box(window))
    frame = _scroll_frame(widget)
    if box is not None and frame is not None:
        box = _clip(box, _box(frame))
    return box


def _nested(a: tk.Misc, b: tk.Misc) -> bool:
    return str(a).startswith(f"{b}.") or str(b).startswith(f"{a}.")


def _assert_no_overlap(window: tk.Misc, parts: dict[str, tk.Misc]) -> None:
    boxes = {name: _visible(widget, window) for name, widget in parts.items()}
    names = [name for name, box in boxes.items() if box is not None]
    for index, first in enumerate(names):
        for second in names[index + 1 :]:
            if not _nested(parts[first], parts[second]):
                assert _clip(boxes[first], boxes[second]) is None, f"{first} overlaps {second}"


def test_at_height_700_everything_can_be_reached_and_nothing_overlaps(tk_root, tmp_path) -> None:
    window, dialog = _open(tk_root, tmp_path, 700)
    try:
        before = dialog.collect_values()
        parts = _parts(dialog)
        assert {"Video runtime (ComfyUI)", "Use managed install", "Clear launch command"} <= set(
            parts
        )
        assert {"Review reasons and lanes…", "Mac pilot…", *_PINNED} <= set(parts)
        for name, widget in parts.items():
            frame = _scroll_frame(widget)
            if frame is not None:
                frame.reveal(widget)
                tk_root.update()
            box = _visible(widget, window)
            assert box is not None, f"{name} cannot be reached"
            # All of it fits, unless it is a section taller than the viewport.
            limit = frame.winfo_height() if frame is not None else window.winfo_height()
            assert box[3] - box[1] >= min(widget.winfo_height(), limit) - 1, f"{name} is cut off"
            _assert_no_overlap(window, parts)
            for pinned in _PINNED:
                assert _visible(parts[pinned], window) == _box(parts[pinned]), f"{pinned} hidden"
        assert dialog.collect_values() == before
    finally:
        window.destroy()


def test_the_wheel_scrolls_without_changing_a_value(tk_root, tmp_path, monkeypatch) -> None:
    window, dialog = _open(tk_root, tmp_path, 700)
    try:
        before = dialog.collect_values()
        frame = dialog._scroll  # noqa: SLF001
        router = frame._wheel_router  # noqa: SLF001
        start = frame._canvas.yview()[0]  # noqa: SLF001
        for widget in _descendants(frame.inner):
            if not isinstance(widget, ttk.Entry | ttk.Radiobutton | ttk.Checkbutton):
                continue
            monkeypatch.setattr(tk.Misc, "winfo_containing", lambda *_a, w=widget: w)
            widget.event_generate("<MouseWheel>", delta=-120)
            router._dispatch(SimpleNamespace(x_root=0, y_root=0), 1)  # noqa: SLF001
        tk_root.update()
        assert frame._canvas.yview()[0] > start  # noqa: SLF001
        assert dialog.collect_values() == before
    finally:
        window.destroy()


def test_focus_video_runtime_scrolls_its_section_into_view(tk_root, tmp_path) -> None:
    window, dialog = _open(tk_root, tmp_path, 500)
    try:
        section = _parts(dialog)["Video runtime (ComfyUI)"]
        assert _visible(section, window) is None
        dialog.focus_video_runtime("why")
        tk_root.update()
        box = _visible(section, window)
        assert box is not None and box[3] - box[1] >= min(section.winfo_height(), 300)
    finally:
        window.destroy()


@pytest.mark.parametrize("area_height", [700, 1400])
def test_window_is_never_taller_than_the_usable_screen(
    tk_root, tmp_path, monkeypatch, area_height
) -> None:
    monkeypatch.setattr("src.gui.screen_fit.work_area", lambda _w: (0, 0, 1280, area_height))
    window, dialog = _open(tk_root, tmp_path, 400)
    try:
        _width, height = dialog.natural_size()
        dialog.pack_fitted(tk_root)
        tk_root.update()
        asked = int(window.geometry().split("+")[0].split("x")[1])
        assert asked <= min(height, area_height - 48)
        assert window.minsize()[1] <= asked
        assert all(window.resizable())
    finally:
        window.destroy()


def test_the_backend_note_no_longer_sends_img2img_to_forge() -> None:
    assert "img2img for SDXL" in IMAGE_BACKEND_HELP
    assert "img2img and upscale need Forge" not in IMAGE_BACKEND_HELP


def test_the_backend_note_names_what_comfyui_runs() -> None:
    for name in ("Qwen-Image", "FLUX.2 Klein 4B", "Qwen Image Edit", "Ideogram 4.6", "ADetailer"):
        assert name in IMAGE_BACKEND_HELP
    assert "need Forge" in IMAGE_BACKEND_HELP
