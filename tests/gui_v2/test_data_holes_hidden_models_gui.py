"""DATA-HOLES: the Base Generation Model list leaves hidden checkpoints out and its switch brings them back."""

from __future__ import annotations

import tkinter as tk

import pytest

from src.api.webui_resources import WebUIResource, WebUIResourceType
from src.assets import hidden_checkpoints as hidden
from src.assets.hidden_checkpoints import HiddenList, load_hidden, save_hidden
from src.gui.base_generation_panel_v2 import BaseGenerationPanelV2


@pytest.fixture
def tk_root(tmp_path, monkeypatch):
    monkeypatch.setenv("STABLENEW_SETTINGS_DIR", str(tmp_path / "settings"))
    hidden._cache.clear()
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tkinter not available: {exc}")
    root.withdraw()
    yield root
    root.destroy()


def _model(name: str) -> WebUIResource:
    return WebUIResource(type=WebUIResourceType.MODEL, name=name, display_name=name, raw={})


def test_hidden_checkpoints_leave_the_list_and_the_switch_and_selection_keep_them(tk_root):
    save_hidden(HiddenList({"dead": "never completed"}))
    models = [_model("good"), _model("dead")]
    panel = BaseGenerationPanelV2(tk_root, include_vae=False)

    panel.model_var.set("good")
    panel.apply_resource_update({"models": models})
    assert "dead" not in [internal for _display, internal in panel.model_choices()]
    assert panel._show_hidden_check.grid_info()
    assert str(panel._show_hidden_check.cget("text")) == "Show hidden checkpoints (1)"

    panel._show_hidden_var.set(True)
    panel._on_show_hidden_toggled()
    assert load_hidden().show_hidden and "dead" in [
        internal for _display, internal in panel.model_choices()
    ]

    panel._show_hidden_var.set(False)
    panel._on_show_hidden_toggled()
    panel.model_var.set("dead")  # a restored choice stays offered and selected
    panel.apply_resource_update({"models": models})
    assert panel.model_var.get() == "dead" and "dead" in [
        internal for _display, internal in panel.model_choices()
    ]
