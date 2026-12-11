# Subsystem: Controller
# Role: Controller commands for the Queue panel's idle-batch rows (IDLE-GPU-100 slice IG-4).

"""Run the batch row's snapshot and commands on the controller's tracked worker; Tk only shows the result.

The view model and the commands themselves live in ``src.app.batch_inbox.controls`` (no Tk, no second queue). This
module only decides where they run: ``BatchInboxPanelCommands`` runs them on ``BackgroundTaskCoordinator`` (the
tracked-worker authority), which delivers through the UI dispatcher, so every ``on_done`` runs on the UI thread.

When the per-user inbox setting is on, ``start_batch_inbox`` attaches one of these to the app controller as
``batch_inbox_panel``; with the setting off there is none and the Queue panel shows nothing. It is attached rather than
added to ``AppController`` so the controller's size ratchet is not spent on an optional feature.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from src.app.batch_inbox.controls import ActionResult, BatchInboxControls, BatchSnapshot

ROWS_KEY = "batch-inbox-rows"


class BatchInboxPanelCommands:
    """What the Queue panel's batch section calls: ``available()``, ``refresh_rows()`` and ``run_action()``."""

    def __init__(self, controller: Any, service: Any) -> None:
        self._controller = controller
        self._controls = BatchInboxControls(service, controller.job_service)
        self._serial = 0

    @property
    def controls(self) -> BatchInboxControls:
        """The same rows and commands, for the phone's queue section (IG-5); it calls them off the Tk thread."""

        return self._controls

    def available(self) -> bool:
        return True

    def refresh_rows(self, on_done: Callable[[BatchSnapshot | None], None] | None = None) -> bool:
        """Read the rows off Tk (latest wins); ``on_done(snapshot | None)`` runs on Tk. False: nothing was started."""

        return self._submit(ROWS_KEY, self._controls.snapshot, on_done, None)

    def run_action(
        self,
        action: str,
        batch_id: str | None = None,
        on_done: Callable[[ActionResult], None] | None = None,
    ) -> bool:
        """Run hold, resume, cancel, approve, hold_all or release_all; ``on_done(ActionResult)`` runs on Tk."""

        self._serial += 1
        failure = ActionResult(False, "The batch command could not be run", "warning")
        return self._submit(
            f"batch-inbox-action:{self._serial}",  # latest-wins per key: a command never supersedes another
            lambda: self._controls.run(action, batch_id),
            on_done,
            failure,
        )

    def _submit(
        self,
        key: str,
        work: Callable[[], Any],
        on_done: Callable[[Any], None] | None,
        fail: Any,
    ) -> bool:
        controller = self._controller

        def finish(result: Any) -> None:
            if on_done is not None:
                on_done(result)

        def failed(exc: Exception) -> None:
            controller._append_log(f"[controller] batch inbox command failed: {exc!r}")
            finish(fail)

        try:
            started = controller._background_tasks.submit(
                key,
                work,
                on_result=finish,
                on_error=failed,
                name="BatchInboxPanel",
                purpose="Read or change idle-batch rows off the UI thread",
            )
        except Exception as exc:  # noqa: BLE001 - e.g. the thread registry is closing
            controller._append_log(f"[controller] batch inbox command not started: {exc!r}")
            return False
        return bool(started)


__all__ = ["BatchInboxPanelCommands"]
