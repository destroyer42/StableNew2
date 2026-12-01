""" "Override pack configs with current stages" survives a restart; it is off only until first turned on."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.gui import sidebar_panel_v2
from src.gui.sidebar_panel_v2 import SidebarPanelV2
from src.services.ui_state_store import UIStateStore


def test_the_override_checkbox_is_restored_and_told_to_the_controller(
    tk_root: tk.Tk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = UIStateStore(tmp_path / "ui_state.json")
    monkeypatch.setattr(sidebar_panel_v2, "get_ui_state_store", lambda: store)
    monkeypatch.setattr(sidebar_panel_v2, "SIDEBAR_STATE_PATH", tmp_path / "sidebar_state.json")
    told: list[bool] = []

    def start() -> SidebarPanelV2:
        controller = SimpleNamespace(on_override_pack_config_changed=told.append)
        return SidebarPanelV2(tk_root, controller=controller)

    first = start()
    assert first.override_pack_config_var.get() is False and told == []
    first.override_pack_config_var.set(True)
    first._on_override_changed()
    first.destroy()

    told.clear()
    second = start()
    assert second.override_pack_config_var.get() is True and told == [True]
    second.override_pack_config_var.set(False)
    second._on_override_changed()
    second.destroy()

    third = start()
    assert third.override_pack_config_var.get() is False
    third.destroy()
