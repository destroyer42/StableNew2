"""The PC's Help window (HELP-WIKI HW-4): search, areas and the pages of ``help/``, opened by the header's Help button or F1.

F1 opens the page of the control under the pointer, else of the focused one. The window is an ordinary one: it takes no
grab, and opening it again brings it forward. The pages are read when they are first needed.
"""

from __future__ import annotations

import contextlib
import tkinter as tk
import webbrowser
from collections.abc import Callable, Mapping
from datetime import date
from functools import partial
from tkinter import ttk
from typing import Any

from src.gui.help_tooltip import help_id_of
from src.gui.theme_v2 import (
    DARK_CHECKBUTTON_STYLE,
    DARK_ENTRY_STYLE,
    MUTED_LABEL_STYLE,
    SECONDARY_BUTTON_STYLE,
    SURFACE_FRAME_STYLE,
    style_text_widget,
)
from src.gui.ui_tokens import TOKENS
from src.help_wiki import HelpPage, all_pages, find, get, page_of

GUIDANCE_TICK = "Show the guidance panels on every tab"
INTRO = (
    "Choose a page on the left, or search for a word.",
    "To read about one control, rest the pointer on it, or select it with the keyboard, and press F1.",
)
_AREA = "area:"


def _rows(header: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    """A header's list of small records; anything else in it is left out."""

    found = header.get(key)
    return [row for row in found if isinstance(row, dict)] if isinstance(found, list) else []


def _day(value: Any) -> str:
    try:
        found = date.fromisoformat(str(value))
    except ValueError:
        return str(value)
    return f"{found.day} {found:%B %Y}"


class HelpWindow(tk.Toplevel):
    """One help window. ``open_link`` opens an outside address."""

    def __init__(
        self,
        master: tk.Misc,
        app_state: Any = None,
        *,
        open_link: Callable[[str], Any] = webbrowser.open,
    ) -> None:
        super().__init__(master)
        self.title("StableNew Help")
        self.configure(bg=TOKENS.colors.surface_secondary)
        width = min(980, self.winfo_screenwidth() - 24)
        height = min(700, self.winfo_screenheight() - 96)
        self.geometry(f"{width}x{height}")
        self._app_state = app_state
        self._open_link = open_link
        self.current: str | None = None
        self._history: list[str | None] = []
        #: What each link in the text does, in reading order; its text tag is ``link-<number>``.
        self._links: list[Callable[[], Any]] = []
        self._link_at: int | None = None

        body = ttk.Frame(self, style=SURFACE_FRAME_STYLE, padding=TOKENS.spacing.md)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(1, weight=1)
        self._build_list(body)
        self._build_page(body)
        self._build_tick(body)

        self.bind("<Escape>", lambda _event: self.destroy())
        self.bind("<Alt-Left>", self._on_back_key)
        self._fill_list()
        self._draw()

    # --- parts ---------------------------------------------------------------
    def _build_list(self, body: ttk.Frame) -> None:
        gap = TOKENS.spacing.sm
        search = ttk.Frame(body, style=SURFACE_FRAME_STYLE)
        search.grid(row=0, column=0, sticky="ew", padx=(0, gap), pady=(0, gap))
        search.columnconfigure(1, weight=1)
        ttk.Label(search, text="Search", style=MUTED_LABEL_STYLE).grid(
            row=0, column=0, padx=(0, gap)
        )
        self.search_var = tk.StringVar(master=self)
        self.search_entry = ttk.Entry(search, textvariable=self.search_var, style=DARK_ENTRY_STYLE)
        self.search_entry.grid(row=0, column=1, sticky="ew")
        self.search_entry.bind("<Down>", self._enter_list)
        self.search_entry.bind("<Return>", self._open_first)
        self.search_var.trace_add("write", lambda *_args: self._fill_list())

        frame = ttk.Frame(body, style=SURFACE_FRAME_STYLE)
        frame.grid(row=1, column=0, sticky="ns", padx=(0, gap))
        frame.rowconfigure(0, weight=1)
        self.page_list = ttk.Treeview(frame, show="tree", selectmode="browse")
        self.page_list.column("#0", width=280)
        self.page_list.grid(row=0, column=0, sticky="ns")
        bar = ttk.Scrollbar(frame, orient="vertical", command=self.page_list.yview)
        bar.grid(row=0, column=1, sticky="ns")
        self.page_list.configure(yscrollcommand=bar.set)
        self.page_list.bind("<ButtonRelease-1>", self._on_list_click)
        self.page_list.bind("<Return>", lambda _event: self._open_selected())

    def _build_page(self, body: ttk.Frame) -> None:
        self.back_button = ttk.Button(
            body, text="Back", style=SECONDARY_BUTTON_STYLE, command=self.back
        )
        self.back_button.grid(row=0, column=1, sticky="w", pady=(0, TOKENS.spacing.sm))
        frame = ttk.Frame(body, style=SURFACE_FRAME_STYLE)
        frame.grid(row=1, column=1, sticky="nsew")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        kind = TOKENS.typography
        self.text = tk.Text(
            frame,
            wrap="word",
            width=40,
            height=10,
            padx=TOKENS.spacing.lg,
            pady=TOKENS.spacing.md,
            font=(kind.family, kind.size_sm),
            state="disabled",
            takefocus=True,
        )
        style_text_widget(self.text, elevated=True)
        self.text.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(frame, orient="vertical", command=self.text.yview)
        bar.grid(row=0, column=1, sticky="ns")
        self.text.configure(yscrollcommand=bar.set)

        after = TOKENS.spacing.sm
        self.text.tag_configure("line", spacing3=after)
        self.text.tag_configure(
            "title",
            font=(kind.family, kind.size_lg, "bold"),
            foreground=TOKENS.colors.accent_primary,
            spacing3=after,
        )
        self.text.tag_configure(
            "heading", font=(kind.family, kind.size_md, "bold"), spacing1=after, spacing3=after
        )
        self.text.tag_configure("bold", font=(kind.family, kind.size_sm, "bold"))
        self.text.tag_configure("item", lmargin1=12, lmargin2=24, spacing3=TOKENS.spacing.xs)
        self.text.tag_configure("muted", foreground=TOKENS.colors.text_muted)
        self.text.tag_configure("link", underline=True, foreground=TOKENS.colors.status_info)
        self.text.tag_configure(
            "link_focus",
            foreground=TOKENS.colors.focus_ring,
            background=TOKENS.colors.surface_selected,
        )
        self.text.tag_bind("link", "<Enter>", lambda _event: self.text.configure(cursor="hand2"))
        self.text.tag_bind("link", "<Leave>", lambda _event: self.text.configure(cursor=""))
        self.text.bind("<Tab>", lambda _event: self._step_link(1))
        self.text.bind("<Shift-Tab>", lambda _event: self._step_link(-1))
        self.text.bind("<Return>", lambda _event: self._follow_focused())
        self.text.bind("<FocusOut>", lambda _event: self._focus_link(None))

    def _build_tick(self, body: ttk.Frame) -> None:
        self.guidance_var = tk.BooleanVar(master=self, value=False)
        self.guidance_tick = ttk.Checkbutton(
            body,
            text=GUIDANCE_TICK,
            variable=self.guidance_var,
            style=DARK_CHECKBUTTON_STYLE,
            command=self._on_tick,
        )
        self.guidance_tick.grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(TOKENS.spacing.sm, 0)
        )
        if self._app_state is None:
            self.guidance_tick.state(["disabled"])
            return
        self._app_state.subscribe("help_mode", self._sync_tick)
        self._sync_tick()

    # --- the tick ------------------------------------------------------------
    def _on_tick(self) -> None:
        self._app_state.set_help_mode_enabled(self.guidance_var.get())

    def _sync_tick(self) -> None:
        with contextlib.suppress(tk.TclError):  # a queued notice may come after the window closed
            self.guidance_var.set(bool(self._app_state.help_mode_enabled))

    def destroy(self) -> None:
        if self._app_state is not None:
            self._app_state.unsubscribe("help_mode", self._sync_tick)
        super().destroy()

    # --- the list ------------------------------------------------------------
    def _fill_list(self) -> None:
        self.page_list.delete(*self.page_list.get_children())
        words = self.search_var.get().strip()
        if words:
            found = find(words)
            for entry in found:
                parent = get(entry.page_id)
                on_page = f" ({parent.name})" if parent and entry.id != entry.page_id else ""
                self.page_list.insert("", "end", iid=entry.id, text=f"{entry.name}{on_page}")
            if not found:
                self.page_list.insert("", "end", iid=_AREA, text="No page has these words")
            return
        for page in sorted(all_pages(), key=lambda row: row.entry.name.lower()):
            area = page.id.split(".", 1)[0]
            if not self.page_list.exists(_AREA + area):
                name = area.replace("_", " ").capitalize()
                self.page_list.insert("", "end", iid=_AREA + area, text=name, open=True)
            self.page_list.insert(_AREA + area, "end", iid=page.id, text=page.entry.name)
        for place, area in enumerate(sorted(self.page_list.get_children())):
            self.page_list.move(area, "", place)
        self._mark_current()

    def _mark_current(self) -> None:
        entry = get(self.current) if self.current else None
        for row in (entry.id, entry.page_id) if entry else ():
            if self.page_list.exists(row):
                self.page_list.selection_set(row)
                self.page_list.focus(row)
                self.page_list.see(row)
                return

    def _enter_list(self, _event: tk.Event) -> str:
        rows = self.page_list.get_children()
        if rows:
            self.page_list.focus_set()
            self.page_list.focus(rows[0])
            self.page_list.selection_set(rows[0])
        return "break"

    def _open_first(self, _event: tk.Event) -> str:
        found = find(self.search_var.get())
        if found:
            self.open_page(found[0].id)
        return "break"

    def _on_list_click(self, event: tk.Event) -> None:
        if self.page_list.identify_row(event.y):
            self._open_selected()

    def _open_selected(self) -> None:
        for row in self.page_list.selection():
            if not row.startswith(_AREA):
                self.open_page(row)

    # --- pages ---------------------------------------------------------------
    def open_page(self, help_id: str) -> None:
        """Show the page of an id, at the setting when the id is a setting's; an unknown id changes nothing."""

        if help_id == self.current or get(help_id) is None:
            return
        self._history.append(self.current)
        self.current = help_id
        self._draw()

    def back(self) -> None:
        if self._history:
            self.current = self._history.pop()
            self._draw()

    def _on_back_key(self, _event: tk.Event) -> str:
        self.back()
        return "break"

    def _draw(self) -> None:
        self.back_button.state(["!disabled" if self._history else "disabled"])
        for number in range(len(self._links)):
            self.text.tag_delete(f"link-{number}")
        self._links, self._link_at = [], None
        self.text.configure(state="normal", cursor="")
        self.text.delete("1.0", "end")
        page = page_of(self.current) if self.current else None
        if page is None:
            self._put("Help", "title")
            for line in INTRO:
                self._put(line, "line")
        else:
            self._draw_page(page)
        self.text.configure(state="disabled")
        self.text.yview("1.0")
        if page is not None and self.current != page.id:
            self.text.yview(f"id:{self.current}")
        self._mark_current()

    def _put(self, words: str, *tags: str) -> None:
        self.text.insert("end", f"{words}\n", tags)

    def _put_link(self, words: str, action: Callable[[], Any], *tags: str) -> None:
        tag = f"link-{len(self._links)}"
        self._links.append(action)
        self.text.insert("end", words, (*tags, "link", tag))
        self.text.tag_bind(tag, "<ButtonRelease-1>", lambda _event: action())

    def _put_outside_link(self, words: str, url: str, *tags: str) -> None:
        if url.startswith("https://"):
            self._put_link(words, lambda: self._open_link(url), *tags)
        else:
            self.text.insert("end", words, tags)

    def _draw_page(self, page: HelpPage) -> None:
        header = page.header
        self._put(page.entry.name, "title")
        for line in page.entry.lines:
            self._put(line, "line")
        if page.settings:
            self._put("Settings", "heading")
        for row in page.settings:
            self.text.mark_set(f"id:{row.id}", "end-1c")
            self.text.mark_gravity(f"id:{row.id}", "left")
            self._put(row.name, "bold")
            for line in row.lines:
                self._put(line, "line")
        for kind, spans in page.blocks:
            tag = kind if kind in ("heading", "item") else "line"
            if kind == "item":
                self.text.insert("end", "\u2022 ", tag)
            for span in spans:
                if span[0] == "link":
                    self._put_outside_link(span[1], span[2], tag)
                else:
                    self.text.insert("end", span[1], (tag, "bold") if span[0] == "bold" else tag)
            self._put("", tag)
        self._draw_footer(header)

    def _draw_footer(self, header: Mapping[str, Any]) -> None:
        measured = _rows(header, "measured")
        if measured:
            self._put("Measured", "heading")
        for row in measured:
            how = f"{row.get('value')}. {row.get('how')} ({_day(row.get('date'))})"
            self._put(f"\u2022 {how}", "item")
        self._put("Where to find it", "heading")
        self._put(str(header["where"]), "line")
        names = header.get("related")
        related = (
            [entry for name in names if (entry := get(str(name)))]
            if isinstance(names, list)
            else []
        )
        if related:
            self._put("Related pages", "heading")
        for entry in related:
            self._put_link(entry.name, partial(self.open_page, entry.id), "item")
            self._put("", "item")
        links = _rows(header, "links")
        if links:
            self._put("Links (open in your browser)", "heading")
        for row in links:
            self._put_outside_link(str(row.get("title")), str(row.get("url")), "item")
            self._put("", "item")
        self._put(f"Checked {_day(header['checked'])}", "muted")

    # --- links by keyboard ---------------------------------------------------
    def _focus_link(self, number: int | None) -> None:
        self._link_at = number
        self.text.tag_remove("link_focus", "1.0", "end")
        if number is not None:
            start, end = self.text.tag_ranges(f"link-{number}")[:2]
            self.text.tag_add("link_focus", start, end)
            self.text.see(start)

    def _step_link(self, step: int) -> str | None:
        """Tab goes from link to link, then on to the next control as usual."""

        if self._link_at is None:
            number = 0 if step > 0 else len(self._links) - 1
        else:
            number = self._link_at + step
        if 0 <= number < len(self._links):
            self._focus_link(number)
            return "break"
        self._focus_link(None)
        return None

    def _follow_focused(self) -> str:
        if self._link_at is not None:
            self._links[self._link_at]()
        return "break"


