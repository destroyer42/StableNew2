"""Review's always-visible actions on the picture shown: "Use this picture..." and "Edit image...".

Neither needs the picture marked for Re-work (the Re-work region keeps its own buttons for the one marked image).
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

from src.gui.tooltip import attach_tooltip
from src.gui.views.review_clip_frame_v2 import add_frame_action


def add_picture_actions(tab: Any, actions: Any) -> None:
    """Add both buttons, and "Save frame..." for a clip, to Review's action row, as attributes of ``tab``."""

    tab.use_picture_button = ttk.Button(
        actions,
        text="Use this picture...",
        style="Dark.TButton",
        command=lambda: open_use_picture(tab),
    )
    actions.add(tab.use_picture_button)
    attach_tooltip(
        tab.use_picture_button,
        "A new picture guided by the one shown (its pose, outlines, depth or face), change a part of it, "
        "or make it larger: the same choices as the phone. Nothing is queued until you press Queue.",
    )
    tab.edit_image_button = ttk.Menubutton(actions, text="Edit image...")
    tab.edit_image_menu = tk.Menu(tab.edit_image_button, tearoff=False)
    tab.edit_image_menu.add_command(
        label="Inpaint (Edit Mask)...", command=lambda: tab._open_mask_editor(shown=True)
    )
    tab.edit_image_menu.add_command(
        label="Outpaint (Extend Canvas)...",
        command=lambda: tab._open_outpaint_editor(shown=True),
    )
    tab.edit_image_menu.add_command(label="Repair eyes...", command=lambda: open_eye_repair(tab))
    tab.edit_image_button.configure(menu=tab.edit_image_menu)
    actions.add(tab.edit_image_button)
    attach_tooltip(
        tab.edit_image_button,
        "Inpaint part of the image shown (paint a mask) or extend its canvas (outpaint). Each opens an editor "
        "with its own frozen preview; nothing is queued until you add the prepared job there. "
        "Repair eyes redraws only the eyes.",
    )
    add_frame_action(tab, actions)


def open_eye_repair(tab: Any) -> None:
    from src.gui.eye_repair_dialog import EyeRepairDialog

    path = tab._shown_tool_path("Repair eyes")
    if path is None:
        return
    if tab.app_controller is None:
        messagebox.showwarning(
            "Repair eyes", "The application controller is unavailable.", parent=tab
        )
        return
    EyeRepairDialog(tab, source_path=path, controller=tab.app_controller)


def open_use_picture(tab: Any) -> None:
    from src.gui.use_picture_dialog import UsePictureDialog

    path = tab._shown_tool_path("Use this picture")
    if path is None:
        return
    if tab.app_controller is None:
        messagebox.showwarning(
            "Use this picture", "The application controller is unavailable.", parent=tab
        )
        return
    UsePictureDialog(
        tab,
        source_path=path,
        controller=tab.app_controller,
        open_larger=lambda source: tab._open_outpaint_editor(source=source),
        open_part=lambda source: tab._open_mask_editor(source=source),
    )
