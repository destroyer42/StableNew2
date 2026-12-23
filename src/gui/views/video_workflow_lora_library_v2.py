"""V64-LORA-LIBRARY: the My LoRAs window behind the helper slots: import, rename and remove.

Presentation only: ``src.assets.lora_library`` reads, checks and records the files. Hashing and copying run on a tracked
worker; the window polls for the end. Nothing is imported until the operator has chosen the expert.
"""

from __future__ import annotations

import logging
import tkinter as tk
from collections.abc import Callable, Sequence
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any

from src.assets import lora_library as library
from src.gui.theme_v2 import apply_toplevel_theme
from src.utils.thread_registry import get_thread_registry
from src.video.ltx25_loras import loras_folders

logger = logging.getLogger(__name__)

_POLL_MS = 100
_EXPERT_LABELS = (("high", "High noise"), ("low", "Low noise"), ("both", "Both"))
_INTRO = (
    "Your own LoRAs for Wan 2.2 14B clips. Files outside ComfyUI's LoRA folders are linked or copied into them; "
    "yours stays where it is. Import only LoRAs of adults, and of a real person only with their consent."
)


def _run_tracked(work: Callable[[], None]) -> None:
    get_thread_registry().spawn(target=work, name="lora-import", purpose="import a LoRA")


class LoraLibraryWindow(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        *,
        on_change: Callable[[], None],
        folders: Callable[[], Sequence[Path]] = lambda: loras_folders(None, "LoRA"),
        run: Callable[[Callable[[], None]], None] = _run_tracked,
    ) -> None:
        super().__init__(parent)
        self.title("My LoRAs")
        self.transient(parent.winfo_toplevel())
        apply_toplevel_theme(self)
        self._on_change = on_change
        self._folders = folders
        self._run = run
        self._chosen: library.LoraInspection | None = None
        #: The worker's answer: the imported record or why not. Read by the poll on the GUI thread.
        self._answer: list[library.ImportedLora | str] = []
        self._busy = False
        self.name_var = tk.StringVar(self, "")
        self.expert_var = tk.StringVar(self, "")
        self.strength_var = tk.StringVar(self, "")
        self.message_var = tk.StringVar(self, "")

        body = ttk.Frame(self, padding=12, style="Panel.TFrame")
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)
        self._text(body, text=_INTRO).grid(row=0, column=0, sticky="w")
        self.tree = ttk.Treeview(
            body, columns=("expert", "strength", "file"), selectmode="browse", height=7
        )
        for column, heading, width in (
            ("#0", "Name", 220),
            ("expert", "Expert", 90),
            ("strength", "Strength", 70),
            ("file", "File", 260),
        ):
            self.tree.heading(column, text=heading)
            self.tree.column(column, width=width)
        self.tree.grid(row=1, column=0, sticky="nsew", pady=8)
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._sync(), add="+")
        buttons = ttk.Frame(body, style="Panel.TFrame")
        buttons.grid(row=2, column=0, sticky="w")
        self.import_button = ttk.Button(buttons, text="Import LoRA…", command=self.choose_file)
        self.rename_button = ttk.Button(buttons, text="Rename…", command=self.rename)
        self.remove_button = ttk.Button(buttons, text="Remove", command=self.remove)
        for button in (self.import_button, self.rename_button, self.remove_button):
            button.pack(side="left", padx=(0, 6))

        self.form = ttk.Frame(body, style="Panel.TFrame")
        self.form.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        self.form.columnconfigure(1, weight=1)
        self.facts_label = self._text(self.form)
        self.facts_label.grid(row=0, column=0, columnspan=2, sticky="w")
        self._label("Name", 1)
        ttk.Entry(self.form, textvariable=self.name_var, style="Dark.TEntry").grid(
            row=1, column=1, sticky="ew", pady=2
        )
        self._label("Made for", 2)
        experts = ttk.Frame(self.form, style="Panel.TFrame")
        experts.grid(row=2, column=1, sticky="w", pady=2)
        self.expert_buttons = {}
        for value, text in _EXPERT_LABELS:
            choice = ttk.Radiobutton(
                experts, text=text, value=value, variable=self.expert_var, command=self._sync
            )
            choice.pack(side="left", padx=(0, 10))
            self.expert_buttons[value] = choice
        self._label("Starting strength", 3)
        ttk.Combobox(
            self.form,
            textvariable=self.strength_var,
            values=[f"{value:g}" for value in library.STRENGTH_CHOICES],
            state="readonly",
            style="Dark.TCombobox",
            width=6,
        ).grid(row=3, column=1, sticky="w", pady=2)
        self.add_button = ttk.Button(self.form, text="Add to My LoRAs", command=self.add)
        self.add_button.grid(row=4, column=1, sticky="w", pady=(6, 0))
        self.form.grid_remove()
        self._text(body, textvariable=self.message_var).grid(
            row=4, column=0, sticky="w", pady=(8, 0)
        )
        self.reload()

    @staticmethod
    def _text(parent: Any, **options: Any) -> ttk.Label:
        return ttk.Label(parent, style="Muted.TLabel", wraplength=620, justify="left", **options)

    def _label(self, text: str, row: int) -> None:
        ttk.Label(self.form, text=text, style="Dark.TLabel").grid(
            row=row, column=0, sticky="w", padx=(0, 10)
        )

    # ------------------------------------------------------------------ the list

    def reload(self) -> None:
        self.tree.delete(*self.tree.get_children())
        try:
            records = library.load_library()
        except library.LoraLibraryError as exc:
            self.message_var.set(str(exc))
            records = ()
        labels = dict(_EXPERT_LABELS)
        for item in records:
            values = (labels[item.expert], f"{item.default_strength:g}", item.name)
            self.tree.insert("", "end", iid=item.id, text=item.label, values=values)
        self._sync()

    def _sync(self) -> None:
        def enable(button: ttk.Button, on: bool) -> None:
            button.state(["!disabled" if on and not self._busy else "disabled"])

        selected = bool(self.tree.selection())
        enable(self.import_button, True)
        enable(self.rename_button, selected)
        enable(self.remove_button, selected)
        enable(self.add_button, self._chosen is not None and bool(self.expert_var.get()))

    def _finished(self, message: str) -> None:
        self.reload()
        self.message_var.set(message)
        self._on_change()

    def rename(self) -> None:
        helper_id = self.tree.selection()[0]
        old = self.tree.item(helper_id, "text")
        new = simpledialog.askstring("Rename LoRA", "Name", initialvalue=old, parent=self)
        if new is None or new == old:
            return
        try:
            library.rename_lora(helper_id, new)
        except (library.LoraLibraryError, OSError) as exc:
            self.message_var.set(str(exc))
            return
        self._finished("Renamed.")

    def remove(self) -> None:
        helper_id = self.tree.selection()[0]
        label = self.tree.item(helper_id, "text")
        if not messagebox.askyesno(
            "Remove LoRA",
            f"Remove “{label}” from My LoRAs?\n\nThe file stays on this PC. A queued clip that uses it will be "
            "refused when it runs.",
            parent=self,
        ):
            return
        try:
            library.remove_lora(helper_id)
        except (library.LoraLibraryError, OSError) as exc:
            self.message_var.set(str(exc))
            return
        self._finished(f"{label} was removed. Its file was kept.")

    # ------------------------------------------------------------------ importing

    def choose_file(self) -> None:
        path = filedialog.askopenfilename(
            parent=self, title="Import a LoRA", filetypes=[("LoRA", "*.safetensors")]
        )
        if path:
            self.inspect(path)

    def inspect(self, path: str) -> None:
        self._chosen = None
        self.form.grid_remove()
        try:
            found = library.inspect_lora(path)
        except library.LoraLibraryError as exc:
            self.message_var.set(f"Not imported. {exc}")
            self._sync()
            return
        self._chosen = found
        self.name_var.set(found.label)
        self.expert_var.set(found.suggested)
        self.strength_var.set(f"{library.DEFAULT_STRENGTH:g}")
        said = dict(_EXPERT_LABELS).get(found.suggested, "").lower()
        hint = (
            f"The name suggests {said}; check that it is right."
            if said
            else "The name does not say which expert it is for: choose one."
        )
        facts = f"{found.path.name}: a plain Wan 14B LoRA, rank {found.rank}."
        self.facts_label.configure(text=" ".join([facts, *found.notes, hint]))
        self.message_var.set("")
        self.form.grid()
        self._sync()

    def add(self) -> None:
        chosen = self._chosen
        if chosen is None or self._busy:
            return
        label, expert = self.name_var.get(), self.expert_var.get()
        strength = float(self.strength_var.get())

        def work() -> None:
            try:
                answer: library.ImportedLora | str = library.import_lora(
                    chosen.path,
                    label=label,
                    expert=expert,
                    folders=self._folders(),
                    default_strength=strength,
                )
            except (ValueError, OSError) as exc:
                answer = str(exc)
            except Exception:  # the window must never wait for ever
                logger.exception("LoRA import failed")
                answer = "The import failed. The log says why."
            self._answer.append(answer)

        self._answer.clear()
        self._busy = True
        self.message_var.set("Checking the file. A large one takes a while…")
        self._sync()
        self._run(work)
        self.after(_POLL_MS, self._poll)

    def _poll(self) -> None:
        if not self._answer:
            self.after(_POLL_MS, self._poll)
            return
        answer = self._answer.pop()
        self._busy = False
        if isinstance(answer, str):
            self.message_var.set(f"Not imported. {answer}")
            self._sync()
            return
        self._chosen = None
        self.form.grid_remove()
        self._finished(f"{answer.label} is ready in both helper slots, here and on the phone.")


__all__ = ["LoraLibraryWindow"]
