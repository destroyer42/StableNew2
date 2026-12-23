"""Prompt tab dialog: a pack's own words, negative, LoRAs and embeddings for one model family (PACK-MODEL-FIRST PMF-3B).

The dialog edits a working copy of the open pack's ``model_sections``. Nothing reaches the pack before Save, and Save
goes through ``PromptWorkspaceState.save_current_pack``, which owns the backup and the write. Other families' sections
and parts this editor does not know stay as they are.
"""

from __future__ import annotations

import copy
import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk
from typing import Any

from src.config.app_config import STABLENEW_WEBUI_ROOT
from src.controller.content_visibility_resolver import REDACTED_TEXT, ContentVisibilityResolver
from src.gui.models.prompt_pack_model import PromptPackModel, PromptSlot, render_prompt_slot_text
from src.gui.prompt_workspace_state import PromptWorkspaceState
from src.gui.theme_v2 import apply_toplevel_theme, style_text_widget
from src.gui.tooltip import attach_tooltip
from src.gui.view_contracts.prompt_editor_contract import build_slot_labels
from src.gui.widgets.embedding_picker_panel import EmbeddingPickerPanel
from src.gui.widgets.flow_row_v2 import FlowRow
from src.gui.widgets.lora_picker_panel import LoRAPickerPanel
from src.gui.widgets.scrollable_frame_v2 import ScrollableFrame
from src.promptpacks.model_sections import (
    FAMILY_NAMES,
    may_have_section,
    normalize_row_sections,
    written_for,
)
from src.utils.embedding_prompt_utils import (
    normalize_embedding_entries,
    serialize_embedding_entries,
)

#: The editor's choices and the section parts each one switches between "own" and "basic".
TEXT_PARTS = ("text", "negative")
CHOICE_PARTS: dict[str, tuple[str, ...]] = {
    "text": ("text",),
    "negative": ("negative",),
    "loras": ("loras",),
    "embeddings": ("positive_embeddings", "negative_embeddings"),
}


class SectionDraft:
    """The working copy: every row's sections, changed here only. No Tk and no file access."""

    def __init__(self, pack: PromptPackModel) -> None:
        self.pack = pack
        self.slots: list[PromptSlot] = list(pack.slots)
        self._rows: list[dict[str, dict[str, Any]]] = []
        #: Parts switched back to the basic wording, so switching them on again brings the typed words back.
        self._put_aside: dict[tuple[int, str, str], Any] = {}
        self.restart()

    def restart(self) -> None:
        self._rows = [self._stored(slot) for slot in self.slots]
        self._put_aside.clear()

    @staticmethod
    def _stored(slot: PromptSlot) -> dict[str, dict[str, Any]]:
        return normalize_row_sections(slot.model_sections) or {}

    def families(self) -> list[str]:
        """The families to offer: not the one the basic wording is for, nor the refused one, unless a row has it."""

        basic = written_for(self.pack._native_document)
        used = {family for row in self._rows for family in row}
        return [family for family in FAMILY_NAMES if may_have_section(family, basic, used)]

    def has_section(self, row: int, family: str) -> bool:
        return bool(self._rows[row].get(family))

    def owns(self, row: int, family: str, part: str) -> bool:
        return part in self._rows[row].get(family, {})

    def basic(self, row: int, part: str) -> Any:
        slot = self.slots[row]
        if part == "text":
            return render_prompt_slot_text(slot)
        if part == "loras":
            return [[name, weight] for name, weight in slot.loras]
        if part in ("positive_embeddings", "negative_embeddings"):
            return serialize_embedding_entries(getattr(slot, part))
        return slot.negative

    def value(self, row: int, family: str, part: str) -> Any:
        """What this family uses for the part: its own value, else the basic one."""

        if self.owns(row, family, part):
            return self._rows[row][family][part]
        return self.basic(row, part)

    def set(self, row: int, family: str, part: str, value: Any) -> None:
        self._rows[row].setdefault(family, {})[part] = value

    def take_own(self, row: int, family: str, part: str) -> None:
        """Start the family's own part from the words put aside, else from the basic wording."""

        if not self.owns(row, family, part):
            key = (row, family, part)
            start = self._put_aside.pop(key) if key in self._put_aside else self.basic(row, part)
            self.set(row, family, part, copy.deepcopy(start))

    def use_basic(self, row: int, family: str, part: str) -> None:
        section = self._rows[row].get(family)
        if section is None or part not in section:
            return
        self._put_aside[(row, family, part)] = section.pop(part)
        if not section:
            del self._rows[row][family]

    def changed_rows(self) -> list[int]:
        return [
            index
            for index, slot in enumerate(self.slots)
            if self._rows[index] != self._stored(slot)
        ]

    def empty_words(self) -> tuple[int, str] | None:
        """The first changed row whose own prompt is blank (it would run with no prompt at all)."""

        for index in self.changed_rows():
            stored = self._stored(self.slots[index])
            for family, section in self._rows[index].items():
                if "text" not in section or section == stored.get(family):
                    continue
                if not str(section["text"] or "").strip():
                    return index, family
        return None

    def save(self, workspace: PromptWorkspaceState) -> None:
        """Put the changed rows into the pack and save it; a failed save leaves the open pack as it was."""

        before = {index: self.slots[index].model_sections for index in self.changed_rows()}
        for index in before:
            self.slots[index].model_sections = copy.deepcopy(self._rows[index]) or None
        try:
            workspace.save_current_pack()
        except (OSError, ValueError, RuntimeError):
            for index, sections in before.items():
                self.slots[index].model_sections = sections
            raise
        self.restart()


