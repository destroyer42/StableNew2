from __future__ import annotations

from unittest.mock import patch

from src.controller.webui_connection_controller import WebUIConnectionState
from src.gui.api_status_panel import APIStatusPanel


def test_api_status_panel_updates_without_forcing_idle_flush(tk_root) -> None:
    panel = APIStatusPanel(tk_root)
    panel.pack()

    with patch.object(panel, "update_idletasks", wraps=panel.update_idletasks) as idle_spy:
        panel.set_webui_state(WebUIConnectionState.READY)

    assert panel.status_label.cget("text") == "WebUI: Ready"
    assert idle_spy.called is False


def test_panel_shows_real_forge_and_comfy_state_with_reason_on_hover(tk_root) -> None:
    from src.controller.backend_status import BackendStatus

    panel = APIStatusPanel(tk_root)
    panel.pack()
    forge = BackendStatus(
        "Forge: stopped for ComfyUI job",
        "gray",
        "Stopped on purpose to free the GPU.",
        can_launch=True,
    )
    comfy = BackendStatus("ComfyUI: running", "green", "ComfyUI is running (started by StableNew).")

    panel.set_backend_status(forge, comfy)

    assert panel.status_label.cget("text") == "Forge: stopped for ComfyUI job"
    assert panel.comfy_label.cget("text") == "ComfyUI: running"
    assert panel._status_tooltip.text == "Stopped on purpose to free the GPU."
    assert panel._comfy_tooltip.text == "ComfyUI is running (started by StableNew)."
    assert "Error" not in panel.status_label.cget("text")
