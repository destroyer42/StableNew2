"""FARM-1A: the worker choice in Preview. This PC is the default, and a Mac job never becomes a local one."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.gui.app_state_v2 import AppStateV2
from src.gui.preview_panel_v2 import PreviewPanelV2
from src.gui.view_contracts.background_work import BackgroundWorkRunner
from src.gui.worker_choice_bar import THE_MAC, THIS_PC, WorkerChoiceBar


def _work() -> BackgroundWorkRunner:
    return BackgroundWorkRunner(
        spawn=lambda _name, work: work(), dispatch=lambda callback: callback()
    )


class Desk:
    def __init__(self, refusal: str = "") -> None:
        self.refusal, self.queued = refusal, []

    def preview(self):
        if self.refusal:
            raise RuntimeError(self.refusal)
        return SimpleNamespace(summary=lambda: "one picture, with its warning")

    def queue(self, preview, *, confirmed):
        self.queued.append(confirmed)
        return ["job"]


@pytest.mark.gui
def test_the_mac_is_asked_first_and_only_a_yes_queues(tk_root) -> None:
    desk, asked, answers = Desk(), [], [False, True]
    cleared: list[int] = []
    controller = SimpleNamespace(mac_pilot_desk=SimpleNamespace(picture=desk))
    panel = SimpleNamespace(
        controller=controller, app_state=None, _on_clear_draft=lambda: cleared.append(1)
    )
    bar = WorkerChoiceBar(
        tk_root,
        panel,
        runner=_work(),
        ask=lambda _title, text: asked.append(text) or answers.pop(0),
    )
    assert bar.choice.get() == THIS_PC and bar.take() is False and not asked
    bar.choice.set(THE_MAC)
    assert bar.take() is True
    assert (
        not desk.queued
        and not cleared
        and bar.choice.get() == THE_MAC
        and "Nothing" in bar.status.get()
    )
    assert bar.take() is True
    assert (
        desk.queued == [True] and cleared == [1] and asked == ["one picture, with its warning"] * 2
    )
    assert bar.choice.get() == THIS_PC and "Queued for the Mac" in bar.status.get()
    bar.destroy()


@pytest.mark.gui
@pytest.mark.parametrize("desk", [None, Desk("The Mac picture route is switched off")])
def test_a_refused_mac_job_is_not_queued_on_this_pc(tk_root, desk) -> None:
    local: list[int] = []
    controller = SimpleNamespace(
        on_add_job_to_queue_v2=lambda: local.append(1),
        mac_pilot_desk=SimpleNamespace(picture=desk),
    )
    panel = PreviewPanelV2(tk_root, controller=controller)
    panel.worker_bar._runner = _work()
    panel.worker_bar._ask = lambda *_: pytest.fail("a refused job is not offered")
    panel.worker_bar.choice.set(THE_MAC)
    panel._on_add_to_queue()
    assert not local and panel.worker_bar.choice.get() == THE_MAC
    assert ("switched off" if desk else "No Mac is set up") in panel.worker_bar.status.get()
    panel.worker_bar.choice.set(THIS_PC)
    panel._on_add_to_queue()
    assert local == [1] and panel.worker_bar.status.get() == ""
    panel.destroy()


@pytest.mark.gui
@pytest.mark.parametrize("changed", [False, True])
def test_a_job_queued_for_the_mac_leaves_preview_unless_it_changed(tk_root, changed) -> None:
    cleared: list[int] = []
    state = AppStateV2()
    controller = SimpleNamespace(
        on_clear_draft=lambda: cleared.append(1), mac_pilot_desk=SimpleNamespace(picture=Desk())
    )
    panel = PreviewPanelV2(tk_root, controller=controller, app_state=state)
    panel._can_add_to_queue = lambda *_: True
    panel._on_preview_jobs_changed = lambda *_: None
    shown = ["job"]
    panel.worker_bar._shown_ids = lambda: list(shown)

    def yes(*_):
        if changed:
            shown.append("newer")
        return True

    panel.worker_bar._runner, panel.worker_bar._ask = _work(), yes
    panel.worker_bar.choice.set(THE_MAC)
    panel._on_add_to_queue()
    assert cleared == ([] if changed else [1])
    panel.destroy()
