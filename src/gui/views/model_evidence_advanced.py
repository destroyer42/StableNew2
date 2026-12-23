"""The catalog's Advanced pane: the strict tools, the technical text and the Identity column behind one control."""

from __future__ import annotations

import json
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText
from typing import Any

HOW_TO = (
    "Select a model to see what StableNew knows about it. Advanced holds the technical details, Proposed "
    "Experiments and Compatibility Probe. Nothing generates without your confirmation."
)
INTRO = (
    "Select a checkpoint to see what is known about it.\n\n"
    "Identity — Verified means the file's SHA-256 is known (saved from an earlier scan and still matching "
    "its size and date).\nPast runs — jobs that already ran through the queue with this checkpoint "
    "(observational; never used as a recommendation).\nReady — experiments the evidence catalog can "
    "propose right now with your current Learning baseline.\nNext step — the one thing to do for this "
    "checkpoint."
)
#: Every column but Identity, which says whether the file's hash is known; Advanced shows that one too.
PLAIN_COLUMNS = ("family", "runs", "last_run", "ready", "next")


class AdvancedPane(ttk.Frame):
    def __init__(
        self,
        panes: ttk.Panedwindow,
        tree: ttk.Treeview,
        toggle_parent: tk.Misc,
        *,
        on_plan: Callable[[], Any],
        on_probe: Callable[[], Any],
        on_lookup: Callable[[], Any],
        on_raw: Callable[[], Any],
    ) -> None:
        super().__init__(panes)
        self.panes, self.tree, self.opened = panes, tree, False
        actions = ttk.Frame(self, padding=(0, 4))
        actions.pack(fill="x")
        self.details = ScrolledText(self, height=10, wrap="word", state="disabled")
        self.details.pack(fill="both", expand=True)
        self.proposed_button = ttk.Button(
            actions, text="Proposed Experiments (select a model)", command=on_plan, state="disabled"
        )
        self.proposed_button.pack(side="left")
        self.probe_button = ttk.Button(
            actions, text="Compatibility Probe…", command=on_probe, state="disabled"
        )
        self.probe_button.pack(side="left", padx=4)
        for text, command in (("Civitai Lookup…", on_lookup), ("Raw Evidence (JSON)", on_raw)):
            ttk.Button(actions, text=text, command=command).pack(side="left", padx=4)
        self.toggle = ttk.Button(toggle_parent, command=lambda: self.show(not self.opened))
        self.toggle.pack(side="right")
        self.show(False)

    def show(self, opened: bool) -> None:
        if opened != self.opened:
            if opened:
                self.panes.add(self, weight=3)
            else:
                self.panes.forget(self)
        self.opened = opened
        self.toggle.configure(text="Hide Advanced" if opened else "Advanced…")
        self.tree.configure(displaycolumns="#all" if opened else PLAIN_COLUMNS)

    def write(self, data: Any, *, reveal: bool = False) -> None:
        if reveal:  # asked for by name: never written where it cannot be seen
            self.show(True)
        text = data if isinstance(data, str) else json.dumps(data, indent=2, ensure_ascii=False)
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.details.insert("1.0", text)
        self.details.configure(state="disabled")
