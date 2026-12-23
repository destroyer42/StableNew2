"""Review Probe Result dialog (MEC-902): record an advisory verdict, then optionally classify explicitly."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from pathlib import Path
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from PIL import Image, ImageTk

from src.gui.controllers.model_evidence_probe import ProbeResult
from src.learning.probe_verdict import LINEAGES, RUNS_LABELS, ProbeVerdict

_NO_RECIPE = "(none stood out)"
_PICTURE_SIZE = (260, 200)


class ProbeVerdictDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        *,
        model: str,
        sha256: str,
        summary: str,
        recipes: Sequence[str],
        probe_ids: Sequence[str],
        existing: ProbeVerdict | None,
        on_save: Callable[[ProbeVerdictDialog], object],
        on_classify: Callable[[ProbeVerdictDialog], None],
        on_library: Callable[[], object],
        results: Sequence[ProbeResult] = (),
    ) -> None:
        super().__init__(parent)
        self.title(f"Review Probe Result — {model}")
        self.geometry("820x720")
        self.model, self.sha256, self.probe_ids = model, sha256, tuple(probe_ids)
        self._stale = False
        frame = ttk.Frame(self, padding=8)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame,
            text=(
                "Compare the probe images in Experiment Library first. Then record what you saw. The verdict "
                "is advisory: it is shown in the catalog and changes nothing else. Classifying is a separate "
                "step you choose below."
            ),
            wraplength=780,
            justify="left",
        ).pack(anchor="w")
        if self.probe_ids:
            text = ScrolledText(frame, height=6, wrap="word")
            text.insert("1.0", summary)
            text.configure(state="disabled")
            text.pack(fill="both", expand=True, pady=4)
        else:
            ttk.Label(frame, text=summary, wraplength=780).pack(anchor="w", pady=4)
        self._build_result(frame, results)
        form = ttk.Frame(frame)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="Does it work here?").grid(row=0, column=0, sticky="w")
        self.runs = tk.StringVar(value=existing.runs if existing else "")
        radios = ttk.Frame(form)
        radios.grid(row=0, column=1, sticky="w")
        for key, label in RUNS_LABELS.items():
            ttk.Radiobutton(radios, text=label, value=key, variable=self.runs).pack(
                side="left", padx=4
            )
        ttk.Label(form, text="Looks like").grid(row=1, column=0, sticky="w")
        self._lineage_keys = {label: key for key, (label, _base) in LINEAGES.items()}
        self.lineage = tk.StringVar(
            value=LINEAGES[existing.lineage][0] if existing else LINEAGES["unknown"][0]
        )
        ttk.Combobox(
            form, textvariable=self.lineage, values=list(self._lineage_keys), state="readonly"
        ).grid(row=1, column=1, sticky="w", padx=4)
        ttk.Label(form, text="Best recipe").grid(row=2, column=0, sticky="w")
        self.best = tk.StringVar(value=(existing.best_recipe if existing else "") or _NO_RECIPE)
        ttk.Combobox(
            form, textvariable=self.best, values=[_NO_RECIPE, *recipes], state="readonly", width=80
        ).grid(row=2, column=1, sticky="ew", padx=4)
        ttk.Label(form, text="Notes").grid(row=3, column=0, sticky="nw")
        self.notes = tk.Text(form, height=4, wrap="word")
        self.notes.grid(row=3, column=1, sticky="ew", padx=4)
        if existing and existing.notes:
            self.notes.insert("1.0", existing.notes)
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=6)
        self.save_button = ttk.Button(buttons, text="Save Verdict", command=lambda: on_save(self))
        self.save_button.pack(side="left")
        self.classify_button = ttk.Button(
            buttons, text="Apply Classification…", command=lambda: on_classify(self)
        )
        self.classify_button.pack(side="left", padx=4)
        ttk.Button(buttons, text="Experiment Library", command=on_library).pack(side="left", padx=4)
        ttk.Button(buttons, text="Close", command=self.destroy).pack(side="right")
        self.status = tk.StringVar(
            value="Apply Classification writes a small sidecar next to the checkpoint so StableNew knows its "
            "family. It asks first and never overwrites an existing file."
        )
        ttk.Label(frame, textvariable=self.status, wraplength=780).pack(anchor="w")
        self.runs.trace_add("write", lambda *_: self._sync_buttons())
        self._sync_buttons()

    def _build_result(self, frame: ttk.Frame, results: Sequence[ProbeResult]) -> None:
        """What was tested, read from the saved probe: the model, one picture at a time, and its settings."""

        self.results = tuple(results)
        self.settings, self.picture_note = tk.StringVar(), tk.StringVar()
        self._photo: ImageTk.PhotoImage | None = None
        shown = ttk.Frame(frame)
        shown.pack(fill="x", pady=4)
        shown.columnconfigure(1, weight=1)
        ttk.Label(shown, text="Model").grid(row=0, column=0, sticky="w")
        ttk.Label(shown, text=self.model).grid(row=0, column=1, sticky="w", padx=4)
        if not self.results:
            return
        ttk.Label(shown, text="Picture").grid(row=1, column=0, sticky="nw")
        names = [f"{i}. {Path(r.picture).name}" for i, r in enumerate(self.results, start=1)]
        self.picture_choice = ttk.Combobox(shown, values=names, state="readonly")
        self.picture_choice.grid(row=1, column=1, sticky="ew", padx=4)
        self.picture_choice.bind("<<ComboboxSelected>>", lambda _event: self._show_result())
        self._picture = ttk.Label(shown, textvariable=self.picture_note, compound="top")
        self._picture.grid(row=2, column=1, sticky="w", padx=4, pady=4)
        ttk.Label(shown, text="Settings").grid(row=3, column=0, sticky="nw")
        ttk.Label(shown, textvariable=self.settings, wraplength=680, justify="left").grid(
            row=3, column=1, sticky="w", padx=4
        )
        self.picture_choice.current(0)
        self._show_result()

    def _show_result(self) -> None:
        result = self.results[self.picture_choice.current()]
        self.settings.set(": ".join(filter(None, (result.recipe, result.settings))))
        self._photo = None
        try:
            with Image.open(result.picture) as opened:
                opened.thumbnail(_PICTURE_SIZE)
                self._photo = ImageTk.PhotoImage(opened, master=self)
        except (OSError, ValueError):
            self.picture_note.set("This picture can no longer be opened.")
        else:
            self.picture_note.set("")
        self._picture.configure(image=self._photo or "")

    def _sync_buttons(self) -> None:
        """Nothing can be recorded before a verdict is chosen."""

        chosen = bool(self.runs.get())
        self.save_button.configure(state="normal" if chosen else "disabled")
        self.classify_button.configure(
            state="normal" if chosen and not self._stale else "disabled"
        )

    def verdict(self) -> ProbeVerdict:
        best = self.best.get()
        verdict = ProbeVerdict(
            sha256=self.sha256,
            model=self.model,
            runs=self.runs.get(),
            lineage=self._lineage_keys.get(self.lineage.get(), "unknown"),
            best_recipe="" if best == _NO_RECIPE else best,
            notes=self.notes.get("1.0", "end").strip(),
            probe_ids=self.probe_ids,
        )
        verdict.validate()
        return verdict

    def mark_stale(self, reason: str) -> None:
        self._stale = True
        self._sync_buttons()
        self.status.set(reason)
