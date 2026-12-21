# Subsystem: API
# Role: Why the owned WebUI process last ended (planned stop or crash), kept only for the status bar.

"""Display-only record of how the owned WebUI process last ended (BACKEND-STATUS-TRUE).

``WebUIProcessManager`` feeds it from its own launch and finalize steps. Nothing here decides when the process starts
or stops: the runtime transition only announces *why* it is about to stop it, so the status bar can show "stopped for
ComfyUI job" instead of an error.
"""

from __future__ import annotations

from src.api.forge_model_residency import forget_model_residency


class WebUIDisplayFacts:
    """The reason of the next planned stop, how the last process ended, and a crash note when it ended on its own."""

    def __init__(self) -> None:
        self.planned_reason: str | None = None
        self.last_stop_reason: str | None = None
        self.last_crash_note: str | None = None

    def note_planned_stop(self, reason: str | None) -> None:
        """StableNew is about to stop the owned process on purpose (e.g. ``comfy`` for a ComfyUI job)."""

        self.planned_reason = str(reason) if reason else None

    def launched(self) -> None:
        """A new process was adopted: the last ending is history, and what the new process holds is unknown."""

        self.planned_reason = self.last_stop_reason = self.last_crash_note = None
        forget_model_residency()

    def ended(self, *, stopping: bool, exit_code: int | None) -> None:
        """The owned process is gone: a stop StableNew asked for (with its reason), or a crash."""

        forget_model_residency()
        if stopping:
            self.last_stop_reason, self.last_crash_note = self.planned_reason or "stablenew", None
        else:
            self.last_stop_reason = None
            self.last_crash_note = f"the process exited on its own (exit code {exit_code})"
        self.planned_reason = None
