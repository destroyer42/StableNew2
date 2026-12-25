"""The operator's queue commands, with one owner (CODE-HEALTH slice 3).

``PipelineController`` owns every edit the queue panel, the running-job panel and the phone make: move, remove,
clear, auto-run, the running job's pause and resume, cancel and cancel-and-return. ``AppController`` forwards to it
and keeps only what is its own: the queue view it publishes, the "Stopping..." row and its operator-log lines.

Each command saves the queue control flags exactly when the desktop always did: after an edit that changed the
queue, after every clear, after the auto-run toggle and after cancel-and-return. The queue's jobs themselves are
written by the queue at each mutation; this only saves auto-run and paused.

Functions take the controller and read its collaborators at call time, so a test that replaces one after
construction is honoured.
"""

from __future__ import annotations

import logging
from typing import Any

from src.queue.mac_cancel import both_at_work
from src.queue.serial_attempt_runtime import MAC_CANCEL_ANSWER, MAC_STOPPED_WAITING, is_mac_attempt

_logger = logging.getLogger(__name__)

NOTHING_STOPPED = "Nothing was stopped: that job had already ended."


def _queue(controller: Any) -> Any:
    return getattr(getattr(controller, "_job_service", None), "job_queue", None)


def persist_queue_flags(controller: Any) -> None:
    """Save auto-run and paused through the ``JobExecutionController`` that owns them."""
    persist = getattr(getattr(controller, "_job_controller", None), "persist_queue_state", None)
    if callable(persist):
        persist()


def _refresh_own_view(controller: Any) -> None:
    # When an AppController manages the queue view it refreshes that view itself after the command returns.
    if getattr(controller, "_app_state_queue_updates_managed_externally", False):
        return
    if getattr(controller, "_app_state", None):
        controller._refresh_app_state_queue()


def edit_job(controller: Any, operation: str, job_id: str) -> bool:
    """Run one ``JobQueue`` reordering (``move_up``, ``move_down``, ``move_to_front``, ``move_to_back``) or ``remove``.

    Returns whether the queue changed. A failing edit is logged and changes nothing that is saved.
    """
    edit = getattr(_queue(controller), operation, None)
    if not callable(edit):
        return False
    try:
        outcome = edit(job_id)
    except Exception:  # noqa: BLE001 - an edit the queue refuses never reaches the operator as a crash
        _logger.exception("Queue %s of job %s failed", operation, job_id)
        return False
    changed = outcome is not None if operation == "remove" else bool(outcome)
    if changed:
        _refresh_own_view(controller)
        persist_queue_flags(controller)
    return changed


def clear_queue(controller: Any) -> int:
    """Remove every queued job; returns how many went. The flags are saved even when the queue was already empty."""
    clear = getattr(_queue(controller), "clear", None)
    if not callable(clear):
        return 0
    try:
        removed = int(clear())
    except Exception:  # noqa: BLE001 - as edit_job
        _logger.exception("Queue clear failed")
        return 0
    if removed > 0:
        _refresh_own_view(controller)
    persist_queue_flags(controller)
    return removed


def set_auto_run(controller: Any, enabled: bool) -> None:
    """Turn continuous dispatch on or off, start the worker when it can run now, and save the flag."""
    enabled = bool(enabled)
    app_state = getattr(controller, "_app_state", None)
    if app_state:
        app_state.set_auto_run_queue(enabled)
    job_service = getattr(controller, "_job_service", None)
    if job_service:
        controller._sync_auto_run_setting(enabled)
        set_enabled = getattr(job_service, "set_auto_run_enabled", None)
        if callable(set_enabled):
            set_enabled(enabled, start_if_ready=True)
        elif enabled:
            job_service.run_next_now()
    job_controller = getattr(controller, "_job_controller", None)
    if job_controller and hasattr(job_controller, "set_auto_run_enabled"):
        try:
            job_controller.set_auto_run_enabled(enabled)
        except Exception:  # noqa: BLE001 - the JobService already holds the new setting
            _logger.exception("Failed to sync auto-run to JobExecutionController")
    persist_queue_flags(controller)


def pause_running_job(controller: Any, *, paused: bool) -> None:
    """The running-job panel's Pause and Resume: ``JobService.pause`` / ``resume`` (the whole queue, not one job)."""
    job_service = getattr(controller, "_job_service", None)
    if not job_service:
        return
    if paused:
        job_service.pause()
    else:
        job_service.resume()


def cancel_running_job(
    controller: Any, *, return_to_queue: bool, job_id: str | None = None
) -> None:
    """Signal the running job, or only ``job_id``, to stop; cancel-and-return also saves the flags, as always."""
    job_service = getattr(controller, "_job_service", None)
    if not job_service:
        return
    options: dict[str, Any] = {"return_to_queue": True} if return_to_queue else {}
    if job_id is not None:
        options["job_id"] = job_id
    running = job_service.cancel_current(**options)
    queue = getattr(job_service, "job_queue", None)
    answer = ""
    if is_mac_attempt(queue, getattr(running, "job_id", None)):
        answer = MAC_STOPPED_WAITING if both_at_work(queue) else MAC_CANCEL_ANSWER
    elif running is None and job_id is not None:
        answer = NOTHING_STOPPED
    if answer:
        _logger.warning(answer)
        append = getattr(getattr(controller, "_app_state", None), "append_operator_log_line", None)
        if callable(append):
            append(answer)
    if return_to_queue:
        persist_queue_flags(controller)
