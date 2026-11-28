"""Detached media viewer controls (DETACH-VIEWER): Previous/Next, hover arrows and the host's own rating row.

Presentation only. The host keeps its list selection and its rating handlers: navigation goes through its
``ViewerNavigator``, and every rating control here invokes the host's own control or handler and copies its
enabled state, so there is no second selection or rating path.

The controls re-read the host every ``SYNC_MS`` while the window is open. Hosts change their state from many
places (worker results, filters, other buttons); reading it back is simpler and harder to miss than hooking each.
"""

from __future__ import annotations

import logging
import tkinter as tk
from collections.abc import Callable, Sequence
from functools import partial
from tkinter import ttk
from typing import Any

from PIL import Image, ImageDraw, ImageTk

from src.gui.view_contracts.media_inspector_contract import ViewerNavigator
from src.gui.widgets.flow_row_v2 import FlowRow

logger = logging.getLogger(__name__)

SYNC_MS = 200
OVERLAY_TAG = "viewer-nav"
_CLICK_SLOP = 5
_OVERLAY_SIZE = (44, 88)
_TEXT_ENTRY_CLASSES = frozenset(
    {"Entry", "TEntry", "Text", "Spinbox", "TSpinbox", "Combobox", "TCombobox"}
)
_CONTROL_AND_ALT = 0x4 | 0x20000  # Windows reports Alt as 0x20000; 0x8 is NumLock there


def _is_shortcut(event: Any) -> bool:
    """False while the operator is typing in a field or holding Control/Alt."""

    try:
        typing = event.widget.winfo_class() in _TEXT_ENTRY_CLASSES
    except (tk.TclError, AttributeError):
        return False
    state = event.state if isinstance(event.state, int) else 0
    return not typing and not state & _CONTROL_AND_ALT


class ViewerStrip:
    """The row under the detached image that a host fills with mirrors of its own rating controls."""

    def __init__(self, master: tk.Misc, window: tk.Toplevel) -> None:
        self.window = window
        self.row = FlowRow(master, style="Panel.TFrame", gap=6)
        self._syncs: list[Callable[[], None]] = []
        self._status: Callable[[], str] | None = None

    def mirror(self, source: ttk.Button, *, shown: Callable[[], bool] | None = None) -> ttk.Button:
        """A button that invokes the host's ``source`` button and follows its text and enabled state."""

        button = ttk.Button(
            self.row,
            style=str(source.cget("style")) or "Dark.TButton",
            width=source.cget("width"),
            command=lambda: self.run(source.invoke),
        )

        def sync() -> None:
            if str(button.cget("text")) != str(source.cget("text")):
                button.configure(text=source.cget("text"))
            button.state(["disabled" if source.instate(["disabled"]) else "!disabled"])
            if shown is not None:
                self.row.set_shown(button, shown())

        self._add(button, sync)
        return button

    def radios(self, label: str, variable: tk.Variable, sources: Sequence[ttk.Radiobutton]) -> None:
        """Mirror a radio group on the host's own variable; choosing one invokes the host's radio."""

        self.label(label)
        for source in sources:
            radio = ttk.Radiobutton(
                self.row,
                text=source.cget("text"),
                value=source.cget("value"),
                variable=variable,
                style=str(source.cget("style")) or "Dark.TRadiobutton",
                command=partial(self.run, source.invoke),
            )

            def sync(radio: ttk.Radiobutton = radio, source: ttk.Radiobutton = source) -> None:
                radio.state(["disabled" if source.instate(["disabled"]) else "!disabled"])

            self._add(radio, sync)

    def spinbox(self, variable: tk.Variable, *, from_: int, to: int) -> ttk.Spinbox:
        """A second editor of the host's own variable."""

        box = ttk.Spinbox(
            self.row,
            from_=from_,
            to=to,
            increment=1,
            textvariable=variable,
            width=4,
            style="Dark.TSpinbox",
        )
        self.row.add(box)
        return box

    def label(self, text: str) -> None:
        self.row.add(ttk.Label(self.row, text=text, style="Dark.TLabel"))

    def status(self, getter: Callable[[], str]) -> None:
        """What the host currently records for the shown item, read on every sync."""

        self._status = getter

    def key(self, sequence: str, handler: Callable[[], object]) -> None:
        """Bind one of the host's shortcuts on the viewer window (ignored while typing in a field)."""

        def on_key(event: Any) -> str | None:
            if not _is_shortcut(event):
                return None
            self.run(handler)
            return "break"

        self.window.bind(sequence, on_key, add="+")

    def run(self, action: Callable[[], object]) -> None:
        action()
        self.sync()

    def sync(self) -> None:
        try:
            for sync in self._syncs:
                sync()
        except tk.TclError:
            logger.debug("Viewer rating controls are being destroyed")

    def status_text(self) -> str:
        return self._status() if self._status is not None else ""

    def _add(self, widget: tk.Widget, sync: Callable[[], None]) -> None:
        self.row.add(widget)
        self._syncs.append(sync)
        sync()


