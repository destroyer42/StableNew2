"""The Review tab's "Prompts and provenance" box, with the face match line (REFPACK-FACE-SCREEN) above it."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any

from src.gui.theme_v2 import style_text_widget
from src.gui.ui_tokens import TOKENS
from src.gui.views.review_face_match_v2 import FaceMatchLine
from src.gui.widgets.responsive_wrap_v2 import bind_wraplength


class ProvenanceArea(ttk.Frame):
    """One row of the detail column: ``face_match`` (gridded only when there is a line) and ``text``."""

    def __init__(
        self, master: tk.Misc, prior_review: tk.StringVar, face_match: Callable[[], Any], row: int
    ) -> None:
        super().__init__(master, style="Panel.TFrame")
        self.grid(row=row, column=0, sticky="ew")
        self.columnconfigure(0, weight=1)
        self.face_match = FaceMatchLine(self, face_match, row=0, column=0, sticky="ew")
        box = ttk.LabelFrame(
            self, text="Prompts and provenance", style="Dark.TLabelframe", padding=8
        )
        box.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        box.columnconfigure(0, weight=1)
        self.text = tk.Text(
            box,
            height=8,
            bg=TOKENS.colors.surface_tertiary,
            fg=TOKENS.colors.text_muted,
            insertbackground=TOKENS.colors.text_muted,
            wrap="word",
            borderwidth=1,
            relief="solid",
        )
        style_text_widget(self.text, elevated=True)
        self.text.configure(fg=TOKENS.colors.text_muted)
        self.text.grid(row=0, column=0, sticky="ew")
        prior = ttk.Label(box, textvariable=prior_review, style="Dark.TLabel", justify="left")
        prior.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        bind_wraplength(prior)


__all__ = ["ProvenanceArea"]
