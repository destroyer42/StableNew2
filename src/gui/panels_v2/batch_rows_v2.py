# Subsystem: GUI
# Role: The Queue panel's idle-batch section: one row per batch, Hold, Resume, Cancel, OK and Hold all batches.

"""One row per idle-GPU inbox batch (IDLE-GPU-100 section 4), above the job list of the Queue panel.

The section holds no state of its own beyond what it last drew. Rows come from the controller's
``batch_inbox_panel.refresh_rows`` (read off the Tk thread); every button goes to ``run_action`` (run off the Tk
thread, through ``JobService`` and the inbox service), and the section re-reads afterwards. Cancel asks first,
through an injectable ``confirm``; no other command asks. With the inbox off the controller has no
``batch_inbox_panel`` and the section stays hidden.
"""

from __future__ import annotations

import logging
import tkinter as tk
from collections.abc import Callable
from functools import partial
from tkinter import messagebox, ttk
from typing import Any

from src.app.batch_inbox.controls import STATE_NEEDS_OK, ActionResult, BatchRow, BatchSnapshot
from src.gui.panels_v2.backend_hold_row_v2 import BackendHoldRow
from src.gui.panels_v2.nightly_check_row import NightlyCheckRow
from src.gui.theme_v2 import (
    SECONDARY_BUTTON_STYLE,
    STATUS_LABEL_STYLE,
    STATUS_STRONG_LABEL_STYLE,
    SURFACE_FRAME_STYLE,
)
from src.gui.tooltip import attach_tooltip
from src.gui.ui_tokens import TOKENS

logger = logging.getLogger(__name__)

REFRESH_MS = 5000
FIRST_REFRESH_MS = 1000


def _default_confirm(parent: tk.Misc, title: str, message: str) -> bool:
    return bool(messagebox.askyesno(title, message, parent=parent))


