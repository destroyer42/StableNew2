"""UXM-01: the clip page's status and summary tell the truth. Real Tk widgets; nothing is queued."""

import tkinter as tk

import pytest

from src.gui.app_state_v2 import AppStateV2
from src.gui.views.video_workflow_run_summary_v2 import READY_STATUS
from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from src.video.workflow_tasks import TASK_SEQUENCE
from tests.helpers.make_video_313 import TI2V_ID, make_app, make_image
from tests.helpers.video_tab_driver import drive, drive_part

pytestmark = pytest.mark.gui


@pytest.fixture
def tab(tk_root, tmp_path):
    app, _controller, _service = make_app(tmp_path)
    frame = VideoWorkflowTabFrameV2(tk_root, app_controller=app, app_state=AppStateV2())
    frame.workflow_var.set(TI2V_ID)
    drive(frame).on_workflow_id_changed()
    frame.source_image_var.set(make_image(tmp_path / "source.png", (480, 832)))
    yield frame
    frame.destroy()


def _gate(tab: VideoWorkflowTabFrameV2, reason: str, monkeypatch) -> None:
    monkeypatch.setattr(VideoWorkflowTabFrameV2, "_queue_block_reason", lambda _self: reason)
    drive(tab).refresh_queue_gate()


def test_a_blocked_gate_shows_only_the_block_reason(tab, monkeypatch):
    bar = drive(tab).run_summary
    _gate(tab, "", monkeypatch)
    assert tab.status_var.get() == READY_STATUS
    _gate(tab, "Queue is off: ComfyUI is not running.", monkeypatch)
    assert str(bar.queue_button.cget("state")) == tk.DISABLED
    assert tab.queue_block_reason_var.get() == "Queue is off: ComfyUI is not running."
    assert tab.status_var.get() == ""
    _gate(tab, "", monkeypatch)
    assert tab.status_var.get() == READY_STATUS


def test_an_answer_to_an_action_stays_when_the_gate_blocks(tab, monkeypatch):
    tab.status_var.set("Choose a picture in the Source card before Preview plan.")
    _gate(tab, "Queue is off: test.", monkeypatch)
    assert tab.status_var.get() == "Choose a picture in the Source card before Preview plan."


def _assert_summary_is_the_draft(tab: VideoWorkflowTabFrameV2) -> str:
    """The line shown after an edit equals one built now from the draft (what Queue sends)."""
    summary = drive(tab).run_summary.summary_var
    shown, count = summary.get(), len(tab.sequence_panel.shots())
    drive(tab).refresh_run_summary()
    assert shown == summary.get()
    assert f"{count} shots" in shown
    return shown


def test_the_summary_follows_every_shot_edit(tab):
    assert tab.select_task(TASK_SEQUENCE)
    panel = tab.sequence_panel
    rows = drive_part(panel).rows
    first = _assert_summary_is_the_draft(tab)

    panel.add_button.invoke()
    added = _assert_summary_is_the_draft(tab)
    assert added != first

    rows[-1].duplicate_button.invoke()
    duplicated = _assert_summary_is_the_draft(tab)
    assert duplicated != added

    lengths = rows[0].length_combo.cget("values")
    rows[0].length_var.set(next(label for label in lengths if label != rows[0].length_var.get()))
    longer = _assert_summary_is_the_draft(tab)
    assert longer != duplicated

    rows[0].down_button.invoke()
    assert _assert_summary_is_the_draft(tab) == longer  # order changes neither count nor seconds

    rows[-1].remove_button.invoke()
    assert _assert_summary_is_the_draft(tab) != longer
