"""LORA-LABEL-IN-APP on the PC: what each LoRA is labelled for, looking new ones up, and choosing the model by hand."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from tkinter import ttk
from typing import TYPE_CHECKING

from src.generation_profiles.lora_lookup import DESK, DISCLOSURE, LoraLabelDesk
from src.gui.help_tooltip import attach_help
from src.gui_v2.lora_browser import visible_resource
from src.image_backends.lora_labels import (
    FAMILIES,
    LabelError,
    LoraFamily,
    Suggestion,
    label_of,
    suggest_family,
)
from src.utils.lora_scanner import LoRAResource
from src.utils.picker_order import in_picker_order
from src.utils.thread_registry import get_thread_registry

if TYPE_CHECKING:
    from src.gui.widgets.lora_picker_panel import LoRAPickerPanel

HELP = "image.lora_labels"
POLL_MS = 300


class UnlabelledRow(ttk.Frame):
    """The picker's "No label yet" list. No model takes these files yet, so picking one opens its label."""

    def __init__(self, parent: tk.Misc, chosen: Callable[[str], None]) -> None:
        super().__init__(parent)
        self.columnconfigure(1, weight=1)
        self._chosen = chosen
        self.title = tk.StringVar()
        ttk.Label(self, textvariable=self.title).grid(row=0, column=0, sticky="w")
        self.names = ttk.Combobox(self, state="readonly", width=20)
        self.names.grid(row=0, column=1, sticky="ew", padx=(5, 0))
        self.names.bind("<<ComboboxSelected>>", self._picked)
        attach_help(self.names, HELP)
        self.show([])

    def show(self, names: Sequence[str]) -> None:
        self.names["values"] = list(names)
        self.names.set("")
        self.title.set(f"No label yet ({len(names)})")
        if names:
            self.grid()
        else:
            self.grid_remove()

    def _picked(self, _event: object = None) -> None:
        name = self.names.get()
        self.names.set("")
        if name:
            self._chosen(name)


