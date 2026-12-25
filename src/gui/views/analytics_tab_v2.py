"""The Analytics tab (ANALYTICS-1): the owner's model catalogue as seven read-only sections.

Overview, Image, Video, AI gateway, Feature matrix, Things to test and Gaps, all drawn from one exported
``model_catalogue_v1`` file in the app's own state folder (``src.analytics.model_catalogue``; created with
``python -m tools.model_catalogue.export``). The file is read on a pooled worker, never on the Tk thread, and
"Reload" reads it again. A missing, broken or newer file is a short message, not an error.

Read-only: this tab starts no job, changes no setting and uses no network. Sorting, filtering and every figure come
from ``src.analytics.catalogue_view``, which has no Tk, so the phone page can show the same numbers.
"""

from __future__ import annotations

import logging
import tkinter as tk
from collections.abc import Callable
from functools import partial
from pathlib import Path
from tkinter import ttk
from typing import Any

from src.analytics import catalogue_refresh
from src.analytics import catalogue_view as cv
from src.analytics import model_catalogue as mc
from src.gui.ui_dispatcher import tk_dispatcher_for
from src.gui.view_contracts.background_work import BackgroundWorkRunner, WorkOutcome, pooled_spawn
from src.gui.views.analytics_next_tests import NextTestsPane

logger = logging.getLogger(__name__)

TAB_ID = "analytics"

_WARM = "#2f6f9f"
_COLD = "#b8651b"
_OTHER = "#666666"
_STATE_COLOUR = {
    "validated": "#2e7d32",
    "tested": "#6a9f3a",
    "built": "#c9a227",
    "branch": "#8e6bbf",
    "no": "#b0b0b0",
    "unknown": "#e0e0e0",
}
_ROW_H = 26
_LABEL_W = 330


