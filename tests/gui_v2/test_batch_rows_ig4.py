"""IG-4: the Queue panel's idle-batch rows (headless Tk). No dialog ever opens: ``askyesno`` raises if it is reached."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from src.app.batch_inbox.controls import (
    STATE_DEFERRED,
    STATE_HELD,
    STATE_NEEDS_OK,
    STATE_RUNNING,
    ActionResult,
    BatchRow,
    BatchSnapshot,
)
from src.gui.panels_v2.batch_rows_v2 import BatchRowsSection
from src.gui.panels_v2.queue_panel_v2 import QueuePanelV2


@pytest.fixture(autouse=True)
def no_real_dialogs(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> bool:
        raise AssertionError("a real askyesno was opened in a test")

    monkeypatch.setattr(messagebox, "askyesno", refuse)


def row(batch_id: str = "b1", **changes: Any) -> BatchRow:
    values: dict[str, Any] = {
        "batch_id": batch_id,
        "token": f"inbox:{batch_id}",
        "label": "LIM-VIDEO re-run",
        "reason": "limit tests",
        "state": STATE_RUNNING,
        "waiting": 4,
        "running": 1,
        "done": 2,
        "failed": 0,
        "cancelled": 0,
        "not_admitted": 3,
        "intent_count": 5,
        "can_hold": True,
        "can_cancel": True,
    }
    values.update(changes)
    return BatchRow(**values)


class FakePanelCommands:
    """The controller's ``batch_inbox_panel``: reads and commands answer at once, as the worker would on Tk."""

    def __init__(self, snapshot: BatchSnapshot, available: Any = True) -> None:
        self._available = available
        self.snapshot = snapshot
        self.actions: list[tuple[str, str | None]] = []
        self.result = ActionResult(True, "done")
        self.accepts = True
        self.reads = 0
        self.defer_actions = False
        self.pending: list[Any] = []

    def available(self) -> Any:
        return self._available

    def refresh_rows(self, on_done: Any = None) -> bool:
        self.reads += 1
        if on_done is not None:
            on_done(self.snapshot)
        return True

    def run_action(self, action: str, batch_id: str | None = None, on_done: Any = None) -> bool:
        if not self.accepts:
            return False
        self.actions.append((action, batch_id))
        if action in (
            "hold_all",
            "release_all",
        ):  # the controller would report the new switch state
            self.snapshot = BatchSnapshot(self.snapshot.rows, action == "hold_all")
        if self.defer_actions:
            self.pending.append(on_done)
        elif on_done is not None:
            on_done(self.result)
        return True


class FakeController:
    def __init__(self, snapshot: BatchSnapshot | None = None, *, available: Any = True) -> None:
        self.batch_inbox_panel = FakePanelCommands(
            snapshot or BatchSnapshot((row(),), False), available
        )

    @property
    def actions(self) -> list[tuple[str, str | None]]:
        return self.batch_inbox_panel.actions


def disabled(button: Any) -> bool:
    return bool(button.instate(["disabled"]))


def build(tk_root: tk.Tk, controller: FakeController, confirm: Any = None):
    messages: list[tuple[str, str]] = []
    section = BatchRowsSection(
        tk_root,
        controller=controller,
        on_message=lambda message, level="info": messages.append((message, level)),
        confirm=confirm or (lambda *_args: True),
    )
    return section, messages


def test_the_section_stays_hidden_when_the_inbox_is_off(tk_root) -> None:
    for available in (False, None, object()):  # a MagicMock-like truthy value is not "available"
        controller = FakeController(available=available)
        section, _ = build(tk_root, controller)

        assert section.refresh() is False

        assert not section.visible
        assert controller.batch_inbox_panel.reads == 0
        section.destroy()


def test_a_controller_without_the_inbox_or_a_mock_one_shows_nothing(tk_root) -> None:
    for controller in (None, SimpleNamespace(), MagicMock()):
        section, _ = build(tk_root, controller)

        assert section.refresh() is False

        assert not section.visible
        section.destroy()


def test_an_admitted_batch_is_one_row_with_its_state_counts_and_priority(tk_root) -> None:
    section, _ = build(tk_root, FakeController())

    section.refresh()

    assert section.visible
    assert list(section.row_widgets) == ["b1"]
    widgets = section.row_widgets["b1"]
    assert "LIM-VIDEO re-run" in widgets["title"].cget("text")
    text = widgets["status"].cget("text")
    assert (
        "running" in text and "4 waiting" in text and "3 not yet admitted" in text and "LOW" in text
    )
    assert not disabled(widgets["hold"])
    assert disabled(widgets["resume"])
    assert not disabled(widgets["cancel"])
    assert "approve" not in widgets
    section.destroy()


def test_needs_your_ok_shows_the_warning_and_an_ok_button(tk_root) -> None:
    needs = row(
        state=STATE_NEEDS_OK,
        detail="long_job_over_20_minutes",
        can_approve=True,
        waiting=None,
        can_hold=False,
    )
    controller = FakeController(BatchSnapshot((needs,), False))
    section, _ = build(tk_root, controller)
    section.refresh()

    widgets = section.row_widgets["b1"]
    assert "needs your OK: long_job_over_20_minutes" in widgets["status"].cget("text")
    assert not disabled(widgets["approve"])

    widgets["approve"].invoke()

    assert controller.actions == [("approve", "b1")]
    section.destroy()


def test_the_defer_reason_is_on_the_row(tk_root) -> None:
    deferred = row(state=STATE_DEFERRED, detail="a phone request is being confirmed")
    section, _ = build(tk_root, FakeController(BatchSnapshot((deferred,), False)))
    section.refresh()

    assert "deferred: a phone request is being confirmed" in section.row_widgets["b1"][
        "status"
    ].cget("text")
    section.destroy()