class ModelSectionEditorDialog(tk.Toplevel):
    def __init__(
        self,
        master: tk.Misc,
        workspace: PromptWorkspaceState,
        *,
        visibility_mode: Callable[[], str],
        on_saved: Callable[[], None],
        webui_root: str | None = None,
    ) -> None:
        super().__init__(master)
        pack = workspace.current_pack
        if pack is None:
            raise RuntimeError("No prompt pack loaded")
        self._workspace = workspace
        self._visibility_mode = visibility_mode
        self._on_saved = on_saved
        self.draft = SectionDraft(pack)
        workspace.words_window_open = True
        self.bind("<Destroy>", self._closed, add="+")
        self._families = self.draft.families()
        self._shown_text: dict[str, str] = {}
        self._hidden: set[str] = set()
        self.family = next(
            (
                family
                for family in self._families
                if any(self.draft.has_section(row, family) for row in range(len(pack.slots)))
            ),
            self._families[0],
        )
        self.row = min(workspace.get_current_slot_index(), len(pack.slots) - 1)

        self.title("Words for a model")
        self.geometry("760x620")
        apply_toplevel_theme(self)
        self.own_vars = {choice: tk.BooleanVar(self, value=False) for choice in CHOICE_PARTS}
        self.status_var = tk.StringVar(self, value="")
        self._build(webui_root)
        self.show()

        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.bind("<Escape>", lambda _event: self.cancel())
        # Modal: the pack under the editor must not be switched, reordered or saved from the tab meanwhile.
        self.transient(master.winfo_toplevel())
        try:
            self.grab_set()
        except tk.TclError:
            pass  # the parent window is not on screen; Save checks the open pack again anyway

    # layout ---------------------------------------------------------------------------------------------------------

    def _build(self, webui_root: str | None) -> None:
        # The buttons are packed first, so a small window shrinks the editors and never hides Save.
        buttons = ttk.Frame(self)
        buttons.pack(side="bottom", fill="x", padx=8, pady=8)
        self.save_button = ttk.Button(buttons, text="Save to Pack", command=self.save)
        self.save_button.pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.cancel).pack(side="right", padx=(0, 6))
        ttk.Label(buttons, textvariable=self.status_var, wraplength=500, justify="left").pack(
            side="left", fill="x", expand=True
        )

        top = ttk.Frame(self)
        top.pack(fill="x", padx=8, pady=(8, 4))
        ttk.Label(top, text="Model").pack(side="left")
        self.family_combo = ttk.Combobox(
            top, state="readonly", width=20, values=[FAMILY_NAMES[name] for name in self._families]
        )
        self.family_combo.pack(side="left", padx=(6, 16))
        self.family_combo.bind(
            "<<ComboboxSelected>>",
            lambda _event: self.choose_family(self._families[self.family_combo.current()]),
        )
        ttk.Label(top, text="Prompt").pack(side="left")
        self.row_combo = ttk.Combobox(top, state="readonly", width=26)
        self.row_combo.pack(side="left", padx=6)
        self.row_combo.bind(
            "<<ComboboxSelected>>", lambda _event: self.choose_row(self.row_combo.current())
        )
        ttk.Label(
            self,
            text="Tick a part to give this model its own version, used as you type it. "
            "A part that is not ticked uses the pack's basic wording.",
            wraplength=730,
            justify="left",
        ).pack(fill="x", padx=8, pady=(0, 4))

        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=8)
        words = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(words, text="Words")
        self.own_checks: dict[str, ttk.Checkbutton] = {}
        self.text_widgets: dict[str, tk.Text] = {}
        for part, label, height in (
            ("text", "Own prompt", 8),
            ("negative", "Own negative prompt", 4),
        ):
            self._check(words, part, label)
            widget = tk.Text(words, height=height, width=40, wrap="word", undo=True)
            style_text_widget(widget)
            widget.pack(fill="both", expand=True, pady=(2, 8))
            self.text_widgets[part] = widget

        loras = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(loras, text="LoRAs")
        self._check(loras, "loras", "Own LoRAs (an empty list means no LoRAs)")
        self.lora_scroll = ScrollableFrame(loras)
        self.lora_picker = LoRAPickerPanel(
            self.lora_scroll.inner,
            on_change_callback=self._loras_changed,
            webui_root=webui_root,
            defer_initial_scan=True,
        )
        self.lora_picker.pack(fill="both", expand=True)

        embeddings = ttk.Frame(self.notebook, padding=6)
        self.notebook.add(embeddings, text="Embeddings")
        self._check(embeddings, "embeddings", "Own embeddings (empty lists mean none)")
        self.embedding_scroll = ScrollableFrame(embeddings)
        self.embedding_picker = EmbeddingPickerPanel(
            self.embedding_scroll.inner,
            on_change_callback=self._embeddings_changed,
            webui_root=webui_root,
        )
        self.embedding_picker.pack(fill="both", expand=True)

    def _check(self, parent: ttk.Frame, choice: str, label: str) -> None:
        check = ttk.Checkbutton(
            parent,
            text=label,
            variable=self.own_vars[choice],
            command=lambda: self.toggle(choice, self.own_vars[choice].get()),
        )
        check.pack(anchor="w")
        self.own_checks[choice] = check

    # showing the working copy ---------------------------------------------------------------------------------------

    def show(self) -> None:
        """Draw the chosen model and prompt from the working copy."""

        labels = [
            f"{label} (own version)" if self.draft.has_section(index, self.family) else label
            for index, label in enumerate(build_slot_labels(len(self.draft.slots)))
        ]
        self.row_combo.configure(values=labels)
        self.row_combo.current(self.row)
        self.family_combo.current(self._families.index(self.family))
        mode = str(self._visibility_mode() or "nsfw")
        for choice, parts in CHOICE_PARTS.items():
            self.own_vars[choice].set(any(self._owns(part) for part in parts))
        self._show_texts(mode)

        self.lora_picker.set_content_visibility_mode(mode)
        self.lora_picker.set_lora_family(self.family)
        self.lora_picker.set_loras(
            [(str(name), float(weight)) for name, weight in self._lora_pairs()]
        )
        own_loras = self.own_vars["loras"].get()
        self._show_panel(self.lora_scroll, own_loras)
        if own_loras:
            self.lora_picker.start_initial_scan()
        self.embedding_picker.set_positive_embeddings(self._value("positive_embeddings"))
        self.embedding_picker.set_negative_embeddings(self._value("negative_embeddings"))
        self._show_panel(self.embedding_scroll, self.own_vars["embeddings"].get())

    def _show_texts(self, mode: str) -> None:
        resolver = ContentVisibilityResolver(mode)
        texts = {part: str(self._value(part) or "") for part in TEXT_PARTS}
        subject = {
            "name": self.draft.pack.name,
            "positive_prompt": texts["text"],
            "negative_prompt": texts["negative"],
        }
        self._hidden.clear()
        for part, widget in self.text_widgets.items():
            shown = resolver.redact_text(texts[part], item=subject)
            if shown == REDACTED_TEXT:
                self._hidden.add(part)
            self.own_checks[part].state(["disabled" if part in self._hidden else "!disabled"])
            widget.configure(state="normal")
            widget.delete("1.0", "end")
            widget.insert("1.0", shown)
            widget.edit_reset()
            self._shown_text[part] = widget.get("1.0", "end-1c")
            editable = self._owns(part) and part not in self._hidden
            widget.configure(state="normal" if editable else "disabled")

    @staticmethod
    def _show_panel(panel: ScrollableFrame, own: bool) -> None:
        if own:
            panel.pack(fill="both", expand=True, pady=(4, 0))
        else:
            panel.pack_forget()

    def _owns(self, part: str) -> bool:
        return self.draft.owns(self.row, self.family, part)

    def _value(self, part: str) -> Any:
        return self.draft.value(self.row, self.family, part)

    def _lora_pairs(self) -> list[Any]:
        raw = self._value("loras")
        return [
            item
            for item in (raw if isinstance(raw, list) else [])
            if isinstance(item, (list, tuple))
            and len(item) == 2
            and isinstance(item[1], (int, float))
        ]

    def visibility_changed(self) -> None:
        self._keep_typed_text()
        self.show()

    # edits ----------------------------------------------------------------------------------------------------------

    def _keep_typed_text(self) -> None:
        """Move what was typed into the working copy. Text only shown, or hidden, is never written back."""

        for part, widget in self.text_widgets.items():
            typed = widget.get("1.0", "end-1c")
            if part in self._hidden or not self._owns(part) or typed == self._shown_text[part]:
                continue
            self.draft.set(self.row, self.family, part, typed)
            self._shown_text[part] = typed

    def choose_family(self, family: str) -> None:
        self._keep_typed_text()
        self.family = family
        self.show()

    def choose_row(self, row: int) -> None:
        self._keep_typed_text()
        self.row = row
        self.show()

    def toggle(self, choice: str, own: bool) -> None:
        self._keep_typed_text()
        change = self.draft.take_own if own else self.draft.use_basic
        for part in CHOICE_PARTS[choice]:
            change(self.row, self.family, part)
        self.show()

    def _loras_changed(self) -> None:
        if self._owns("loras"):
            loras = [[name, weight] for name, weight in self.lora_picker.get_loras()]
            self.draft.set(self.row, self.family, "loras", loras)

    def _embeddings_changed(self) -> None:
        if not self.own_vars["embeddings"].get():
            return
        for part, entries in (
            ("positive_embeddings", self.embedding_picker.get_positive_embeddings()),
            ("negative_embeddings", self.embedding_picker.get_negative_embeddings()),
        ):
            # A file may own only one of the two lists; the other keeps falling back until it is really edited.
            if entries != normalize_embedding_entries(self._value(part)):
                self.draft.set(self.row, self.family, part, serialize_embedding_entries(entries))

    # finishing ------------------------------------------------------------------------------------------------------

    def save(self) -> bool:
        """Save the changed sections with the pack. Returns whether the file was written."""

        self._keep_typed_text()
        if not self.draft.changed_rows():
            self.status_var.set("Nothing was changed, so nothing was saved.")
            return False
        if self._workspace.current_pack is not self.draft.pack or self._rows_moved():
            self.status_var.set("The open pack changed meanwhile. Close this window and try again.")
            return False
        empty = self.draft.empty_words()
        if empty is not None:
            self.row, self.family = empty
            self.show()
            self.status_var.set("This own prompt is empty. Type it, or untick 'Own prompt'.")
            return False
        if self._workspace.dirty and not messagebox.askyesno(
            "Words for a model",
            "The pack also has other unsaved changes. Save those too?",
            parent=self,
        ):
            self.status_var.set("Not saved.")
            return False
        try:
            self.draft.save(self._workspace)
        except (OSError, ValueError, RuntimeError) as exc:
            self.status_var.set("Not saved.")
            messagebox.showerror("Words for a model", f"Failed to save pack:\n{exc}", parent=self)
            return False
        self.show()
        self.status_var.set(f"Saved to {self.draft.pack.name}.")
        self._on_saved()
        return True

    def _closed(self, event: Any) -> None:
        if event.widget is self:
            self._workspace.words_window_open = False

    def _rows_moved(self) -> bool:
        now = self.draft.pack.slots
        return len(now) != len(self.draft.slots) or any(
            mine is not theirs for mine, theirs in zip(self.draft.slots, now, strict=True)
        )

    def cancel(self) -> None:
        """Close without writing; ask first when something was typed."""

        self._keep_typed_text()
        if self.draft.changed_rows() and not messagebox.askyesno(
            "Words for a model", "Discard the changes made here?", parent=self
        ):
            return
        self.destroy()


