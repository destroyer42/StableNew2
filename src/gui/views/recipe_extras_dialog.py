"""Profile strip dialog: the prompt text and LoRAs a saved recipe adds to every job of its model."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any

from src.generation_profiles.extras import RecipeExtras, RecipeExtrasError
from src.gui.help_tooltip import attach_help
from src.gui.widgets.lora_picker_panel import LoRAPickerPanel
from src.gui.widgets.scrollable_frame_v2 import ScrollableFrame
from src.gui_v2.recipe_extras_view import RecipeEdit


class RecipeExtrasDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        edit: RecipeEdit,
        on_save: Callable[[str, RecipeExtras], tuple[bool, str]],
        *,
        webui_root: str | None = None,
        start_scan: bool = True,
        **kwargs: Any,
    ) -> None:
        super().__init__(parent, **kwargs)
        self._on_save = on_save
        self.title(f"Recipe text and LoRAs - {edit.title or edit.model}")
        self.minsize(560, 560)
        body = ttk.Frame(self, padding=10)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(7, weight=1)
        ttk.Label(body, text=edit.explanation, wraplength=520, justify="left").grid(
            row=0, column=0, sticky="ew", pady=(0, 6)
        )
        ttk.Label(body, text="Recipe name").grid(row=1, column=0, sticky="w")
        self.name_var = tk.StringVar(master=self, value=edit.name)
        self.name_entry = ttk.Entry(body, textvariable=self.name_var)
        self.name_entry.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        self.positive_text = self._words(body, 3, "Always add to the prompt", edit.extras.positive)
        self.negative_text = self._words(
            body, 5, "Always add to the negative prompt", edit.extras.negative
        )
        if not edit.negative_supported and not edit.extras.negative:
            self.negative_text.configure(state="disabled")
        scroll = ScrollableFrame(body)
        scroll.grid(row=7, column=0, sticky="nsew")
        self.lora_picker = LoRAPickerPanel(
            scroll.inner, webui_root=webui_root, defer_initial_scan=True
        )
        self.lora_picker.pack(fill="both", expand=True)
        attach_help(self.lora_picker, "prompts.recipe.extra_lora")
        self.lora_picker.set_loras(list(edit.extras.loras))
        if edit.policy is not None:
            self.lora_picker.set_model_policy(edit.policy, edit.model)
        if start_scan:
            self.lora_picker.start_initial_scan()
        self.message = ttk.Label(
            body, text=" ".join(edit.support_lines), wraplength=520, justify="left"
        )
        self.message.grid(row=8, column=0, sticky="ew", pady=6)
        buttons = ttk.Frame(body)
        buttons.grid(row=9, column=0, sticky="e")
        self.save_button = ttk.Button(buttons, text=edit.save_label, command=self.save)
        self.save_button.pack(side="left", padx=(0, 6))
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="left")

    @staticmethod
    def _words(body: ttk.Frame, row: int, label: str, value: str) -> tk.Text:
        ttk.Label(body, text=label).grid(row=row, column=0, sticky="w")
        text = tk.Text(body, height=3, width=60, wrap="word", undo=True)
        text.insert("1.0", value)
        text.grid(row=row + 1, column=0, sticky="ew", pady=(0, 6))
        return text

    def extras(self) -> RecipeExtras:
        return RecipeExtras(
            self.positive_text.get("1.0", "end"),
            self.negative_text.get("1.0", "end"),
            tuple(self.lora_picker.get_loras()),
        )

    def save(self) -> None:
        try:
            ok, message = self._on_save(self.name_var.get().strip(), self.extras())
        except RecipeExtrasError as exc:
            ok, message = False, str(exc)
        if ok:
            self.destroy()
        else:
            self.message.configure(text=message)


__all__ = ["RecipeExtrasDialog"]
