"""150I. The Mac pilot window asks before it sends or releases, and shows refusals as text."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.gui.mac_pilot_dialog import MacPilotPanel
from src.gui.view_contracts.background_work import BackgroundWorkRunner
from src.queue.serial_attempt_runtime import SerialRoutes


@pytest.mark.gui
def test_panel_saves_shows_errors_and_confirms_release(tk_root):
    calls = []

    def save(**values):
        calls.append(("save", values))
        raise RuntimeError("A Mac job is still open.")

    desk = SimpleNamespace(
        stored=lambda: {"enabled": False, "settings_path": "", "approval": ""},
        open_job=lambda: "",
        save=save,
        release=lambda *, confirmed: calls.append(("release", confirmed)) or "Released.",
        service=SimpleNamespace(job_queue=SimpleNamespace(serial_routes=SerialRoutes())),
    )
    answers = [False, True]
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
    assert "disabled" in panel.status.get() and len(answers) == 2
    panel.release()
    assert len(calls) == 1
    panel.release()
    assert calls[-1] == ("release", True) and panel.status.get() == "Released."
    panel.destroy()
