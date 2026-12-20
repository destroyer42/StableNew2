# Subsystem: Learning / GUI
# Role: Compact image comparison table for a discovered-review group.

"""DiscoveredReviewTable — shows all items in a discovered group for comparison."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any

from src.gui.theme_v2 import BODY_LABEL_STYLE, SURFACE_FRAME_STYLE
from src.gui.view_contracts.media_inspector_contract import ViewerNavigator
from src.gui.widgets.media_inspector import MediaInspector as ImageThumbnail
from src.gui.widgets.media_viewer_controls import ViewerStrip
from src.learning.discovered_review_models import (
    RATING_MAX,
    RATING_MIN,
    RATING_UNRATED,
    DiscoveredReviewItem,
)

_RATING_LABELS = {
    RATING_UNRATED: "—",
    1: "★",
    2: "★★",
    3: "★★★",
    4: "★★★★",
    5: "★★★★★",
}


class DiscoveredReviewTable(ttk.Frame):
    """Item comparison table for a single discovered-review group.

    Displays each artifact as a row.  Allows per-item rating selection.

    Callbacks
    ---------
    on_rate_item(item_id, rating):
        Called when the user changes a rating.
    on_item_selected(item_id):
        Called when a row is focused.
    """

    def __init__(
        self,
        master: tk.Misc,
        on_rate_item: Callable[[str, int], None] | None = None,
        on_item_selected: Callable[[str], None] | None = None,
        varying_fields: list[str] | None = None,
        navigation_master: tk.Misc | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, **kwargs)
        self._on_rate_item = on_rate_item
        self._on_item_selected = on_item_selected
        self._varying_fields = varying_fields or []
        self._navigation_master = navigation_master
        self._items: list[DiscoveredReviewItem] = []
        self._rating_vars: dict[str, tk.IntVar] = {}

        self._build_ui()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        external_navigation = self._navigation_master is not None
        navigation_host = self._navigation_master or self
        navigation_host.columnconfigure(0, weight=1)
        navigation_host.rowconfigure(1, weight=1)
        if external_navigation:
            self.rowconfigure(0, weight=1)
        else:
            self.rowconfigure(1, weight=1)
            self.rowconfigure(2, weight=3)

        # header label
        self._header_label = ttk.Label(
            navigation_host,
            text="No group loaded",
            style=BODY_LABEL_STYLE,
            font=("TkDefaultFont", 10, "bold"),
        )
        self._header_label.grid(row=0, column=0, sticky="w", padx=4, pady=(4, 2))

        # table frame
        table_frame = ttk.Frame(navigation_host, style=SURFACE_FRAME_STYLE, padding=2)
        table_frame.grid(row=1, column=0, sticky="nsew", padx=2)
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)

        fixed_cols = (
            ("rating", "stage", "steps", "cfg")
            if external_navigation
            else ("rating", "stage", "model", "sampler", "steps", "cfg")
        )
        varying_cols = tuple(self._varying_fields)
        all_cols = fixed_cols + varying_cols + ("path",)

        self._tree = ttk.Treeview(
            table_frame,
            columns=all_cols,
            show="headings",
            selectmode="browse",
        )
        # Fixed column headings
        self._tree.heading("rating", text="Rating")
        self._tree.heading("stage", text="Stage")
        self._tree.heading("steps", text="Steps")
        self._tree.heading("cfg", text="CFG")
        self._tree.column("rating", width=70, anchor="center")
        self._tree.column("stage", width=70, anchor="center")
        self._tree.column("steps", width=50, anchor="center")
        self._tree.column("cfg", width=50, anchor="center")
        if not external_navigation:
            self._tree.heading("model", text="Model")
            self._tree.heading("sampler", text="Sampler")
            self._tree.column("model", width=160, anchor="w")
            self._tree.column("sampler", width=90, anchor="center")
        # Varying column headings
        for v in varying_cols:
            self._tree.heading(v, text=v)
            self._tree.column(v, width=80, anchor="center")
        # Path column
        self._tree.heading("path", text="File")
        self._tree.column("path", width=140 if external_navigation else 200, anchor="w")

        self._tree.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self._tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        preview_frame = ttk.LabelFrame(self, text="Selected Image", padding=(6, 4))
        preview_frame.grid(
            row=0 if external_navigation else 2,
            column=0,
            sticky="nsew",
            padx=2,
            pady=(0 if external_navigation else 4, 2),
        )
        preview_frame.columnconfigure(0, weight=1)
        preview_frame.rowconfigure(1, weight=1)

        self._preview_meta_var = tk.StringVar(value="Select an item to preview its image")
        ttk.Label(
            preview_frame,
            textvariable=self._preview_meta_var,
            style=BODY_LABEL_STYLE,
            anchor="w",
            justify="left",
        ).grid(row=0, column=0, sticky="ew", pady=(0, 4))

        self._preview_thumbnail = ImageThumbnail(
            preview_frame,
            allow_original=False,
            max_width=1200,
            max_height=1200,
            fit_to_widget=True,
        )
        self._preview_thumbnail.grid(row=1, column=0, sticky="nsew")
        self._preview_thumbnail.clear()
        self._preview_thumbnail.set_viewer_host(
            navigator=ViewerNavigator(position=self._viewer_position, select=self._viewer_select),
            rating_controls=self._build_viewer_rating,
        )

        # rating control strip
        rating_bar = ttk.Frame(self, style=SURFACE_FRAME_STYLE, padding=(4, 2))
        rating_bar.grid(row=1 if external_navigation else 3, column=0, sticky="ew")
        ttk.Label(rating_bar, text="Rate selected:", style=BODY_LABEL_STYLE).pack(
            side="left", padx=(0, 4)
        )
        self._rating_buttons: list[ttk.Button] = []
        for r in range(RATING_MIN, RATING_MAX + 1):
            button = ttk.Button(
                rating_bar,
                text=f"{r}★",
                width=4,
                command=lambda rv=r: self._apply_rating(rv),
            )
            button.pack(side="left", padx=1)
            self._rating_buttons.append(button)
        clear_button = ttk.Button(
            rating_bar,
            text="Clear",
            width=5,
            command=lambda: self._apply_rating(RATING_UNRATED),
        )
        clear_button.pack(side="left", padx=(8, 0))
        self._rating_buttons.append(clear_button)

    # ------------------------------------------------------------------
    # Detached viewer (DETACH-VIEWER): the table stays the selection and rating authority
    # ------------------------------------------------------------------

    def _viewer_position(self) -> tuple[int, int]:
        children = self._tree.get_children()
        selected = self.get_selected_item_id()
        return (children.index(selected) if selected in children else -1), len(children)

    def _viewer_select(self, index: int) -> None:
        item_id = self._tree.get_children()[index]
        self._tree.selection_set(item_id)  # <<TreeviewSelect>> shows it, as a click would
        self._tree.focus(item_id)
        self._tree.see(item_id)

    def _build_viewer_rating(self, strip: ViewerStrip) -> None:
        for button in self._rating_buttons:
            strip.mirror(button)
        strip.status(self._viewer_rating_status)

    def _viewer_rating_status(self) -> str:
        item = self._get_item(self.get_selected_item_id())
        if item is None:
            return ""
        if item.extra_fields.get("artifact_availability") == "missing":
            return "Artifact unavailable — rating is disabled"
        shown = self._tree.set(item.item_id, "rating")
        return "Not rated" if shown == _RATING_LABELS[RATING_UNRATED] else f"Rating: {shown}"

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def load_items(
        self,
        items: list[DiscoveredReviewItem],
        varying_fields: list[str] | None = None,
        group_display_name: str = "",
    ) -> None:
        """Populate the table with *items*."""
        self._items = list(items)
        if varying_fields is not None:
            self._varying_fields = varying_fields
        if group_display_name:
            self._header_label.configure(text=group_display_name)
        self._render_items()

    def refresh_item_rating(self, item_id: str, rating: int) -> None:
        """Update the displayed rating for a single item without full reload."""
        label = _RATING_LABELS.get(rating, "—")
        try:
            self._tree.set(item_id, "rating", label)
        except Exception:
            pass

    def get_selected_item_id(self) -> str | None:
        sel = self._tree.selection()
        return sel[0] if sel else None

    # ------------------------------------------------------------------
    # Render
    # ------------------------------------------------------------------

    def _render_items(self) -> None:
        self._tree.delete(*self._tree.get_children())
        for item in self._items:
            rating_label = _RATING_LABELS.get(item.rating, "—")
            fixed_values = (
                (rating_label, item.stage, item.steps, f"{item.cfg_scale:.1f}")
                if self._navigation_master is not None
                else (
                    rating_label,
                    item.stage,
                    _truncate(item.model, 24),
                    item.sampler,
                    item.steps,
                    f"{item.cfg_scale:.1f}",
                )
            )
            varying_values = tuple(
                str(item.extra_fields.get(f, getattr(item, f, "—")) or "—")
                for f in self._varying_fields
            )
            unavailable = item.extra_fields.get("artifact_availability") == "missing"
            path_prefix = "[missing] " if unavailable else ""
            path_value = (path_prefix + _truncate(item.artifact_path, 40),)
            self._tree.insert(
                "",
                "end",
                iid=item.item_id,
                values=fixed_values + varying_values + path_value,
            )
        self._select_initial_item()

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    def _on_tree_select(self, _event: Any = None) -> None:
        item_id = self.get_selected_item_id()
        self._update_preview(item_id)
        if item_id and self._on_item_selected:
            self._on_item_selected(item_id)

    def _apply_rating(self, rating: int) -> None:
        item_id = self.get_selected_item_id()
        if not item_id:
            return
        item = self._get_item(item_id)
        if item is None or item.extra_fields.get("artifact_availability") == "missing":
            self._preview_meta_var.set("Artifact unavailable — rating is disabled")
            return
        self.refresh_item_rating(item_id, rating)
        if self._on_rate_item:
            self._on_rate_item(item_id, rating)

    def _select_initial_item(self) -> None:
        children = self._tree.get_children()
        if not children:
            self._update_preview(None)
            return
        first_item_id = children[0]
        self._tree.selection_set(first_item_id)
        self._tree.focus(first_item_id)
        self._update_preview(first_item_id)
        if self._on_item_selected:
            self._on_item_selected(first_item_id)

    def _update_preview(self, item_id: str | None) -> None:
        item = self._get_item(item_id)
        if item is None:
            self._preview_meta_var.set("Select an item to preview its image")
            self._preview_thumbnail.clear()
            return
        dimensions = ""
        if item.width and item.height:
            dimensions = f"{item.width} x {item.height}"
        unavailable = item.extra_fields.get("artifact_availability") == "missing"
        meta_parts = [
            part
            for part in (item.stage, item.model, item.sampler, dimensions)
            if part
        ]
        if unavailable:
            meta_parts.append("Artifact unavailable")
        self._preview_meta_var.set(" | ".join(meta_parts) or "Image selected")
        if unavailable:
            self._preview_thumbnail.clear()
        else:
            self._preview_thumbnail.set_image_reference(item.artifact_path, subject=item)

    def _get_item(self, item_id: str | None) -> DiscoveredReviewItem | None:
        if not item_id:
            return None
        for item in self._items:
            if item.item_id == item_id:
                return item
        return None


def _truncate(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    return "…" + text[-(max_len - 1) :]
