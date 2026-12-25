"""Turn the two-slot setting on or off for the running application (FARM-2B-3)."""

from __future__ import annotations

from contextlib import AbstractContextManager, nullcontext
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from src.controller.job_service import JobService


def switch_two_slots(service: JobService, on: bool) -> None:
    """Save the setting and, when it is on, give the Mac's slot its thread. ``TwoSlotsRefused`` while it may not be on.

    No restart is needed and no running job is touched. Switched off, the Mac's thread ends after its job.
    """
    service.job_queue.set_two_slots(on)
    if on and service.auto_run_enabled and not service.job_queue.is_paused():
        service._ensure_runner_started()  # noqa: SLF001 - JobService lifecycle helper owned by this boundary


def completion_turn(runner: Any) -> AbstractContextManager[Any]:
    """Some completion handlers append to files: the runner's two threads take turns. A runner without slots needs none."""
    turn = getattr(runner, "completion_turn", None)
    return turn() if callable(turn) else nullcontext()
