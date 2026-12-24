"""Why an image was discarded, on the Review tab (REVIEW-LANES 6.1, DELETE-OWN-LANE).

* ``QuickReasons``, beside the decision: one click discards the shown image and says why. Nothing is asked first.
* ``ReasonRow``, after a plain Discard: "Why?", optional.
* ``DeletedLaneTools``, for the Deleted lane of the lane view: what is discarded and still in the archive, "No reason
  yet" first, with the reasons and the note to give or change later, Restore, and Open file to look at the archived copy.

Every choice is a disposition row through the one writer (``review_desk_deleted``, ``save_disposition``), written on the
tab's worker.
"""

from __future__ import annotations

import os
import tkinter as tk
from collections.abc import Callable, Sequence
from pathlib import Path
from tkinter import ttk
from typing import TYPE_CHECKING, Any

from src.gui.tooltip import attach_tooltip
from src.gui.widgets.flow_row_v2 import FlowRow
from src.review.review_desk_deleted import (
    deleted_copy,
    deleted_groups,
    restore_deleted,
    save_deleted_reasons,
)
from src.review.review_desk_lanes import DeskLaneItem, delete_metadata, offered_reasons
from src.review.review_lanes import media_of
from src.review.review_lists import CLIP, DELETE, IMAGE, ReviewLists

if TYPE_CHECKING:
    from src.gui.view_contracts.review_workspace_contract import ReviewWorkspaceSession
    from src.gui.views.review_lanes_v2 import ReviewLaneTools

OTHER_REASON = "other"
NO_REASON_YET = "No reason yet"
WITH_REASON = "With a reason"


def save_discard_reasons(
    session: ReviewWorkspaceSession,
    lists: ReviewLists,
    keys: Sequence[str],
    reasons: Sequence[str],
    note: str,
) -> str:
    """Put the reasons chosen after a Discard on one more Discard row per image; returns what to say about it."""

    item = next((found for key in keys if (found := session.item(key))), None)
    began = 0
    if item is not None:
        metadata = delete_metadata(lists, item.path, reasons=reasons, note=note)
        began = session.add_reasons(keys, metadata)
    if not began:
        return "No reasons were saved: the image is no longer discarded."
    noun = "clip(s)" if item is not None and media_of(str(item.path)) == CLIP else "image(s)"
    return f"Reasons saved for {began} discarded {noun}."


class QuickReasons(FlowRow):
    """The Delete reasons as buttons; ``on_reason`` gets the id of the one clicked."""

    def __init__(self, master: tk.Misc, on_reason: Callable[[str], object]) -> None:
        super().__init__(master, style="Panel.TFrame", gap=4)
        self._on_reason = on_reason
        self._filled: tuple[str, list[tuple[str, str]]] | None = None
        self._enabled = False
        self.buttons: dict[str, ttk.Button] = {}
        self.add(ttk.Label(self, text="Discard because", style="Dark.TLabel"))

    def fill(self, lists: ReviewLists, media: str = IMAGE) -> None:
        """One button per reason the lists offer for ``media``. Other is left out: it needs a note, so it comes after."""

        offered = [
            (reason.id, reason.label)
            for reason in offered_reasons(lists, verdict=DELETE, media=media)
            if reason.id != OTHER_REASON
        ]
        if (media, offered) == self._filled:
            return
        self._filled = (media, offered)
        noun = "clip" if media == CLIP else "image"
        for button in self.buttons.values():
            self.set_shown(button, False)
            button.destroy()
        self.buttons = {}
        for reason, label in offered:
            button = ttk.Button(
                self,
                text=label,
                style="Dark.TButton",
                command=lambda chosen=reason: self._on_reason(chosen),  # type: ignore[misc]
            )
            attach_tooltip(button, f"Discard the {noun} and say why: {label}. Undo takes it back.")
            self.buttons[reason] = button
            self.add(button)
        self.set_enabled(self._enabled)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        for button in self.buttons.values():
            button.configure(state="normal" if enabled else "disabled")


