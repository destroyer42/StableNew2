"""APP-CLOSE-CLI: the checks and the scheduling behind the queue-control ``close``, on the main window's own state."""

from __future__ import annotations

import tkinter as tk
from typing import Any


def close_blocker(window: Any) -> str | None:
    """Why a close nobody is watching must not happen now, or ``None``. GUI thread only.

    An unsaved ADetailer draft or an open dialog is a question for the owner; the unattended close never answers it.
    """

    if window._close_in_progress or window._disposed:
        return "already_closing"
    if not window._flush_adetailer_draft():
        return "draft_not_saved"
    for child in window.root.winfo_children():
        try:
            if isinstance(child, tk.Toplevel) and child.winfo_viewable():
                return "dialog_open"
        except tk.TclError:
            continue
    return None


def schedule_graceful_exit(window: Any, reason: str, delay_ms: int) -> None:
    """Exit from the GUI loop shortly, so the caller's answer is sent first (the exit stops its endpoint)."""

    window.root.after(delay_ms, lambda: window.request_graceful_exit(reason))