class ModelWordsButton:
    """The Prompt tab's "Words for a Model" button and the one editor window it opens."""

    def __init__(self, tab: Any, header: FlowRow) -> None:
        self._tab = tab
        self.dialog: ModelSectionEditorDialog | None = None
        self.button = ttk.Button(header, text="Words for a Model…", command=self.open)
        header.add(self.button)
        attach_tooltip(
            self.button,
            "Give one model its own prompt, negative, LoRAs or embeddings in this pack. "
            "The basic wording stays.",
        )

    def open(self) -> ModelSectionEditorDialog | None:
        workspace: PromptWorkspaceState = self._tab.workspace_state
        if workspace.current_pack is None or not workspace.current_pack.path:
            messagebox.showinfo(
                "Words for a model", "Save the pack first, then add words for a model."
            )
            return None
        if self.dialog is not None and self.dialog.winfo_exists():
            self.dialog.lift()
            return self.dialog
        self.dialog = ModelSectionEditorDialog(
            self._tab,
            workspace,
            visibility_mode=lambda: self._tab._content_visibility_mode,
            on_saved=self._saved,
            webui_root=STABLENEW_WEBUI_ROOT or None,
        )
        return self.dialog

    def _saved(self) -> None:
        self._tab._refresh_metadata()
        self._tab._refresh_pack_list()

    def reload_open_pack(self) -> None:
        """Read the open pack again from its file, after the phone saved words in it (PMF-5); the row stays selected.
        The caller has made sure that there are no unsaved edits."""

        tab = self._tab
        workspace: PromptWorkspaceState = tab.workspace_state
        path = workspace.get_current_path()
        if not path:
            return
        index = workspace.get_current_slot_index()
        pack = workspace.load_pack(path)
        index = max(0, min(index, len(pack.slots) - 1))
        tab._refresh_slot_list()
        workspace.set_current_slot_index(index)
        tab.slot_list.selection_clear(0, "end")
        tab.slot_list.selection_set(index)
        tab._refresh_editor()
        tab._refresh_metadata()

    def visibility_changed(self) -> None:
        if self.dialog is not None and self.dialog.winfo_exists():
            self.dialog.visibility_changed()


__all__ = ["FAMILY_NAMES", "ModelSectionEditorDialog", "ModelWordsButton", "SectionDraft"]
