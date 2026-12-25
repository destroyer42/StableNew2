"""Which job the main Stop and an unnamed Cancel mean while each computer may have one (FARM-2C-1).

It is the job shown first, by name: this PC's, or the Mac's when only that one runs. A press that comes after that job
ended then stops nothing, instead of the other computer's job. With one slot a Cancel stays unnamed, as it always was.
"""

from __future__ import annotations

from typing import Any

from src.queue.mac_cancel import both_at_work

STOP_PC_ONLY = "Stops the job on the PC. The Mac's job goes on."


def cancel_target(app: Any, job_id: str | None) -> str | None:
    if job_id or not both_at_work(getattr(getattr(app, "job_service", None), "job_queue", None)):
        return job_id
    shown = getattr(getattr(app, "app_state", None), "running_job", None)
    return getattr(shown, "job_id", None)


def say_what_stops(app: Any) -> None:
    """The main Stop, while both computers are shown at work, says which job it leaves alone."""
    shown = getattr(getattr(app, "app_state", None), "running_jobs", ())
    if isinstance(shown, tuple) and len(shown) > 1:
        app._append_log(f"[controller] {STOP_PC_ONLY}")


__all__ = ["STOP_PC_ONLY", "cancel_target", "say_what_stops"]
