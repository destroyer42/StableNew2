from __future__ import annotations

import tkinter as tk
from pathlib import Path

from src.gui.app_state_v2 import AppStateV2
from src.gui.engine_settings_dialog import EngineSettingsDialog
from src.utils.config import ConfigManager


def _build_dialog(
    window: tk.Tk,
    config_manager: ConfigManager,
    *,
    content_visibility_mode: str = "nsfw",
    on_content_visibility_mode_change=None,
) -> EngineSettingsDialog:
    dialog = tk.Toplevel(window)
    frame = EngineSettingsDialog(
        dialog,
        config_manager=config_manager,
        content_visibility_mode=content_visibility_mode,
        on_content_visibility_mode_change=on_content_visibility_mode_change,
    )
    frame.pack(fill="both", expand=True)
    return frame


def test_engine_settings_dialog_collects_values(tmp_path: Path, tk_root: tk.Tk) -> None:
    config_manager = ConfigManager(tmp_path / "presets")
    dialog = _build_dialog(tk_root, config_manager)
    dialog._webui_base_url_var.set("http://example.org")
    dialog._webui_autostart_var.set(False)
    dialog._prompt_optimizer_vars["enabled"].set(False)

    values = dialog.collect_values()

    assert values["webui_base_url"] == "http://example.org"
    assert values["webui_autostart_enabled"] is False
    assert "output_dir" in values
    assert values["user_data_off_pc_dir"] == ""  # off until the owner names a folder
    assert values["kept_output_off_pc_enabled"] is False  # an update never starts this copy
    assert values["prompt_optimizer"]["enabled"] is False

    dialog.master.destroy()


def test_optimizer_save_preserves_unexposed_settings(tmp_path, tk_root):
    manager = ConfigManager(tmp_path / "presets")
    saved = {
        "allow_subject_anchor_boost": True,
        "subject_anchor_boost_min_chunk_count": 11,
        "opt_out_pipeline_names": ["adetailer"],
        "warn_on_large_chunk_count": False,
        "future_key": {"setting": "kept"},
    }
    manager.save_settings({"prompt_optimizer": saved})
    dialog = _build_dialog(tk_root, manager)
    dialog._prompt_optimizer_vars["enabled"].set(False)
    values = dialog.collect_values()["prompt_optimizer"]
    assert values["enabled"] is False
    for key, value in saved.items():
        assert values[key] == value
    dialog.master.destroy()


def test_engine_settings_dialog_restore_defaults(tmp_path: Path, tk_root: tk.Tk) -> None:
    config_manager = ConfigManager(tmp_path / "presets")
    dialog = _build_dialog(tk_root, config_manager)
    dialog._webui_base_url_var.set("http://custom")
    dialog.restore_defaults()

    defaults = config_manager.get_default_engine_settings()
    assert dialog._webui_base_url_var.get() == defaults["webui_base_url"]
    assert dialog._prompt_optimizer_vars["enabled"].get() == bool(
        defaults["prompt_optimizer"]["enabled"]
    )

    dialog.master.destroy()


def test_engine_settings_dialog_applies_content_visibility_mode_on_save(
    tmp_path: Path, tk_root: tk.Tk
) -> None:
    config_manager = ConfigManager(tmp_path / "presets")
    app_state = AppStateV2()
    dialog = _build_dialog(
        tk_root,
        config_manager,
        content_visibility_mode=app_state.content_visibility_mode,
        on_content_visibility_mode_change=app_state.set_content_visibility_mode,
    )
    dialog._webui_base_url_var.set("http://example.org")
    dialog._content_visibility_mode_var.set("sfw")

    dialog._handle_save()

    assert app_state.content_visibility_mode == "sfw"


def test_the_model_catalogue_folder_is_off_until_named_and_can_be_cleared(
    tmp_path, tk_root, monkeypatch
):
    manager = ConfigManager(tmp_path / "presets")
    dialog = _build_dialog(tk_root, manager)
    assert dialog.collect_values()["analytics_catalogue_source"] == ""
    monkeypatch.setattr(
        "src.gui.engine_settings_dialog.filedialog.askdirectory", lambda **_kw: str(tmp_path)
    )
    dialog._choose_catalogue_source()
    assert dialog.collect_values()["analytics_catalogue_source"] == str(tmp_path)
    monkeypatch.setattr("src.gui.engine_settings_dialog.filedialog.askdirectory", lambda **_kw: "")
    dialog._choose_catalogue_source()  # cancelled: the folder stays
    assert dialog._catalogue_source_var.get() == str(tmp_path)
    dialog.master.destroy()

    manager.update_settings({"analytics_catalogue_source": str(tmp_path)})
    dialog = _build_dialog(tk_root, manager)
    assert dialog._catalogue_source_var.get() == str(tmp_path)
    dialog._catalogue_source_var.set("")
    manager.update_settings(dialog.collect_values())
    assert manager.get_setting("analytics_catalogue_source") == ""
    dialog.master.destroy()