class BarChartCanvas(tk.Canvas):
    """Horizontal bars of seconds with the low-high range; a click on a row reports it."""

    def __init__(self, parent: tk.Misc, on_select: Callable[[cv.BarRow], None], **kw: Any) -> None:
        super().__init__(parent, height=280, background="white", highlightthickness=0, **kw)
        self._on_select = on_select
        self._bars: tuple[cv.BarRow, ...] = ()
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._click)
        self._max = 1.0
        self._empty = "Nothing to draw."

    def set_chart(self, chart: cv.BarChart, empty: str = cv.NO_BARS) -> None:
        self._bars = chart.bars
        self._max = chart.max_seconds or 1.0
        self._empty = empty
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        if not self._bars:
            self.create_text(12, 14, anchor="nw", text=self._empty, fill="#444444")
            self.configure(scrollregion=(0, 0, 10, 40))
            return
        width = max(self.winfo_width(), 520)
        plot_w = max(width - _LABEL_W - 110, 120)
        for index, bar in enumerate(self._bars):
            y = 8 + index * _ROW_H
            colour = (
                _WARM if bar.warm_cold == "warm" else _COLD if bar.warm_cold == "cold" else _OTHER
            )
            self.create_text(
                _LABEL_W - 6,
                y + 9,
                anchor="e",
                text=bar.label[:48],
                fill="#222222",
                tags=(f"r{index}",),
            )
            x1 = _LABEL_W + plot_w * bar.seconds / self._max
            self.create_rectangle(
                _LABEL_W, y + 2, x1, y + 16, fill=colour, outline="", tags=(f"r{index}",)
            )
            if bar.low is not None and bar.high is not None:
                lx = _LABEL_W + plot_w * bar.low / self._max
                hx = _LABEL_W + plot_w * bar.high / self._max
                self.create_line(lx, y + 9, hx, y + 9, fill="#111111", width=1)
                self.create_line(lx, y + 4, lx, y + 14, fill="#111111")
                self.create_line(hx, y + 4, hx, y + 14, fill="#111111")
            text = f"{cv.seconds_text(bar.seconds)} {bar.warm_cold}, {bar.host}"
            self.create_text(
                max(x1, _LABEL_W + (bar.high or 0) * plot_w / self._max) + 6,
                y + 9,
                anchor="w",
                text=text,
                fill="#222222",
                font=("TkDefaultFont", 8),
            )
        self.configure(scrollregion=(0, 0, width, 16 + len(self._bars) * _ROW_H))

    def _click(self, event: tk.Event) -> None:
        y = self.canvasy(event.y)
        index = int((y - 8) // _ROW_H)
        if 0 <= index < len(self._bars):
            self._on_select(self._bars[index])

    def select_index(self, index: int) -> None:
        if 0 <= index < len(self._bars):
            self._on_select(self._bars[index])


class MatrixCanvas(tk.Canvas):
    """Models down, features across; each cell has a colour and a letter. A click shows its evidence."""

    _CELL_W, _CELL_H, _HEAD_H, _SIDE_W = 34, 24, 150, 240

    def __init__(
        self, parent: tk.Misc, on_select: Callable[[cv.MatrixCell, str, str], None], **kw: Any
    ) -> None:
        super().__init__(parent, background="white", highlightthickness=0, **kw)
        self._on_select = on_select
        self._view = cv.MatrixView((), (), {})
        self.bind("<Button-1>", self._click)

    def set_matrix(self, view: cv.MatrixView) -> None:
        self._view = view
        self.delete("all")
        if not view.models:
            self.create_text(12, 14, anchor="nw", text=cv.NO_CELLS, fill="#444444")
            self.configure(scrollregion=(0, 0, 10, 40))
            return
        for col, feature in enumerate(view.features):
            x = self._SIDE_W + col * self._CELL_W + self._CELL_W // 2
            self.create_text(
                x,
                self._HEAD_H - 4,
                anchor="sw",
                angle=90,
                text=feature[:26],
                font=("TkDefaultFont", 8),
            )
        for row, model in enumerate(view.models):
            y = self._HEAD_H + row * self._CELL_H
            self.create_text(self._SIDE_W - 6, y + self._CELL_H // 2, anchor="e", text=model[:36])
            for col, feature in enumerate(view.features):
                cell = view.cells.get((model, feature))
                x = self._SIDE_W + col * self._CELL_W
                if cell is None:
                    self.create_rectangle(
                        x, y, x + self._CELL_W, y + self._CELL_H, fill="#f5f5f5", outline="#ffffff"
                    )
                    continue
                self.create_rectangle(
                    x,
                    y,
                    x + self._CELL_W,
                    y + self._CELL_H,
                    fill=_STATE_COLOUR[cell.state],
                    outline="#ffffff",
                )
                dark = cell.state in ("validated", "branch", "tested")
                self.create_text(
                    x + self._CELL_W // 2,
                    y + self._CELL_H // 2,
                    text=cell.letter,
                    fill="white" if dark else "#111111",
                    font=("TkDefaultFont", 9, "bold"),
                )
        self.configure(
            scrollregion=(
                0,
                0,
                self._SIDE_W + len(view.features) * self._CELL_W + 10,
                self._HEAD_H + len(view.models) * self._CELL_H + 10,
            )
        )

    def _click(self, event: tk.Event) -> None:
        x, y = self.canvasx(event.x), self.canvasy(event.y)
        col = int((x - self._SIDE_W) // self._CELL_W)
        row = int((y - self._HEAD_H) // self._CELL_H)
        if 0 <= col < len(self._view.features) and 0 <= row < len(self._view.models):
            model, feature = self._view.models[row], self._view.features[col]
            cell = self._view.cells.get((model, feature))
            if cell is not None:
                self._on_select(cell, model, feature)


class TablePane(ttk.Frame):
    """A sortable, filterable table. Click a heading to sort; the box and the lists filter."""

    def __init__(
        self, parent: tk.Misc, *, filter_keys: tuple[str, ...] = (), height: int = 9
    ) -> None:
        super().__init__(parent)
        self._base = cv.TableView(())
        self._filter_keys = filter_keys
        self._sort = ""
        self._desc = False
        self._combos: dict[str, ttk.Combobox] = {}
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Label(bar, text="Find").pack(side="left")
        self._text = tk.StringVar()
        entry = ttk.Entry(bar, textvariable=self._text, width=24)
        entry.pack(side="left", padx=4)
        self._text.trace_add("write", lambda *_: self._refresh())
        self._bar = bar
        self._count = ttk.Label(bar, text="")
        self._count.pack(side="right")
        self.tree = ttk.Treeview(self, show="headings", height=height, selectmode="browse")
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self._shown: list[dict[str, Any]] = []
        self.detail_var = tk.StringVar()
        self.tree.bind("<<TreeviewSelect>>", self._select)
        self._on_detail: Callable[[str], None] | None = None

    def set_detail_callback(self, callback: Callable[[str], None]) -> None:
        self._on_detail = callback

    def set_table(self, view: cv.TableView) -> None:
        self._base = view
        self._sort = ""
        for combo in list(self._combos.values()):
            combo.destroy()
        self._combos.clear()
        for key in self._filter_keys:
            label = next((c.label for c in view.columns if c.key == key), key)
            combo = ttk.Combobox(
                self._bar,
                state="readonly",
                width=16,
                values=[f"All {label}"] + cv.column_values(view, key),
            )
            combo.current(0)
            combo.pack(side="left", padx=2)
            combo.bind("<<ComboboxSelected>>", lambda _e: self._refresh())
            self._combos[key] = combo
        self.tree.configure(columns=[c.key for c in view.columns])
        for column in view.columns:
            self.tree.heading(
                column.key, text=column.label, command=partial(self._sort_by, column.key)
            )
            self.tree.column(
                column.key, width=110 if column.numeric else 150, stretch=True, anchor="w"
            )
        self._refresh()

    def _sort_by(self, key: str) -> None:
        self._desc = (not self._desc) if key == self._sort else False
        self._sort = key
        self._refresh()

    def _filters(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for key, combo in self._combos.items():
            if combo.current() > 0:
                out[key] = combo.get()
        return out

    def _refresh(self) -> None:
        shown = cv.query_table(
            self._base,
            text=self._text.get(),
            filters=self._filters(),
            sort_key=self._sort,
            descending=self._desc,
        )
        self._shown = shown.rows
        self.tree.delete(*self.tree.get_children())
        for index, row in enumerate(shown.rows):
            self.tree.insert(
                "", "end", iid=str(index), values=[row.get(c.key, "") for c in shown.columns]
            )
        self._count.configure(text=f"{len(shown.rows)} of {len(self._base.rows)} rows")

    def _select(self, _event: object = None) -> None:
        selection = self.tree.selection()
        if not selection or self._on_detail is None:
            return
        row = self._shown[int(selection[0])]
        text = "\n".join(f"{c.label}: {row.get(c.key, '') or '-'}" for c in self._base.columns)
        self._on_detail(text)


class AnalyticsTabFrameV2(ttk.Frame):
    """Create > Learn > Analytics. ``catalogue_path`` defaults to the app's own state folder."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        app_controller: Any = None,
        app_state: Any = None,
        catalogue_path: Path | None = None,
        dispatch: Callable[[Callable[[], None]], None] | None = None,
        load: Callable[[Path], mc.LoadResult] | None = None,
        autoload: bool = True,
        refresh: Callable[[Path], str] | None = None,
    ) -> None:
        super().__init__(parent)
        del app_state  # read-only page
        # The one thing the page asks of the app: open Engine Settings when no catalogue is set up.
        # It is looked up when the button is pressed, so building the page touches no controller.
        self._app_controller = app_controller
        self.path = (
            Path(catalogue_path) if catalogue_path is not None else mc.default_catalogue_path()
        )
        self.doc: dict[str, Any] | None = None
        self.status_var = tk.StringVar(value="Loading the model catalogue ...")
        self._closed = False
        self._load = load or mc.load_catalogue
        # The app's own copy follows its source folder; a path given by the caller is only read.
        if refresh is None and catalogue_path is None:
            refresh = catalogue_refresh.refresh_if_stale
        self._refresh_copy = refresh
        self._refresh_note = ""
        self._dispatch_fn = dispatch
        self._runner = BackgroundWorkRunner(
            spawn=pooled_spawn("Read the model catalogue file without blocking Tk"),
            dispatch=lambda fn: self._dispatch(lambda: self._deliver(fn)),
        )
        self._build()
        if autoload:
            self.reload()

    # -- loading ------------------------------------------------------------------------------------------------

    def _dispatch(self, fn: Callable[[], None]) -> None:
        if self._dispatch_fn is not None:
            self._dispatch_fn(fn)
        else:
            tk_dispatcher_for(self).invoke(fn)

    def _deliver(self, fn: Callable[[], None]) -> None:
        if self._closed:
            return
        try:
            if self.winfo_exists():
                fn()
        except tk.TclError:
            pass

    def destroy(self) -> None:
        self._closed = True
        super().destroy()

    def _open_engine_settings(self) -> None:
        opener = getattr(self._app_controller, "on_open_settings", None)
        if callable(opener):
            opener()

    def reload(self) -> None:
        """Refresh and read the file on a worker; the page redraws when it is back."""

        self.status_var.set("Loading the model catalogue ...")
        self.reload_button.configure(state="disabled")
        path = self.path

        def work() -> WorkOutcome:
            self._refresh_note = self._refresh_copy(path) if self._refresh_copy else ""
            return WorkOutcome(value=self._load(path))

        self._runner.start("analytics-load", work, self._loaded)

    def _loaded(self, outcome: WorkOutcome) -> None:
        self.reload_button.configure(state="normal")
        result = outcome.value
        if not isinstance(result, mc.LoadResult):
            result = mc.LoadResult("broken", "The catalogue could not be read. Try Reload.")
        if not result.ok or result.doc is None:
            self.doc = None
            message = f"{result.message}\n{self._refresh_note}".strip()
            self.status_var.set(message)
            self._show_message(message)
            if result.status == "missing" and self.settings_button is not None:
                self.settings_button.pack(anchor="w", padx=12)
            return
        self.doc = result.doc
        self.status_var.set(f"{cv.status_text(result.doc)} {self._refresh_note}".strip())
        self._message_label.pack_forget()
        if self.settings_button is not None:
            self.settings_button.pack_forget()
        self.sections.pack(fill="both", expand=True)
        self._render()

    def _show_message(self, text: str) -> None:
        self.sections.pack_forget()
        if self.settings_button is not None:
            self.settings_button.pack_forget()
        self._message_label.configure(text=text)
        self._message_label.pack(fill="x", padx=12, pady=16)

    # -- building -----------------------------------------------------------------------------------------------

    def _build(self) -> None:
        head = ttk.Frame(self)
        head.pack(fill="x", padx=8, pady=(8, 2))
        ttk.Label(head, text=cv.TITLE, font=("TkDefaultFont", 12, "bold")).pack(side="left")
        self.reload_button = ttk.Button(head, text="Reload", command=self.reload)
        self.reload_button.pack(side="right")
        ttk.Label(self, textvariable=self.status_var, wraplength=900, justify="left").pack(
            fill="x", padx=8
        )
        self._message_label = ttk.Label(self, text="", wraplength=900, justify="left")
        self.settings_button = (
            ttk.Button(self, text="Open Engine Settings", command=self._open_engine_settings)
            if self._app_controller is not None
            else None
        )
        self.sections = ttk.Notebook(self)
        self._frames: dict[str, ttk.Frame] = {}
        for name in cv.SECTIONS:
            frame = ttk.Frame(self.sections)
            self.sections.add(frame, text=name)
            self._frames[name] = frame
        self.sections.pack(fill="both", expand=True)
        self._build_overview(self._frames["Overview"])
        self._area: dict[str, dict[str, Any]] = {}
        for name, area in cv.AREA_OF_SECTION.items():
            self._build_area(self._frames[name], area)
        self._build_matrix(self._frames["Feature matrix"])
        self._build_tests(self._frames["Things to test"])
        self._build_gaps(self._frames["Gaps"])
        self._build_next_tests()

    def _build_next_tests(self) -> None:
        """Every model's next test: the Model evidence list, not the catalogue's, read when first looked at."""

        frame = ttk.Frame(self.sections)
        self.sections.add(frame, text="Next tests")
        self.next_tests = NextTestsPane(frame, owner=self._learning_tab)
        self.next_tests.pack(fill="both", expand=True)

        def looked(_event: object = None) -> None:
            if self.sections.select() == str(frame):  # type: ignore[no-untyped-call]
                self.next_tests.shown()

        self.sections.bind("<<NotebookTabChanged>>", looked, add="+")

    def _learning_tab(self) -> Any:
        window = getattr(self._app_controller, "main_window", None)
        return getattr(window, "learning_tab", None)

    def _detail_label(self, parent: tk.Misc) -> tk.StringVar:
        var = tk.StringVar(value=cv.ROW_HINT)
        ttk.Label(
            parent, textvariable=var, wraplength=900, justify="left", relief="groove", padding=6
        ).pack(fill="x", pady=4)
        return var

    def _build_overview(self, frame: ttk.Frame) -> None:
        self.overview_text = tk.Text(frame, height=22, wrap="word", state="disabled", relief="flat")
        self.overview_text.pack(fill="both", expand=True, padx=8, pady=8)

    def _build_area(self, frame: ttk.Frame, area: str) -> None:
        state: dict[str, Any] = {}
        bar = ttk.Frame(frame)
        bar.pack(fill="x", padx=8, pady=(6, 0))
        ttk.Label(bar, text="Host RAM").pack(side="left")
        host = ttk.Combobox(bar, state="readonly", width=12, values=["All hosts"])
        host.current(0)
        host.pack(side="left", padx=4)
        ttk.Label(bar, text="Warm/cold").pack(side="left")
        wc = ttk.Combobox(bar, state="readonly", width=10, values=["all", *mc.WARM_COLD])
        wc.current(0)
        wc.pack(side="left", padx=4)
        ttk.Label(bar, text="Find").pack(side="left")
        text = tk.StringVar()
        ttk.Entry(bar, textvariable=text, width=20).pack(side="left", padx=4)
        ttk.Label(
            frame,
            text=cv.BARS_NOTE,
            wraplength=900,
        ).pack(fill="x", padx=8)
        holder = ttk.Frame(frame)
        holder.pack(fill="x", padx=8)
        detail_var = tk.StringVar(value=cv.BAR_HINT)
        chart = BarChartCanvas(holder, lambda row: detail_var.set("\n".join(row.details)))
        scroll = ttk.Scrollbar(holder, orient="vertical", command=chart.yview)
        chart.configure(yscrollcommand=scroll.set)
        chart.pack(side="left", fill="x", expand=True)
        scroll.pack(side="right", fill="y")
        ttk.Label(
            frame,
            textvariable=detail_var,
            wraplength=900,
            justify="left",
            relief="groove",
            padding=6,
        ).pack(fill="x", padx=8, pady=4)
        missing_var = tk.StringVar()
        ttk.Label(frame, textvariable=missing_var, wraplength=900, justify="left").pack(
            fill="x", padx=8
        )
        tables = ttk.Notebook(frame)
        tables.pack(fill="both", expand=True, padx=8, pady=4)
        models = TablePane(tables, height=5)
        ratings = TablePane(tables, filter_keys=("measure",), height=5)
        timings = TablePane(tables, filter_keys=("warm_cold", "host"), height=5)
        tables.add(models, text="Models")
        tables.add(ratings, text="Ratings")
        tables.add(timings, text="All timings")
        for pane in (models, ratings, timings):
            pane.set_detail_callback(detail_var.set)
        for widget in (host, wc):
            widget.bind("<<ComboboxSelected>>", partial(self._on_filter, area))
        text.trace_add("write", lambda *_: self._redraw_area(area))
        state.update(
            chart=chart,
            host=host,
            wc=wc,
            text=text,
            missing=missing_var,
            models=models,
            ratings=ratings,
            timings=timings,
            detail=detail_var,
        )
        self._area[area] = state

    def _on_filter(self, area: str, _event: object = None) -> None:
        self._redraw_area(area)

    def _build_matrix(self, frame: ttk.Frame) -> None:
        bar = ttk.Frame(frame)
        bar.pack(fill="x", padx=8, pady=(6, 0))
        self.matrix_area = ttk.Combobox(
            bar, state="readonly", width=12, values=["image", "video", "gateway"]
        )
        self.matrix_area.current(0)
        self.matrix_area.pack(side="left")
        self.matrix_area.bind("<<ComboboxSelected>>", lambda _e: self._redraw_matrix())
        ttk.Label(bar, text="Find").pack(side="left", padx=(8, 0))
        self.matrix_text = tk.StringVar()
        ttk.Entry(bar, textvariable=self.matrix_text, width=22).pack(side="left", padx=4)
        self.matrix_text.trace_add("write", lambda *_: self._redraw_matrix())
        ttk.Label(frame, text=cv.matrix_key(), wraplength=900).pack(fill="x", padx=8, pady=2)
        self.matrix_detail = tk.StringVar(value=cv.CELL_HINT)
        holder = ttk.Frame(frame)
        holder.pack(fill="both", expand=True, padx=8)
        self.matrix_canvas = MatrixCanvas(
            holder, lambda cell, m, f: self.matrix_detail.set(cell.detail), height=320, width=700
        )
        sx = ttk.Scrollbar(holder, orient="horizontal", command=self.matrix_canvas.xview)
        sy = ttk.Scrollbar(holder, orient="vertical", command=self.matrix_canvas.yview)
        self.matrix_canvas.configure(xscrollcommand=sx.set, yscrollcommand=sy.set)
        sx.pack(side="bottom", fill="x")
        sy.pack(side="right", fill="y")
        self.matrix_canvas.pack(side="left", fill="both", expand=True)
        ttk.Label(
            frame,
            textvariable=self.matrix_detail,
            wraplength=900,
            justify="left",
            relief="groove",
            padding=6,
        ).pack(fill="x", padx=8, pady=4)

    def _build_tests(self, frame: ttk.Frame) -> None:
        ttk.Label(
            frame,
            text=cv.TESTS_NOTE,
            wraplength=900,
        ).pack(fill="x", padx=8, pady=6)
        self.tests_pane = TablePane(frame, filter_keys=("outside", "test_cost"), height=14)
        self.tests_pane.pack(fill="both", expand=True, padx=8)
        self.tests_detail = self._detail_label(frame)
        self.tests_pane.set_detail_callback(self.tests_detail.set)

    def _build_gaps(self, frame: ttk.Frame) -> None:
        self.gaps_pane = TablePane(frame, filter_keys=("kind",), height=10)
        self.gaps_pane.pack(fill="both", expand=True, padx=8, pady=6)
        self.gaps_detail = self._detail_label(frame)
        self.gaps_pane.set_detail_callback(self.gaps_detail.set)
        ttk.Label(frame, text=cv.UNMATCHED_NOTE).pack(anchor="w", padx=8)
        self.unmatched_pane = TablePane(frame, filter_keys=("kind",), height=6)
        self.unmatched_pane.pack(fill="both", expand=True, padx=8, pady=6)

    # -- drawing ------------------------------------------------------------------------------------------------

    def _render(self) -> None:
        doc = self.doc
        if doc is None:
            return
        self.overview_text.configure(state="normal")
        self.overview_text.delete("1.0", "end")
        self.overview_text.insert("1.0", "\n".join(cv.overview_lines(doc)))
        self.overview_text.configure(state="disabled")
        for area, state in self._area.items():
            hosts = cv.host_options(doc, area)
            state["host"].configure(values=["All hosts", *hosts])
            state["host"].current(0)
            state["models"].set_table(cv.table_for(doc, "models", area=area))
            state["ratings"].set_table(cv.table_for(doc, "ratings", area=area))
            state["timings"].set_table(cv.table_for(doc, "timings", area=area))
            self._redraw_area(area)
        self._redraw_matrix()
        self.tests_pane.set_table(cv.tests_table(doc))
        self.gaps_pane.set_table(cv.table_for(doc, "gaps"))
        self.unmatched_pane.set_table(cv.table_for(doc, "unmatched"))

    def _redraw_area(self, area: str) -> None:
        if self.doc is None:
            return
        state = self._area[area]
        host = state["host"].get() if state["host"].current() > 0 else ""
        wc = state["wc"].get() if state["wc"].current() > 0 else ""
        chart = cv.bar_chart(self.doc, area, host=host, warm_cold=wc, text=state["text"].get())
        state["chart"].set_chart(chart)
        state["detail"].set(cv.BAR_HINT)
        state["missing"].set(
            "Not measured here: "
            + ", ".join(chart.not_measured[: cv.NOT_MEASURED_SHOWN])
            + (" ..." if len(chart.not_measured) > cv.NOT_MEASURED_SHOWN else "")
            if chart.not_measured
            else ""
        )

    def _redraw_matrix(self) -> None:
        if self.doc is None:
            return
        self.matrix_canvas.set_matrix(
            cv.matrix(self.doc, self.matrix_area.get(), text=self.matrix_text.get())
        )
        self.matrix_detail.set(cv.CELL_HINT)

    # -- the host window's hooks --------------------------------------------------------------------------------

    def on_content_visibility_mode_changed(self, mode: str) -> None:  # noqa: ARG002 - nothing here is a picture
        return None
