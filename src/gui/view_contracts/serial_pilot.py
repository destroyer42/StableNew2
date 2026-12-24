"""The PC's explicit sends to a named worker: a summary first, then Queue on exactly that summary."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from src.gui.view_contracts.background_work import BackgroundWorkRunner, WorkOutcome
from src.queue.serial_attempt import VIDEO_TARGET

if TYPE_CHECKING:
    from src.controller.job_service import JobService
    from src.services.mac_image_desk import MacImageDesk


def preview_mac_pilot(
    service: JobService,
    work: BackgroundWorkRunner,
    *,
    confirm_queue: Callable[[str], bool],
    done: Callable[[WorkOutcome], None],
) -> None:
    """The desktop supplies its Queue confirmation and UI dispatcher. No file or network work on Tk."""
    pilot: Any = service.job_queue.serial_routes.get(VIDEO_TARGET)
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


def queue_mac_picture(
    desk: MacImageDesk,
    work: BackgroundWorkRunner,
    *,
    confirm_queue: Callable[[str], bool],
    done: Callable[[WorkOutcome], None],
) -> None:
    """Choose the Mac for the one job in Preview. A refusal or a No queues nothing, here or there.

    ``done`` gets an error, or ``True`` when the job is in the queue and ``False`` when nothing was sent.
    """

    def show(outcome: WorkOutcome) -> None:
        if outcome.error:
            done(outcome)
            return
        preview = outcome.value
        if confirm_queue(preview.summary()) is not True:
            done(WorkOutcome(value=False))
            return

        def send() -> WorkOutcome:
            desk.queue(preview, confirmed=True)  # it raises when the job did not get into the queue
            return WorkOutcome(value=True)

        work.start("QueueMacPicture", send, done)

    work.start("PreviewMacPicture", lambda: WorkOutcome(value=desk.preview()), show)