def test_hold_and_resume_buttons_follow_the_batch_state(tk_root) -> None:
    held = row(state=STATE_HELD, held=True, can_hold=False, can_resume=True)
    controller = FakeController(BatchSnapshot((held,), False))
    section, _ = build(tk_root, controller)
    section.refresh()

    widgets = section.row_widgets["b1"]
    assert disabled(widgets["hold"])
    assert not disabled(widgets["resume"])

    widgets["resume"].invoke()
    assert controller.actions == [("resume", "b1")]
    section.destroy()


def test_hold_sends_the_hold_command_and_reports_the_result(tk_root) -> None:
    controller = FakeController()
    controller.batch_inbox_panel.result = ActionResult(True, "Batch held")
    section, messages = build(tk_root, controller)
    section.refresh()

    section.row_widgets["b1"]["hold"].invoke()

    assert controller.actions == [("hold", "b1")]
    assert messages == [("Batch held", "info")]
    section.destroy()


def test_cancel_asks_first_and_does_nothing_when_declined(tk_root) -> None:
    asked: list[str] = []

    def decline(_parent: Any, title: str, message: str) -> bool:
        asked.append(f"{title}: {message}")
        return False

    controller = FakeController()
    section, _ = build(tk_root, controller, confirm=decline)
    section.refresh()

    section.row_widgets["b1"]["cancel"].invoke()

    assert len(asked) == 1 and "LIM-VIDEO re-run" in asked[0]
    assert controller.actions == []
    section.destroy()


def test_cancel_runs_when_confirmed(tk_root) -> None:
    controller = FakeController()
    section, _ = build(tk_root, controller, confirm=lambda *_args: True)
    section.refresh()

    section.row_widgets["b1"]["cancel"].invoke()

    assert controller.actions == [("cancel", "b1")]
    section.destroy()


def test_the_default_confirmation_is_the_only_dialog_and_tests_never_reach_it(tk_root) -> None:
    controller = FakeController()
    section = BatchRowsSection(
        tk_root, controller=controller
    )  # default confirm -> messagebox.askyesno
    section.refresh()

    with pytest.raises(AssertionError, match="askyesno"):
        section._on_row_action(
            "cancel", "b1"
        )  # Tk would swallow the raise inside a button callback
    assert controller.actions == []
    section.destroy()


def test_hold_all_switch_sends_hold_all_then_release_all(tk_root) -> None:
    controller = FakeController()
    section, _ = build(tk_root, controller)
    section.refresh()

    section.hold_all_check.invoke()
    section.hold_all_check.invoke()

    assert controller.actions == [("hold_all", None), ("release_all", None)]
    section.destroy()


def test_the_switch_follows_what_the_controller_reports(tk_root) -> None:
    controller = FakeController(BatchSnapshot((row(),), True))
    section, _ = build(tk_root, controller)

    section.refresh()

    assert section.hold_all_var.get() is True
    section.destroy()


def test_a_command_that_cannot_start_restores_the_switch_and_says_so(tk_root) -> None:
    controller = FakeController()
    controller.batch_inbox_panel.accepts = False
    section, messages = build(tk_root, controller)
    section.refresh()

    section.hold_all_check.invoke()

    assert section.hold_all_var.get() is False
    assert messages[-1][1] == "warning"
    assert not disabled(section.row_widgets["b1"]["hold"])  # not stuck busy
    section.destroy()


def test_buttons_are_disabled_while_a_command_is_in_flight(tk_root) -> None:
    controller = FakeController()
    controller.batch_inbox_panel.defer_actions = True
    section, _ = build(tk_root, controller)
    section.refresh()

    section.row_widgets["b1"]["hold"].invoke()
    assert disabled(section.row_widgets["b1"]["cancel"])
    assert disabled(section.hold_all_check)
    section.row_widgets["b1"]["cancel"].invoke()  # ignored while busy
    controller.batch_inbox_panel.pending[0](ActionResult(True, "Batch held"))

    assert not disabled(section.row_widgets["b1"]["cancel"])
    section.destroy()


def test_a_failed_read_keeps_the_last_picture_and_a_changed_one_redraws(tk_root) -> None:
    controller = FakeController()
    section, _ = build(tk_root, controller)
    section.refresh()
    first = section.row_widgets["b1"]["frame"]

    section.apply_snapshot(None)
    section.apply_snapshot(controller.batch_inbox_panel.snapshot)  # unchanged: not rebuilt
    assert section.row_widgets["b1"]["frame"] is first

    section.apply_snapshot(BatchSnapshot((row("b2"),), False))
    assert list(section.row_widgets) == ["b2"]
    section.apply_snapshot(BatchSnapshot((), False))
    assert section.row_widgets == {}
    assert section.empty_label.winfo_exists()
    section.destroy()


def test_destroying_the_section_cancels_its_poll(tk_root) -> None:
    section, _ = build(tk_root, FakeController())
    section.start(first_ms=10_000)
    assert section._after_id is not None

    section.destroy()

    assert section._after_id is None


def test_the_queue_panel_shows_the_section_above_the_job_list_when_available(tk_root) -> None:
    controller = FakeController()
    panel = QueuePanelV2(tk_root, controller=controller, app_state=None)
    panel.batch_rows.refresh()

    assert panel.batch_rows.visible
    assert panel.batch_rows.winfo_manager() == "pack"
    slaves = panel.pack_slaves()
    assert slaves.index(panel.batch_rows) < slaves.index(panel.job_listbox.master)
    panel.destroy()


def test_the_queue_panel_has_no_batch_section_without_an_inbox(tk_root) -> None:
    panel = QueuePanelV2(tk_root, controller=FakeController(available=False), app_state=None)
    panel.batch_rows.refresh()

    assert not panel.batch_rows.visible
    panel.destroy()
