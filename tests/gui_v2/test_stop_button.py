"""FARM-2C-1: the header's Stop says which job it stops while both computers work."""

from __future__ import annotations

from tkinter import ttk
from types import SimpleNamespace

import pytest

from src.controller.app_controller_services.cancel_target import (
    STOP_PC_ONLY,
    cancel_target,
    say_what_stops,
)
from src.gui.app_state_v2 import AppStateV2
from src.gui.stop_button import STOP, STOP_PC, follow_running_jobs


def rows(*names: str) -> tuple[SimpleNamespace, ...]:
    return tuple(SimpleNamespace(job_id=name) for name in names)


@pytest.mark.gui
def test_the_button_names_the_pc_only_while_both_work(tk_root) -> None:
    state = AppStateV2()
    button = ttk.Button(tk_root, text=STOP)
    follow_running_jobs(button, state)
    first = button.tooltip
    follow_running_jobs(button, state)
    assert button.tooltip is first  # the window wires its toolbar more than once
    seen = []
    for jobs in ((), rows("pc"), rows("pc", "mac"), rows("mac"), ()):
        state.set_running_jobs(jobs)
        tk_root.update()
        seen.append((str(button.cget("text")), button.tooltip.text))
    assert seen == [(STOP, ""), (STOP, ""), (STOP_PC, STOP_PC_ONLY), (STOP, ""), (STOP, "")]
    button.destroy()


def app(both: bool, *names: str) -> SimpleNamespace:
    shown = rows(*names)
    return SimpleNamespace(
        job_service=SimpleNamespace(job_queue=SimpleNamespace(two_at_work=lambda: both)),
        app_state=SimpleNamespace(running_job=shown[0] if shown else None, running_jobs=shown),
    )


def test_an_unnamed_cancel_means_the_job_shown_first() -> None:
    """So a press that is late for the PC's job can never reach the Mac's."""
    assert cancel_target(app(True, "pc", "mac"), None) == "pc"
    assert cancel_target(app(True, "mac"), None) == "mac"
    assert cancel_target(app(True, "pc", "mac"), "mac") == "mac"
    assert cancel_target(app(True), None) is None


def test_with_one_slot_the_cancel_stays_unnamed() -> None:
    assert cancel_target(app(False, "pc"), None) is None
    assert cancel_target(SimpleNamespace(), None) is None


def test_the_main_stop_says_that_the_macs_job_goes_on() -> None:
    for names, said in (((), 0), (("pc",), 0), (("pc", "mac"), 1)):
        host, lines = app(True, *names), []
        host._append_log = lines.append
        say_what_stops(host)
        assert len(lines) == said and all(STOP_PC_ONLY in line for line in lines)
