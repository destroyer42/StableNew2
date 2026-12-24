"""150I. The Mac pilot window asks before it sends or releases, and shows refusals as text."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.gui.mac_pilot_dialog import MacPilotPanel
from src.gui.view_contracts.background_work import BackgroundWorkRunner
from src.queue.serial_attempt_runtime import SerialRoutes
from src.services.mac_pilot_desk import UnreadableRecord


@pytest.mark.gui
def test_panel_saves_shows_errors_and_confirms_release(tk_root):
    calls, damaged = [], []

    def save(**values):
        calls.append(("save", values))
        raise RuntimeError("A Mac job is still open.")

    def release(*, confirmed, unreadable):
        if damaged and not unreadable:
            raise UnreadableRecord("Nobody can read it.")
        calls.append(("release", confirmed, unreadable))
        return "Released."

    desk = SimpleNamespace(
        stored=lambda: {"enabled": False, "settings_path": "", "approval": ""},
        open_job=lambda: "",
        save=save,
        release=release,
        service=SimpleNamespace(job_queue=SimpleNamespace(serial_routes=SerialRoutes())),
    )
    answers = [False, True, True, False, True, True]
    panel = MacPilotPanel(
        tk_root,
        desk,
        runner=BackgroundWorkRunner(
            spawn=lambda _name, work: work(), dispatch=lambda callback: callback()
        ),
        ask=lambda *_: answers.pop(0),
    )
    assert panel.enabled.get() is False and calls == []
    panel.save()
    assert "still open" in panel.status.get() and calls[0][1]["enabled"] is False
    panel.send_clip()  # off: refused without a question
    assert "disabled" in panel.status.get() and len(answers) == 6
    panel.release()
    assert len(calls) == 1
    panel.release()
    assert calls[-1] == ("release", True, False) and panel.status.get() == "Released."
    damaged.append(True)
    panel.release()  # Yes to the first question and No to the second: nothing is released
    assert len(calls) == 2 and "Nobody can read it" in panel.status.get()
    panel.release()
    assert calls[-1] == ("release", True, True) and not answers
    panel.destroy()
