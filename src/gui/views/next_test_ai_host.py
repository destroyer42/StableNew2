"""PC wiring for "Ask AI which to do first" (AUDIT-22D): the button, the re-derivation and the mark.

The list, the request, the answer check and the kept pick are all ``src.learning.next_test_pick``; this module only
says which dialog shows them and runs the re-derivation on a worker.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from src.gui.controllers.model_evidence_next_test import capture_services
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import (
    BackgroundWorkRunner,
    WorkOutcome,
    pooled_spawn,
)
from src.learning.intelligence_contracts import IntelligenceReport
from src.learning.next_test_pick import ASKING, PICKS, PickAnswer, derive


def wire_ai_pick(window: Any, dialog: Any, report: IntelligenceReport, row: Any) -> None:
    """Show the kept pick for this evidence, if there is one, and connect the dialog's button."""

    dialog.on_ask = lambda: _ask(window, report, row)
    if kept := PICKS.pick_for(report):
        dialog.show_pick(kept)
    dialog.set_asking(PICKS.asking(report))


def _current_dialog(window: Any, report: IntelligenceReport) -> Any:
    """The open dialog showing this same evidence, or ``None``: a closed or replaced one is left alone."""

    dialog = window._next_dialog
    shown = window._next_report
    if (
        dialog is None
        or not dialog.winfo_exists()
        or shown is None
        or (shown.model_ref, shown.fingerprint) != (report.model_ref, report.fingerprint)
    ):
        return None
    return dialog


def _ask(window: Any, report: IntelligenceReport, row: Any) -> None:
    owner = window.owner
    app = getattr(getattr(owner, "learning_controller", None), "app_controller", None)
    runner: list[BackgroundWorkRunner] = []

    def recheck(then: Callable[[IntelligenceReport | None], None]) -> None:
        # Capture on the UI thread; read the evidence off it. The window's own worker may be busy, so it is not used.
        inputs, services = window._capture_planning_inputs(row), capture_services(owner)
        dispatcher = tk_dispatcher_for(owner)
        runner.append(
            BackgroundWorkRunner(
                spawn=pooled_spawn("Re-read saved evidence to check an AI next-test pick"),
                dispatch=dispatcher.invoke,
            )
        )
        runner[0].start(
            "next-test-recheck",
            lambda: WorkOutcome(value=derive(window._context(inputs), services)),
            lambda outcome: then(None if outcome.error else outcome.value),
        )

    def answered(answer: PickAnswer) -> None:
        dialog = _current_dialog(window, report)
        if dialog is None:
            return  # the pick is kept; opening the list again shows it
        dialog.set_asking(False)
        if answer.pick is not None:
            dialog.show_pick(answer.pick)
        dialog.show_message(answer.message)

    dialog = _current_dialog(window, report)
    if dialog is not None:
        dialog.set_asking(True)
        dialog.show_message(ASKING)
    PICKS.ask(getattr(app, "ai_assist", None), report, recheck=recheck, on_answer=answered)
