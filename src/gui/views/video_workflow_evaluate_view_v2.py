"""Evaluate view container for the Video Workflow tab (VID-UX-384).

Presentation only.  It owns the headings of the "Evaluate" half of the tab; the panels it shows
(``VideoEvalPanel``, Rate & review) are built and wired by the tab and parented here, so their controller calls are unchanged.  Always expanded: the eval controls are never
behind a disclosure.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any

from src.gui.widgets.scrollable_frame_v2 import ScrollableFrame


class VideoWorkflowEvaluateView(ttk.Frame):
    """Full-width scrolling container: Eval plans and runs, then Rate & review."""

    def __init__(self, master: tk.Misc, **kwargs: Any) -> None:
        super().__init__(master, style="Panel.TFrame", **kwargs)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self._scroll = ScrollableFrame(self, style="Panel.TFrame")
        self._scroll.grid(row=0, column=0, sticky="nsew")
        self._scroll.inner.columnconfigure(0, weight=1)
        body = ttk.Frame(self._scroll.inner, style="Panel.TFrame", padding=8)
        body.grid(row=0, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        self.body = body
        self.eval_heading = ttk.Label(body, text="Eval plans & runs", style="Dark.TLabel")
        self.eval_heading.grid(row=0, column=0, sticky="w", pady=(0, 4))
        self.eval_host = ttk.Frame(body, style="Panel.TFrame")
        self.eval_host.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        self.eval_host.columnconfigure(0, weight=1)
        self.rate_heading = ttk.Label(body, text="Rate & review", style="Dark.TLabel")
        self.rate_heading.grid(row=2, column=0, sticky="w", pady=(12, 4))
        self.rate_host = ttk.Frame(body, style="Panel.TFrame")
        self.rate_host.grid(row=3, column=0, sticky="ew")
        self.rate_host.columnconfigure(0, weight=1)

    # ``compare_section`` used to be a DisclosureSection; the Evaluate view is never collapsed.
    def is_expanded(self) -> bool:
        return True

    def set_expanded(self, _expanded: bool) -> None:
        return None


__all__ = ["VideoWorkflowEvaluateView"]
