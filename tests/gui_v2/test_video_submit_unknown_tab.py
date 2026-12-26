"""VIDEO-SUBMIT-UNKNOWN: what the PC Video Workflow tab submits is made only of names the builder knows."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from src.video.make_modes import MAKE_MODES
from src.video.video_form_fields import VIDEO_FORM_FIELDS
from tests.helpers.make_video_313 import make_app, make_window

pytestmark = pytest.mark.gui


def test_the_tabs_submission_in_every_make_option_uses_known_names(tk_root, tmp_path) -> None:
    app, _controller, _service = make_app(tmp_path)
    tab = VideoWorkflowTabFrameV2(tk_root, app_controller=app, app_state=SimpleNamespace())
    app.main_window = make_window(tab)
    tab.show_experimental_var.set(True)
    try:
        for mode in MAKE_MODES:
            tab.select_task(mode.task_id)
            state = tab.get_video_workflow_state(for_submission=True)
            assert set(state) <= VIDEO_FORM_FIELDS, (
                mode.task_id,
                sorted(set(state) - VIDEO_FORM_FIELDS),
            )
    finally:
        tab.destroy()