class BatchRowsSection(ttk.Frame):
    """Hidden until the controller says the inbox is running; then a hold-all switch and one row per batch."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        controller: Any | None,
        anchor: tk.Misc | None = None,
        on_message: Callable[[str, str], None] | None = None,
        confirm: Callable[[tk.Misc, str, str], bool] | None = None,
    ) -> None:
        super().__init__(master, style=SURFACE_FRAME_STYLE)
        self.controller = controller
        self._anchor = anchor
        self._on_message = on_message
        self._confirm = confirm or _default_confirm
        self._rows: tuple[BatchRow, ...] = ()
        self._hold_all = False
        self._busy = False
        self._visible = False
        self._after_id: str | None = None
        self.row_widgets: dict[str, dict[str, Any]] = {}
        # VIDEO-BACKEND-HOLD-RECHECK: the "ComfyUI didn't start" row shares this section's place above the job list.
        self.backend_hold_row = BackendHoldRow(
            master, controller=controller, anchor=anchor, on_message=on_message
        )

        self.nightly_row = NightlyCheckRow(
            master, controller=controller, anchor=anchor, on_message=on_message
        )

        header = ttk.Frame(self, style=SURFACE_FRAME_STYLE)
        header.pack(fill="x")
        ttk.Label(header, text="Idle batches", style=STATUS_STRONG_LABEL_STYLE).pack(side="left")
        self.hold_all_var = tk.BooleanVar(value=False)
        self.hold_all_check = ttk.Checkbutton(
            header,
            text="Hold all batches",
            variable=self.hold_all_var,
            command=self._on_hold_all,
            style="Dark.TCheckbutton",
        )
        self.hold_all_check.pack(side="right")
        attach_tooltip(
            self.hold_all_check,
            "Stop every idle batch from starting more work, including batches that arrive later. Waiting jobs stay "
            "queued in place and a running job finishes.",
        )
        self.rows_frame = ttk.Frame(self, style=SURFACE_FRAME_STYLE)
        self.rows_frame.pack(fill="x", pady=(2, 0))
        self.empty_label = ttk.Label(
            self.rows_frame, text="No idle batches", style=STATUS_LABEL_STYLE
        )
        self.empty_label.pack(anchor="w")
        self.bind("<Destroy>", self._on_destroy, add="+")

    # -- polling ---------------------------------------------------------------------------------

    def start(self, first_ms: int = FIRST_REFRESH_MS) -> None:
        """Begin the periodic read; each pass is cheap when the inbox is off."""

        self.backend_hold_row.start()
        if self._after_id is None:
            self._after_id = self.after(first_ms, self._tick)

    def _tick(self) -> None:
        self._after_id = None
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        self.refresh()
        self._after_id = self.after(REFRESH_MS, self._tick)

    def _on_destroy(self, event: tk.Event[tk.Misc]) -> None:
        if event.widget is self and self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _commands(self) -> Any | None:
        """The controller's ``batch_inbox_panel`` while the inbox runs; anything not answering True means off."""

        commands = getattr(self.controller, "batch_inbox_panel", None)
        check = getattr(commands, "available", None)
        return commands if callable(check) and check() is True else None

    def refresh(self) -> bool:
        """Ask the controller for the rows; the answer arrives on Tk through ``apply_snapshot``."""

        commands = self._commands()
        if commands is None:
            self._set_visible(False)
            return False
        return bool(commands.refresh_rows(self.apply_snapshot))

    # -- drawing ---------------------------------------------------------------------------------

    def _set_visible(self, visible: bool) -> None:
        if visible == self._visible:
            return
        self._visible = visible
        if visible:
            options: dict[str, Any] = {"fill": "x", "pady": (0, 6)}
            if self._anchor is not None:
                options["before"] = self._anchor
            self.pack(**options)
        else:
            self.pack_forget()

    @property
    def visible(self) -> bool:
        return self._visible

    def apply_snapshot(self, snapshot: BatchSnapshot | None) -> None:
        """Draw what the controller read. ``None`` (a failed read) leaves the last picture in place."""

        if snapshot is None:
            return
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        self._set_visible(True)
        self._hold_all = snapshot.hold_all
        self.hold_all_var.set(snapshot.hold_all)
        if snapshot.rows != self._rows:
            self._rows = snapshot.rows
            self._render_rows()
        self._update_enabled()

    def _render_rows(self) -> None:
        for child in self.rows_frame.winfo_children():
            child.destroy()
        self.row_widgets = {}
        if not self._rows:
            self.empty_label = ttk.Label(
                self.rows_frame, text="No idle batches", style=STATUS_LABEL_STYLE
            )
            self.empty_label.pack(anchor="w")
            return
        for row in self._rows:
            self.row_widgets[row.batch_id] = self._build_row(row)

    def _build_row(self, row: BatchRow) -> dict[str, Any]:
        frame = ttk.Frame(self.rows_frame, style=SURFACE_FRAME_STYLE)
        frame.pack(fill="x", pady=(0, 3))
        text = ttk.Label(
            frame,
            text=f"{row.label} - {row.reason}" if row.reason else row.label,
            style=STATUS_STRONG_LABEL_STYLE,
            wraplength=360,
            justify="left",
        )
        text.pack(anchor="w")
        needs_ok = row.state == STATE_NEEDS_OK
        status = ttk.Label(
            frame,
            text=f"{row.state_text}  |  {row.counts_text}  |  {row.priority}",
            style=STATUS_LABEL_STYLE,
            wraplength=360,
            justify="left",
            foreground=TOKENS.colors.status_warning if needs_ok else TOKENS.colors.status_info,
        )
        status.pack(anchor="w")
        buttons = ttk.Frame(frame, style=SURFACE_FRAME_STYLE)
        buttons.pack(anchor="w", pady=(2, 0))
        widgets: dict[str, Any] = {"frame": frame, "title": text, "status": status}
        for action, label in (
            ("hold", "Hold"),
            ("resume", "Resume"),
            ("cancel", "Cancel"),
            ("approve", "OK"),
        ):
            if action == "approve" and not row.can_approve:
                continue
            button = ttk.Button(
                buttons,
                text=label,
                style=SECONDARY_BUTTON_STYLE,
                width=8,
                command=partial(self._on_row_action, action, row.batch_id),
            )
            button.pack(side="left", padx=(0, 4))
            widgets[action] = button
        attach_tooltip(
            widgets["cancel"],
            "Remove this batch's waiting jobs and admit no more of it. A running job finishes unless you stop it.",
        )
        if "approve" in widgets:
            attach_tooltip(
                widgets["approve"],
                "Accept the warnings listed on this batch so it can run. It stays at the lowest priority.",
            )
        return widgets

    def _update_enabled(self) -> None:
        for row in self._rows:
            widgets = self.row_widgets.get(row.batch_id)
            if not widgets:
                continue
            allowed = {
                "hold": row.can_hold,
                "resume": row.can_resume,
                "cancel": row.can_cancel,
                "approve": row.can_approve,
            }
            for action, button in widgets.items():
                if action in allowed:
                    enabled = allowed[action] and not self._busy
                    button.state(["!disabled"] if enabled else ["disabled"])
        self.hold_all_check.state(["disabled"] if self._busy else ["!disabled"])

    # -- commands --------------------------------------------------------------------------------

    def _say(self, message: str, level: str = "info") -> None:
        if self._on_message is not None:
            self._on_message(message, level)

    def _on_row_action(self, action: str, batch_id: str) -> None:
        if self._busy:
            return
        if action == "cancel":
            row = next((item for item in self._rows if item.batch_id == batch_id), None)
            name = row.label if row is not None else batch_id
            if not self._confirm(
                self,
                "Cancel batch",
                f"Cancel '{name}'? Its waiting jobs are removed and no more of it is admitted. "
                "A running job finishes unless you stop it.",
            ):
                return
        self._run(action, batch_id)

    def _on_hold_all(self) -> None:
        self._run("hold_all" if self.hold_all_var.get() else "release_all", None)

    def _run(self, action: str, batch_id: str | None) -> None:
        commands = self._commands()
        if commands is None:
            self._say("Batch commands are not available", "warning")
            return
        self._busy = True
        self._update_enabled()
        started = False
        try:
            started = bool(commands.run_action(action, batch_id, self._acted))
        finally:
            if not started:
                self._busy = False
                self.hold_all_var.set(self._hold_all)
                self._update_enabled()
                self._say("The batch command could not be started", "warning")

    def _acted(self, result: ActionResult | None) -> None:
        self._busy = False
        try:
            alive = bool(self.winfo_exists())
        except tk.TclError:
            alive = False
        if not alive:
            return
        if result is not None:
            self._say(result.message, result.level)
        self._update_enabled()
        self.refresh()


__all__ = ["BatchRowsSection"]