class HelpHost:
    """Owns the one help window, the header's Help button and F1."""

    def __init__(self, root: tk.Misc, app_state: Any = None) -> None:
        self._root = root
        self._app_state = app_state
        self.window: HelpWindow | None = None

    def install(self, button: ttk.Button) -> None:
        button.configure(command=self.open)
        self._root.bind_all("<F1>", self._on_f1)
        button.bind("<Destroy>", self._close, add="+")

    def open(self, help_id: str | None = None) -> HelpWindow:
        """Bring the window forward, at a page when one is named; otherwise it keeps the page it shows."""

        window = self.window
        if window is None or not window.winfo_exists():
            window = self.window = HelpWindow(self._root, self._app_state)
        if help_id:
            window.open_page(help_id)
        window.deiconify()
        window.lift()
        (window.text if help_id else window.search_entry).focus_set()
        return window

    def _on_f1(self, _event: tk.Event) -> str:
        # A dialog that holds the grab would leave the help window visible but dead.
        if not self._root.tk.call("grab", "current"):
            self.open(self._help_id_here())
        return "break"

    def _help_id_here(self) -> str | None:
        """The help id of the control under the pointer, else of the focused one."""

        def pointed() -> tk.Misc | None:
            return self._root.winfo_containing(*self._root.winfo_pointerxy())

        for where in (pointed, self._root.focus_get):
            try:
                found = help_id_of(where())
            except (KeyError, tk.TclError):  # a combobox's own list is no tkinter widget
                continue
            if found:
                return found
        return None

    def _close(self, _event: tk.Event) -> None:
        with contextlib.suppress(tk.TclError):
            self._root.unbind_all("<F1>")
            if self.window is not None and self.window.winfo_exists():
                self.window.destroy()