class LoRALabelsDialog(tk.Toplevel):
    def __init__(
        self, picker: LoRAPickerPanel, select: str = "", *, desk: LoraLabelDesk = DESK
    ) -> None:
        super().__init__(picker)
        self.picker, self.desk = picker, desk
        self.closed = False
        self._suggestion: Suggestion | None = None
        self._shown = ""  # the LoRA the lower part is about
        self.title("LoRA labels")
        self.geometry("820x620")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)

        ttk.Label(self, text=DISCLOSURE, wraplength=780).grid(
            row=0, column=0, sticky="w", padx=8, pady=8
        )
        bar = ttk.Frame(self)
        bar.grid(row=1, column=0, sticky="ew", padx=8)
        self.look_up_button = ttk.Button(bar, text="Look up new LoRAs", command=self.look_up)
        self.look_up_button.pack(side="left")
        attach_help(self.look_up_button, HELP)
        self.stop_button = ttk.Button(bar, text="Stop", command=desk.stop)
        self.stop_button.pack(side="left", padx=5)
        self.progress = ttk.Progressbar(bar, length=180, mode="determinate")
        self.progress.pack(side="left", padx=5)
        self.status = tk.StringVar()
        ttk.Label(self, textvariable=self.status, wraplength=780).grid(
            row=2, column=0, sticky="w", padx=8, pady=5
        )

        table = ttk.Frame(self)
        table.grid(row=3, column=0, sticky="nsew", padx=8)
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(table, columns=("label",), selectmode="browse")
        self.tree.heading("#0", text="LoRA", anchor="w")
        self.tree.heading("label", text="Model, and where the label came from", anchor="w")
        self.tree.column("#0", width=380)
        self.tree.column("label", width=380)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._selected())

        edit = ttk.Frame(self, padding=8)
        edit.grid(row=4, column=0, sticky="ew")
        edit.columnconfigure(1, weight=1)
        self.hint = tk.StringVar()
        ttk.Label(edit, textvariable=self.hint, wraplength=560).grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        self.agree_button = ttk.Button(edit, text="Yes, that is right", command=self.agree)
        self.agree_button.grid(row=0, column=2, sticky="e")
        ttk.Label(edit, text="Made for").grid(row=1, column=0, sticky="w", pady=5)
        self.family = ttk.Combobox(
            edit, state="readonly", values=[family.name for family in FAMILIES]
        )
        self.family.grid(row=1, column=1, sticky="ew", padx=5)
        attach_help(self.family, HELP)
        self.save_button = ttk.Button(edit, text="Save label", command=self.save)
        self.save_button.grid(row=1, column=2, sticky="e")
        self.saved = tk.StringVar()
        ttk.Label(edit, textvariable=self.saved, wraplength=560).grid(
            row=2, column=0, columnspan=2, sticky="w"
        )
        ttk.Button(edit, text="Close", command=self.destroy).grid(row=2, column=2, sticky="e")

        self.bind("<Destroy>", self._on_destroy, add="+")
        self.render(select)
        self._poll_id: str | None = None
        self._poll()

    # -- the list ------------------------------------------------------------------------------------------------

    def render(self, select: str = "") -> None:
        """Draw the picker's LoRAs again; the chosen one stays chosen."""

        if self.closed:
            return
        select = select or self._shown
        self.tree.delete(*self.tree.get_children())
        for title, missing in (("No label yet", True), ("Labelled", False)):
            rows = [
                (item.name, label_of(item.record, item.path))
                for item in in_picker_order(self._resources(), key=lambda item: item.name)
            ]
            rows = [(name, label) for name, label in rows if label.missing is missing]
            if not rows:
                continue
            group = self.tree.insert("", "end", text=f"{title} ({len(rows)})", open=True)
            for name, label in rows:
                self.tree.insert(group, "end", iid=f"lora:{name}", text=name, values=(label.words,))
        if select and self.tree.exists(f"lora:{select}"):
            self.tree.selection_set(f"lora:{select}")
            self.tree.see(f"lora:{select}")
        self._selected()

    def _resources(self) -> list[LoRAResource]:
        mode = self.picker._content_visibility_mode
        return [
            item
            for item in self.picker._resources.values()
            if item.record is not None and visible_resource(item, mode)
        ]

    def _selected(self) -> None:
        chosen = next(iter(self.tree.selection()), "")
        name = chosen.removeprefix("lora:") if chosen.startswith("lora:") else ""
        if name != self._shown:
            self.saved.set("")
        self._shown = name
        self._suggestion = None
        self.agree_button.state(["disabled"])
        item = self.picker._resources.get(name)
        self.save_button.state(["disabled"] if item is None else ["!disabled"])
        if item is None:
            self.hint.set("Choose a LoRA above to see or change its model.")
            self.family.set("")
            return
        label = label_of(item.record, item.path)
        self.family.set(label.family.name if label.family else "")
        self.hint.set(f"{name}: {label.words}")
        if label.missing:
            self._read_file(item)

    def _read_file(self, item: LoRAResource) -> None:
        """Read the file's own header off the Tk thread and offer what it points to."""

        invoker = self.picker._invoker

        def work() -> None:
            found = suggest_family(item.path, item.record)
            invoker.invoke(lambda: self._suggest(item.name, found))

        get_thread_registry().spawn(
            target=work, name="LoRA-Header", daemon=False, purpose="Read one LoRA's header"
        )

    def _suggest(self, name: str, found: Suggestion | None) -> None:
        if self.closed or name != self._shown:
            return
        self._suggestion = found
        if found is None:
            self.hint.set(f"{name}: no label yet, and the file does not say. Choose its model.")
            return
        self.hint.set(f"{name}: the file looks made for {found.family.name}: {found.why}.")
        self.agree_button.state(["!disabled"])

    # -- changing a label ----------------------------------------------------------------------------------------

    def agree(self) -> None:
        if self._suggestion is not None:
            self._write(self._suggestion.family, suggested=True)

    def save(self) -> None:
        family = next((one for one in FAMILIES if one.name == self.family.get()), None)
        if family is None:
            self.saved.set("Choose a model from the list first.")
            return
        self._write(family, suggested=False)

    def _write(self, family: LoraFamily, *, suggested: bool) -> None:
        item = self.picker._resources.get(self._shown)
        if item is None:
            return
        try:
            text = self.desk.set_family(item.path, family, suggested=suggested, record=item.record)
        except LabelError as error:
            text = str(error)
        self.saved.set(text)

    # -- the lookup ----------------------------------------------------------------------------------------------

    def look_up(self) -> None:
        self.desk.start()
        self._show_run()

    def _show_run(self) -> None:
        state = self.desk.state
        count = f" {state.done} of {state.total}." if state.running and state.total else ""
        self.status.set(state.text + count)
        self.progress.configure(maximum=max(1, state.total), value=state.done)
        self.look_up_button.state(["disabled"] if state.running else ["!disabled"])
        self.stop_button.state(["!disabled"] if state.running else ["disabled"])

    def _poll(self) -> None:
        if self.closed:
            return
        self._show_run()
        self._poll_id = self.after(POLL_MS, self._poll)

    def _on_destroy(self, event: tk.Event) -> None:
        # A lookup goes on without the window; the picker hears when it ends.
        if event.widget is not self or self.closed:
            return
        self.closed = True
        if self._poll_id is not None:
            self.after_cancel(self._poll_id)
            self._poll_id = None