class ReasonRow(ttk.Frame):
    """ "Why?" after Discard: optional chips for the discarded image(s); Save adds them, × dismisses."""

    def __init__(
        self, master: tk.Misc, *, on_save: Callable[[list[str], list[str], str], None]
    ) -> None:
        super().__init__(master, style="Panel.TFrame")
        self._on_save = on_save
        self.targets: list[str] = []
        self.vars: dict[str, tk.BooleanVar] = {}
        self.note_var = tk.StringVar()
        self.title_var = tk.StringVar()
        ttk.Label(self, textvariable=self.title_var, style="Dark.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        self.chips = FlowRow(self, style="Panel.TFrame", gap=4)
        self.chips.grid(row=1, column=0, sticky="ew")
        self.columnconfigure(0, weight=1)
        self.note_entry = ttk.Entry(self, textvariable=self.note_var, width=48)
        actions = ttk.Frame(self, style="Panel.TFrame")
        actions.grid(row=3, column=0, sticky="w", pady=(4, 0))
        self.save_button = ttk.Button(
            actions, text="Save reasons", style="Dark.TButton", command=self.save
        )
        self.save_button.pack(side="left")
        attach_tooltip(
            self.save_button,
            "Adds the reasons to the discard (Learning reads them). The file stays in the archive; nothing else "
            "changes.",
        )
        self.dismiss_button = ttk.Button(
            actions, text="×", style="Dark.TButton", width=3, command=self.dismiss
        )
        self.dismiss_button.pack(side="left", padx=(4, 0))

    def show(self, keys: Sequence[str], title: str, lists: ReviewLists, media: str) -> None:
        self.targets = list(keys)
        self.title_var.set(f"{title} discarded. Why? (optional)")
        self._fill(lists, media)
        self.note_entry.grid_remove()
        self.grid()

    def _fill(self, lists: ReviewLists, media: str) -> None:
        self.chips.destroy()
        self.chips = FlowRow(self, style="Panel.TFrame", gap=4)
        self.chips.grid(row=1, column=0, sticky="ew")
        self.vars = {}
        self.note_var.set("")
        for reason in offered_reasons(lists, verdict=DELETE, media=media):
            var = tk.BooleanVar(value=False)
            self.vars[reason.id] = var
            self.chips.add(
                ttk.Checkbutton(
                    self.chips,
                    text=reason.label,
                    variable=var,
                    command=self._sync_note,
                    style="Toolbutton",
                )
            )

    def _sync_note(self) -> None:
        other = self.vars.get(OTHER_REASON)
        if other is not None and other.get():
            self.note_entry.grid(row=2, column=0, sticky="w", pady=(4, 0))
        else:
            self.note_entry.grid_remove()

    def chosen(self) -> list[str]:
        return [reason for reason, var in self.vars.items() if var.get()]

    def save(self) -> None:
        reasons = self.chosen()
        if not reasons:
            self.dismiss()
            return
        note = self.note_var.get() if OTHER_REASON in reasons else ""
        targets = self.targets
        self.dismiss()
        self._on_save(targets, reasons, note)

    def dismiss(self) -> None:
        self.targets = []
        self.grid_remove()

    @property
    def shown(self) -> bool:
        return bool(self.winfo_manager())


class LaterReasonRow(ReasonRow):
    """The reasons and the note of items already in the Deleted lane, as they are now, to give or to change.

    ``on_change`` gets the note only when it was edited here (``""``: it was cleared), else ``None``: each item keeps
    its own.
    """

    def __init__(
        self,
        master: tk.Misc,
        *,
        on_change: Callable[[list[DeskLaneItem], list[str], str | None], object],
    ) -> None:
        super().__init__(master, on_save=lambda *_args: None)
        self._on_change = on_change
        self._items: list[DeskLaneItem] = []
        self._had: tuple[list[str], str] = ([], "")

    def edit(self, items: Sequence[DeskLaneItem], lists: ReviewLists) -> None:
        self._items = list(items)
        entries = [item.entry for item in items]
        # Several items start from what they all say; what is chosen then replaces the reasons of each.
        alike = len({(frozenset(entry.reasons), entry.note) for entry in entries}) == 1
        reasons = list(entries[0].reasons) if alike else []
        note = entries[0].note if alike else ""
        media = {entry.media for entry in entries}
        name = items[0].name if len(items) == 1 else f"{len(items)} items"
        self.title_var.set(
            f"Why was {name} deleted?" if len(items) == 1 else f"Why were {name} deleted?"
        )
        self._fill(lists, media.pop() if len(media) == 1 else IMAGE)
        for reason, var in self.vars.items():
            var.set(reason in reasons)
        self.note_var.set(note)
        self._had = (reasons, note)
        self._sync_note()
        self.grid()

    def _sync_note(self) -> None:
        self.note_entry.grid(row=2, column=0, sticky="w", pady=(4, 0))

    def save(self) -> None:
        reasons, note = self._had
        typed = self.note_var.get().strip()
        # A reason the lists no longer show has no chip, so nobody took it off.
        chosen = [*self.chosen(), *(reason for reason in reasons if reason not in self.vars)]
        if typed != note:
            if typed and OTHER_REASON in self.vars and OTHER_REASON not in chosen:
                chosen.append(OTHER_REASON)
            if not typed:
                chosen = [reason for reason in chosen if reason != OTHER_REASON]
        items = self._items
        self.dismiss()
        if set(chosen) != set(reasons) or typed != note:
            self._on_change(items, chosen, typed if typed != note else None)

    def dismiss(self) -> None:
        self._items = []
        super().dismiss()


class DeletedLaneTools:
    """The Deleted lane inside the lane view of ``ReviewLaneTools`` (which owns the list, the lanes and the ports)."""

    def __init__(self, tools: ReviewLaneTools, panel: ttk.LabelFrame, actions: FlowRow) -> None:
        self._tools = tools
        self._shown = False
        self._writes = 0
        self.reasons_button = ttk.Button(
            actions, text="Reasons…", style="Dark.TButton", command=self.edit_reasons
        )
        self.restore_button = ttk.Button(
            actions, text="Restore", style="Dark.TButton", command=self.restore
        )
        self.open_button = ttk.Button(
            actions, text="Open file", style="Dark.TButton", command=self.open_file
        )
        for button, tip in (
            (
                self.reasons_button,
                "Say why the selected items were deleted, or change what was said.",
            ),
            (
                self.restore_button,
                "Puts the selected items back where they were and keeps them, in the default lane.",
            ),
            (self.open_button, "Opens the deleted file from the archive, to look at it."),
        ):
            actions.add(button, shown=False)
            attach_tooltip(button, tip)
        self.row = LaterReasonRow(panel, on_change=self._save)
        self.row.grid(row=9, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.row.grid_remove()

    # -- showing -----------------------------------------------------------------------------------------------------

    def show(self, shown: bool) -> None:
        """Swap the lane view's actions for this lane's: nothing here can be moved or marked done."""

        if shown == self._shown:
            return
        self._shown = shown
        tools = self._tools
        for button in (tools.show_button, tools.move_button, tools.done_button):
            tools.actions.set_shown(button, not shown)
        for button in (self.reasons_button, self.restore_button, self.open_button):
            tools.actions.set_shown(button, shown)
        if shown:
            for button in (tools.reprocess_button, tools.storyboard_button, tools.harvest_button):
                tools.actions.set_shown(button, False)
        else:
            self.row.dismiss()

    def list_items(self, items: Sequence[DeskLaneItem]) -> None:
        tree = self._tools.items_tree
        selected = set(tree.selection())
        tree.delete(*tree.get_children())
        for name, group in zip((NO_REASON_YET, WITH_REASON), deleted_groups(items), strict=True):
            if not group:
                continue
            tree.insert("", "end", iid=name, values=(f"— {name} ({len(group)}) —", "", "", "", ""))
            for item in group:
                entry = item.entry
                said = [self._tools._reason_label(reason) for reason in entry.reasons]
                if entry.note:
                    said.append(f"“{entry.note}”")
                since = entry.since[:19].replace("T", " ")
                tree.insert(
                    "",
                    "end",
                    iid=entry.digest,
                    values=(item.name, "deleted", "", ", ".join(said), since),
                )
        kept = [iid for iid in selected if tree.exists(iid)]
        if kept:
            tree.selection_set(kept)

    def sync(self, items: Sequence[DeskLaneItem]) -> None:
        for button in (self.reasons_button, self.restore_button):
            button.configure(state="normal" if items else "disabled")
        self.open_button.configure(state="normal" if len(items) == 1 else "disabled")

    # -- actions -----------------------------------------------------------------------------------------------------

    def edit_reasons(self) -> None:
        items = self._tools.selected_items()
        if items:
            self.row.edit(items, self._tools.lists)

    def _save(self, items: list[DeskLaneItem], reasons: list[str], note: str | None) -> int:
        return self._write(
            items,
            lambda *given, **known: save_deleted_reasons(
                *given, reasons=reasons, note=note, **known
            ),
            "Reasons saved for {count} deleted item(s).",
        )

    def restore(self) -> int:
        self.row.dismiss()
        return self._write(
            self._tools.selected_items(), restore_deleted, "Restored {count} item(s)."
        )

    def open_file(self) -> None:
        items, ports = self._tools.selected_items(), self._tools._ports
        startfile = getattr(os, "startfile", None)  # Windows only
        if len(items) != 1 or startfile is None:
            return
        path = deleted_copy(items[0], ports.output_root())
        if path is None:
            ports.say(f"{items[0].name} is no longer in the archive.")
            return
        try:
            startfile(str(path))
        except OSError as error:
            ports.say(f"The file could not be opened: {error}")

    def _write(self, items: list[DeskLaneItem], write: Callable[..., Any], said: str) -> int:
        from src.gui.views.review_lanes_v2 import read_after

        tools = self._tools
        ports, lists = tools._ports, tools.lists
        writer = ports.writer()
        if not items:
            return 0
        if writer is None:
            ports.say("Learning evidence is not connected, so nothing can change.")
            return 0
        records, root = ports.records_path(), Path(ports.output_root())
        known = {
            "output_root": root,
            "batch_of_job": ports.batch_of_job(),
            "repository": ports.repository(),
        }
        self._writes += 1

        def work() -> tuple[int, list[str], Any]:
            count, problems = write(writer, items, lists, **known)
            return count, problems, read_after(records, root)

        def done(result: tuple[int, list[str], Any]) -> None:
            count, problems, lanes = result
            tools.show(tools.lists, lanes)
            texts = [said.replace("{count}", str(count))] if count else []
            ports.say(" ".join([*texts, *problems[:3]]))

        tools._runner.submit(
            f"review:deleted-lane:{self._writes}",
            work,
            on_result=done,
            on_error=lambda error: ports.say(f"Nothing was changed: {error}"),
            name="review-deleted-lane",
            purpose="Record reasons or a restore for deleted items as Review decisions",
        )
        return len(items)


__all__ = [
    "NO_REASON_YET",
    "WITH_REASON",
    "DeletedLaneTools",
    "LaterReasonRow",
    "QuickReasons",
    "ReasonRow",
    "save_discard_reasons",
]
