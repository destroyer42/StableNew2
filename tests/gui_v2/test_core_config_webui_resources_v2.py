from __future__ import annotations

import tkinter as tk
from types import SimpleNamespace

import pytest

from src.controller.webui_connection_controller import WebUIConnectionState
from src.gui.base_generation_panel_v2 import BaseGenerationPanelV2
from tests.helpers.optional_deps import requires_windows


class DummyAdapter:
    def __init__(self, models=None, vaes=None, samplers=None):
        self._models = models or []
        self._vaes = vaes or []
        self._samplers = samplers or []

    def get_model_names(self):
        return list(self._models)

    def get_vae_names(self):
        return list(self._vaes)

    def get_sampler_names(self):
        return list(self._samplers)


@pytest.fixture(autouse=True)
def _no_installed_backend_models(monkeypatch):
    """The panel appends models found in this PC's own model folders (Ideogram 4); a test must not depend on them."""

    from src.image_backends import model_backend_routing

    monkeypatch.setattr(model_backend_routing, "offered_backend_models", lambda: ())


@pytest.fixture
def tk_root():
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tkinter not available: {exc}")
    root.withdraw()
    yield root
    try:
        root.destroy()
    except Exception:
        pass


def test_base_generation_refresh_updates_dropdowns(tk_root):
    adapter = DummyAdapter(models=["m1", "m2"], vaes=["v1"], samplers=["s1"])
    panel = BaseGenerationPanelV2(
        tk_root,
        include_vae=True,
        include_refresh=True,
        model_adapter=adapter,
        vae_adapter=adapter,
        sampler_adapter=adapter,
    )

    panel.refresh_from_adapters()

    assert tuple(panel._model_combo["values"]) == ("m1", "m2")
    assert tuple(panel._vae_combo["values"]) == ("No VAE (model default)", "v1")
    assert tuple(panel._sampler_combo["values"]) == ("s1",)


def test_base_generation_refresh_preserves_selection(tk_root):
    adapter = DummyAdapter(models=["keep", "other"], vaes=["v1"], samplers=["s1"])
    panel = BaseGenerationPanelV2(
        tk_root,
        include_vae=True,
        include_refresh=True,
        model_adapter=adapter,
        vae_adapter=adapter,
        sampler_adapter=adapter,
    )
    panel.model_var.set("keep")
    panel.refresh_from_adapters()
    assert panel.model_var.get() == "keep"


@requires_windows  # pixel geometry is calibrated to the supported Windows desktop's fonts
def test_base_generation_dimensions_fit_representative_sidebar(tk_root):
    # X11 assigns no geometry to an unmapped (withdrawn) toplevel, so map it for layout.
    tk_root.deiconify()
    tk_root.geometry("520x900")
    tk_root.update()
    panel = BaseGenerationPanelV2(tk_root, include_vae=True)
    panel.pack(fill="both", expand=True)
    tk_root.update()

    card_right = panel.winfo_rootx() + panel.winfo_width()
    for control in (panel._width_combo, panel._height_combo):
        assert control is not None
        assert control.winfo_width() > 0
        assert control.winfo_rootx() + control.winfo_width() <= card_right + 1

    panel.resolution_preset_var.set("832x1216 (3:4)")
    panel._on_resolution_preset_selected()
    assert panel.width_var.get() == "832"
    assert panel.height_var.get() == "1216"

    panel.width_var.set("640")
    panel._on_dimension_commit()
    assert panel.width_var.get() == "640"
    assert panel.height_var.get() == "1216"


def test_core_config_refresh_triggered_on_ready(monkeypatch):
    from src.main import _update_window_webui_manager

    class FakePanel:
        def __init__(self):
            self.state_history = []

        def set_webui_state(self, state):
            self.state_history.append(state)

        def set_launch_callback(self, callback):
            self.launch_callback = callback

        def set_retry_callback(self, callback):
            self.retry_callback = callback

    class FakeSidebar:
        def __init__(self):
            self.refresh_calls = 0

        def refresh_base_generation_from_webui(self):
            self.refresh_calls += 1

    class FakeWindow:
        def __init__(self):
            self.status_bar_v2 = SimpleNamespace(webui_panel=FakePanel())
            self.sidebar_panel_v2 = FakeSidebar()
            self.webui_process_manager = SimpleNamespace()
            self.left_zone = None

    class FakeConnectionController:
        def __init__(self, *args, **kwargs):
            self._state = WebUIConnectionState.READY

        def get_state(self):
            return self._state

        def ensure_connected(self, autostart=True):
            self._state = WebUIConnectionState.READY
            return self._state

        def reconnect(self):
            self._state = WebUIConnectionState.READY
            return self._state

        def get_base_url(self):
            return "http://127.0.0.1:7860"

    monkeypatch.setattr(
        "src.controller.webui_connection_controller.WebUIConnectionController",
        FakeConnectionController,
    )

    window = FakeWindow()
    window.app_controller = SimpleNamespace(webui_connection_controller=FakeConnectionController())
    _update_window_webui_manager(window, window.webui_process_manager)
    assert window.sidebar_panel_v2.refresh_calls == 1


def test_the_model_list_mixes_the_engines_by_name_and_keeps_its_starting_choice(
    tk_root, monkeypatch
):
    from src.image_backends import model_backend_routing

    monkeypatch.setattr(
        model_backend_routing,
        "offered_backend_models",
        lambda: (("Klein v10 (ComfyUI)", "klein10"), ("Klein v2 (ComfyUI)", "klein2")),
    )
    adapter = DummyAdapter(
        models=["zebraXL", "alphaXL", "Mango (unqualified)"], samplers=["Euler", "DPM++ 2M"]
    )
    panel = BaseGenerationPanelV2(
        tk_root,
        include_vae=True,
        include_refresh=True,
        model_adapter=adapter,
        vae_adapter=adapter,
        sampler_adapter=adapter,
    )

    panel.refresh_from_adapters()

    assert tuple(panel._model_combo["values"]) == (
        "alphaXL",
        "Klein v2 (ComfyUI)",
        "Klein v10 (ComfyUI)",
        "Mango (unqualified)",
        "zebraXL",
    )
    assert tuple(panel._sampler_combo["values"]) == ("DPM++ 2M", "Euler")
    assert panel.model_var.get() == "zebraXL"  # the backend's own first, as before
    assert panel.sampler_var.get() == "Euler"
