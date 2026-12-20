"""CAM-343 step 1: the dormant camera fields are hidden, and the stored key still parses.

No shipped workflow declares ``camera_intent``, so Camera Preset and Camera Strength changed nothing.  The rows
are shown only when a workflow's form visibility declares camera intent; old payloads that carry the key still
load and normalise.  No GPU, Comfy process or network is involved.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from src.video.video_workflow_njr_builder import _normalize_camera_intent
from tests.helpers.make_video_313 import make_app, make_window
from tests.helpers.video_tab_driver import drive

pytestmark = pytest.mark.gui


@pytest.fixture
def tab(tk_root, tmp_path):
    app, _controller, _service = make_app(tmp_path)
    frame = VideoWorkflowTabFrameV2(tk_root, app_controller=app, app_state=SimpleNamespace())
    app.main_window = make_window(frame)
    return frame


def _camera_rows_shown(tab) -> list[bool]:
    tab.update_idletasks()
    return [bool(widget.winfo_manager()) for widget in drive(tab).camera_rows]


def test_camera_rows_exist_but_are_hidden_without_a_declaration(tab) -> None:
    assert len(drive(tab).camera_rows) == 4  # two labels and two inputs
    drive(tab).apply_workflow_capabilities({"form_visibility": {"depth_conditioning": True}})
    assert tab.conditioning_section.winfo_manager() == "grid"  # depth still has its section
    assert not any(_camera_rows_shown(tab))


def test_camera_rows_show_only_for_a_workflow_that_declares_camera_intent(tab) -> None:
    drive(tab).apply_workflow_capabilities({"form_visibility": {"camera_intent": True}})
    assert all(_camera_rows_shown(tab))
    drive(tab).apply_workflow_capabilities({"form_visibility": {"camera_intent": False}})
    assert not any(_camera_rows_shown(tab))


def test_stored_camera_values_are_kept_while_the_rows_are_hidden(tab) -> None:
    tab.camera_preset_var.set("orbit_left")
    drive(tab).apply_workflow_capabilities({"form_visibility": {"depth_conditioning": True}})
    assert tab.camera_preset_var.get() == "orbit_left"
    drive(tab).refresh_conditioning_status({"form_visibility": {"depth_conditioning": True}})
    assert "camera" not in tab.conditioning_section.header_text()


@pytest.mark.parametrize(
    ("form", "expected"),
    [
        ({"camera_preset": "orbit_left", "camera_strength": "0.5"}, ("orbit_left", 0.5)),
        ({"camera_intent": {"preset": "dolly_in", "strength": 0.2}}, ("dolly_in", 0.2)),
        ({}, ("none", 0.35)),
    ],
)
def test_old_payloads_with_camera_keys_still_parse(form, expected) -> None:
    result = _normalize_camera_intent(form)
    assert (result["preset"], result["strength"]) == expected
