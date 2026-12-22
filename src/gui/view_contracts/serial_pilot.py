"""Opt-in PC preview and explicit Queue action. No normal menu or settings activation."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from src.gui.view_contracts.background_work import BackgroundWorkRunner, WorkOutcome

if TYPE_CHECKING:
    from src.controller.job_service import JobService


def preview_mac_pilot(
    service: JobService,
    work: BackgroundWorkRunner,
    *,
    confirm_queue: Callable[[str], bool],
    done: Callable[[WorkOutcome], None],
) -> None:
    """The desktop supplies its Queue confirmation and UI dispatcher. No file or network work on Tk."""
    pilot = service.job_queue.serial_pilot
    if pilot is None or pilot.enabled is not True:
        done(WorkOutcome(error="Mac pilot disabled"))
        return

    def show(outcome: WorkOutcome) -> None:
        if outcome.error:
            done(outcome)
            return
        preview = outcome.value
        if confirm_queue(preview.summary()) is not True:
            done(WorkOutcome(value=[]))
            return
        work.start(
            "QueueMacPilot",
            lambda: WorkOutcome(value=pilot.queue_preview(service, preview, confirmed=True)),
            done,
        )

    work.start("PreviewMacPilot", lambda: WorkOutcome(value=pilot.preview()), show)
