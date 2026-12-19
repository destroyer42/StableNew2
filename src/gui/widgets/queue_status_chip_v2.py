"""PC-QUEUE-STATUS: the queue status chip at the right end of the main window's navigation bar.

Two stacked lines (see ``queue_chip_contract``). It reads the in-memory ``AppStateV2`` (running job, queued jobs, pause,
dispatch hold) and the duration stats' in-memory cache once a second on the Tk thread; it never queries the database
and never changes the queue. A click shows the Queue (the Pipeline tab) through ``on_click``.
"""

from __future__ import annotations

import time
import tkinter as tk
from collections.abc import Callable
from typing import Any

from src.gui.ui_tokens import TOKENS
from src.gui.view_contracts.queue_chip_contract import (
    SEVERITY_HELD,
    SEVERITY_IDLE,
    SEVERITY_PAUSED,
    SEVERITY_RUNNING,
    QueueChipView,
    build_queue_chip,
    estimate_remaining,
)

REFRESH_MS = 1000
_COLORS = {
    SEVERITY_RUNNING: TOKENS.colors.status_info,
    SEVERITY_PAUSED: TOKENS.colors.status_warning,
    SEVERITY_HELD: TOKENS.colors.status_warning,
    SEVERITY_IDLE: TOKENS.colors.text_muted,
}


def _status_of(job: Any) -> str:
    value = getattr(job, "status", "")
    return str(getattr(value, "value", value)).strip().lower()


class QueueStatusChip(tk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        *,
        app_state: Any,
        stats_provider: Callable[[], Any] | None = None,
        on_click: Callable[[], object] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(
            master, bg=TOKENS.colors.surface_secondary, padx=8, pady=1, cursor="hand2", takefocus=0
        )
        self._app_state = app_state
        self._stats_provider = stats_provider
        self._on_click = on_click
        self._clock = clock
        self._seen: tuple[str, float] | None = (
            None  # (running job id, first moment this chip saw it)
        )
        self._after_id: str | None = None
        self._last: QueueChipView | None = None
        self.line1 = tk.Label(
            self, anchor="e", bg=TOKENS.colors.surface_secondary, fg=_COLORS[SEVERITY_IDLE]
        )
        self.line2 = tk.Label(
            self, anchor="e", bg=TOKENS.colors.surface_secondary, fg=TOKENS.colors.text_muted
        )
        self.line1.pack(anchor="e")
        self.line2.pack(anchor="e")
        for widget in (self, self.line1, self.line2):
            widget.bind("<Button-1>", self._clicked, add="+")
        self.refresh()

    # -- reading the in-memory state -------------------------------------------------------------------------------

    def compute(self) -> QueueChipView:
        state = self._app_state
        running = getattr(state, "running_job", None)
        elapsed = self._elapsed(running)
        queued = [
            job for job in (getattr(state, "queue_jobs", None) or []) if _status_of(job) == "queued"
        ]
        remaining: float | None = None
        complete = False
        if running is not None or queued:
            stats = self._stats_provider() if self._stats_provider is not None else None
            try:
                remaining, complete = estimate_remaining(
                    running=running, queued=queued, stats=stats, elapsed=elapsed
                )
            except (
                AttributeError,
                TypeError,
                ValueError,
                ArithmeticError,
            ):  # an unreadable estimate shows "time unknown", never a guess
                remaining, complete = None, False
        return build_queue_chip(
            is_paused=bool(getattr(state, "is_queue_paused", False))
            or str(getattr(state, "queue_status", "")) == "paused",
            running=running is not None,
            elapsed=elapsed,
            queued_count=len(queued),
            remaining=remaining,
            complete=complete,
            dispatch_hold=str(getattr(state, "queue_dispatch_hold", "") or ""),
        )

    def _elapsed(self, running: Any | None) -> float | None:
        if running is None:
            self._seen = None
            return None
        job_id = str(getattr(running, "job_id", ""))
        now = self._clock()
        if self._seen is None or self._seen[0] != job_id:
            self._seen = (job_id, now)
        return now - self._seen[1]

    # -- drawing ---------------------------------------------------------------------------------------------------

    def refresh(self) -> None:
        view = self.compute()
        if view == self._last:
            return
        self._last = view
        self.line1.configure(
            text=view.line1, fg=_COLORS.get(view.severity, TOKENS.colors.text_primary)
        )
        self.line2.configure(text=view.line2)

    def start(self) -> None:
        if self._after_id is None:
            self._tick()

    def stop(self) -> None:
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def fit_in_bar(self) -> None:
        """Pack at the bar's right end only while the navigation buttons keep all their room (tabs never move)."""

        bar = self.master
        try:
            if bar.winfo_width() <= 1:
                return
            others = sum(
                child.winfo_reqwidth() + 8
                for child in bar.winfo_children()
                if child is not self and child.winfo_manager()
            )
            fits = bar.winfo_width() - others >= self.winfo_reqwidth() + 8
            shown = bool(self.winfo_manager())
            if fits and not shown:
                self.pack(side=tk.RIGHT, padx=(0, 8), pady=2)
            elif not fits and shown:
                self.pack_forget()
        except tk.TclError:
            pass

    def _tick(self) -> None:
        try:
            self.refresh()
            self.fit_in_bar()
        except tk.TclError:
            self._after_id = None
            return
        self._after_id = self.after(REFRESH_MS, self._tick)

    def destroy(self) -> None:
        self.stop()
        super().destroy()

    def _clicked(self, _event: object = None) -> None:
        if self._on_click is not None:
            self._on_click()


def install_queue_chip(main_window: Any, bar: tk.Misc) -> QueueStatusChip:
    """Put the chip at the right end of ``bar`` for ``main_window`` (a click shows the Queue); it starts refreshing."""

    from src.gui.controllers.video_workspace_handoff import show_queue_view

    def stats() -> Any:
        return getattr(getattr(main_window, "app_controller", None), "duration_stats_service", None)

    chip = QueueStatusChip(
        bar,
        app_state=main_window.app_state,
        stats_provider=stats,
        on_click=lambda: show_queue_view(main_window),
    )
    chip.start()
    return chip


__all__ = ["QueueStatusChip", "REFRESH_MS", "install_queue_chip"]