class ViewerControls:
    """One detached window's navigation and rating chrome; closed by the inspector that owns the window."""

    def __init__(
        self,
        window: tk.Toplevel,
        container: tk.Misc,
        *,
        navigator: ViewerNavigator | None,
        rating_controls: Callable[[ViewerStrip], object] | None,
    ) -> None:
        self.window = window
        self.navigator = navigator
        self.closed = False
        self._after_id: str | None = None
        self._hover: tuple[tk.Canvas, int] | None = None
        self._drawn: tuple[tk.Canvas, tuple[Any, ...]] | None = None
        self._press: tuple[tk.Canvas, int, int] | None = None
        self._arrows: dict[int, ImageTk.PhotoImage] = {}
        self.position_var = tk.StringVar(master=window)
        self.status_var = tk.StringVar(master=window)
        self.strip: ViewerStrip | None = None
        # Packed from the bottom before the image area, so a small window shrinks the image, not the controls.
        dock = ttk.Frame(container, style="Panel.TFrame")
        dock.pack(side="bottom", fill="x")
        if navigator is not None:
            self._build_navigation(dock)
        if rating_controls is not None:
            self.strip = ViewerStrip(dock, window)
            rating_controls(self.strip)
            ttk.Label(dock, textvariable=self.status_var, style="Muted.TLabel").pack(
                fill="x", pady=(4, 0)
            )
            self.strip.row.pack(fill="x", pady=(4, 0))
        self._tick()

    def _build_navigation(self, dock: tk.Misc) -> None:
        row = ttk.Frame(dock, style="Panel.TFrame")
        row.pack(pady=(6, 0))
        self.prev_button = ttk.Button(
            row, text="◀ Previous", style="Dark.TButton", command=lambda: self.step(-1)
        )
        self.prev_button.pack(side="left")
        ttk.Label(
            row, textvariable=self.position_var, style="Dark.TLabel", width=11, anchor="center"
        ).pack(side="left", padx=6)
        self.next_button = ttk.Button(
            row, text="Next ▶", style="Dark.TButton", command=lambda: self.step(1)
        )
        self.next_button.pack(side="left")
        self.window.bind("<Left>", lambda event: self._on_arrow_key(event, -1))
        self.window.bind("<Right>", lambda event: self._on_arrow_key(event, 1))

    # -- navigation ---------------------------------------------------------------------------------------------------

    def step(self, delta: int) -> None:
        if self.closed or self.navigator is None:
            return
        if delta < 0:
            self.navigator.prev()
        else:
            self.navigator.next()
        self.sync()

    def _on_arrow_key(self, event: Any, delta: int) -> str | None:
        if not _is_shortcut(event):
            return None
        self.step(delta)
        return "break"

    # -- state --------------------------------------------------------------------------------------------------------

    def sync(self) -> None:
        """Re-read the host's position and rating state."""

        if self.closed:
            return
        try:
            if self.navigator is not None:
                index, count = self.navigator.position()
                self.prev_button.state(["!disabled" if self.navigator.can_prev() else "disabled"])
                self.next_button.state(["!disabled" if self.navigator.can_next() else "disabled"])
                self.position_var.set(f"{index + 1 if index >= 0 else '–'} / {count}")
            if self.strip is not None:
                self.strip.sync()
                status = self.strip.status_text()
                if status != self.status_var.get():
                    self.status_var.set(status)
            self.redraw()
        except tk.TclError:
            logger.debug("Viewer host is being destroyed")

    def status_text(self) -> str:
        return self.status_var.get()

    def _tick(self) -> None:
        self._after_id = None
        if self.closed:
            return
        self.sync()
        self._after_id = self.window.after(SYNC_MS, self._tick)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self._after_id is not None:
            try:
                self.window.after_cancel(self._after_id)
            except tk.TclError:
                logger.debug("Viewer window already destroyed")
            self._after_id = None
        self._hover = self._drawn = self._press = None
        self._arrows.clear()

    # -- hover arrows -------------------------------------------------------------------------------------------------

    def bind_surface(self, canvas: tk.Canvas) -> None:
        """Give an image or video canvas the translucent edge arrows (only hosts with a list have them)."""

        if self.navigator is None:
            return
        canvas.bind("<Motion>", self._on_motion, add="+")
        canvas.bind("<Leave>", self._on_leave, add="+")
        canvas.bind("<ButtonPress-1>", self._on_press, add="+")
        canvas.bind("<ButtonRelease-1>", self._on_release, add="+")

    def _side(self, canvas: tk.Canvas, x: int) -> int:
        """-1 / 1 when ``x`` is on an edge that leads somewhere, else 0."""

        if self.navigator is None:
            return 0
        width = canvas.winfo_width()
        edge = max(48, min(120, int(width * 0.18)))
        if x <= edge:
            return -1 if self.navigator.can_prev() else 0
        if x >= width - edge:
            return 1 if self.navigator.can_next() else 0
        return 0

    def _on_motion(self, event: Any) -> None:
        self._hover = (event.widget, event.x)
        self.redraw()

    def _on_leave(self, _event: Any) -> None:
        self._hover = None
        self.redraw()

    def _on_press(self, event: Any) -> None:
        self.window.focus_set()  # a click on the picture hands the keys back from a rating field
        self._press = (
            (event.widget, event.x, event.y) if self._side(event.widget, event.x) else None
        )

    def _on_release(self, event: Any) -> None:
        # A drag pans the image; only a click that stayed put changes the item.
        press, self._press = self._press, None
        if press is None or press[0] is not event.widget:
            return
        if abs(event.x - press[1]) > _CLICK_SLOP or abs(event.y - press[2]) > _CLICK_SLOP:
            return
        side = self._side(event.widget, event.x)
        if side:
            self.step(side)

    def redraw(self) -> None:
        """Draw the arrow under the pointer, or remove it; cheap when nothing changed."""

        canvas, x = self._hover if self._hover is not None else (None, 0)
        if canvas is not None and not canvas.winfo_exists():
            canvas = self._hover = None
        side = self._side(canvas, x) if canvas is not None else 0
        wanted: tuple[Any, ...] = ()
        if canvas is not None and side:
            width, height = canvas.winfo_width(), canvas.winfo_height()
            left = 8 + _OVERLAY_SIZE[0] // 2
            wanted = (
                side,
                canvas.canvasx(left if side < 0 else width - left),
                canvas.canvasy(height // 2),
            )
        if self._drawn is not None:
            drawn, state = self._drawn
            if drawn.winfo_exists():
                if drawn is canvas and state == wanted and drawn.find_withtag(OVERLAY_TAG):
                    return
                drawn.delete(OVERLAY_TAG)
                drawn.configure(cursor="")
            self._drawn = None
        if canvas is None or not side:
            return
        canvas.create_image(wanted[1], wanted[2], image=self._arrow(side), tags=OVERLAY_TAG)
        canvas.configure(cursor="hand2")
        self._drawn = (canvas, wanted)

    def _arrow(self, side: int) -> ImageTk.PhotoImage:
        """A small translucent chevron, drawn once per window (no file is read)."""

        if side not in self._arrows:
            width, height = _OVERLAY_SIZE
            image = Image.new("RGBA", _OVERLAY_SIZE, (0, 0, 0, 0))
            draw = ImageDraw.Draw(image)
            draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=12, fill=(0, 0, 0, 110))
            points = [(28, 30), (16, 44), (28, 58)]
            if side > 0:
                points = [(width - px, py) for px, py in points]
            draw.line(points, fill=(255, 255, 255, 210), width=5, joint="curve")
            self._arrows[side] = ImageTk.PhotoImage(image, master=self.window)
        return self._arrows[side]


__all__ = ["OVERLAY_TAG", "SYNC_MS", "ViewerControls", "ViewerStrip"]
