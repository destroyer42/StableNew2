"""LEARN-JOIN: the "What you keep" window - keep and favourite rates by recipe, and LEARN-LOOP's two panes.

The rates table reads on a worker and shows; it changes no setting, record or job and offers no action that would.
REVIEW-LANES (LANES-F) adds the delete and keep reason shares, the share of keeps that needed fixing (went to Rework),
and a Clips view counting clip decisions by engine and workflow. LEARN-LOOP LOOP-2 adds the Suggestions and What changed
panes (``learning_loop_panes``), which own the only actions in this window.
"""

from __future__ import annotations

import logging
import queue
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk
from typing import Any

from src.gui.controllers.learning_loop_loader import LearningLoop
from src.gui.theme_v2 import apply_toplevel_theme
from src.gui.views.clip_pairs_pane import ClipPairsPane
from src.gui.views.learning_loop_panes import Confirm, LoopPanes
from src.learning.clip_pair_tables import ClipPairReport
from src.learning.decision_rates import (
    FACTOR_BATCH,
    FACTOR_MODEL,
    MIN_IMAGES_PER_SIDE,
    ClipRow,
    Counts,
    OptionRow,
    Report,
    fixing_text,
    percent,
    reason_text,
    summary_lines,
)
from src.utils.thread_registry import get_thread_registry

log = logging.getLogger(__name__)

_COLUMNS = (
    ("decided", "Decided", 70),
    ("kept", "Kept", 60),
    ("favorites", "Favourite", 75),
    ("fixing", "Needed fixing", 90),
    ("delete_reasons", "Delete reasons", 190),
    ("keep_reasons", "Keep reasons", 160),
    ("difference", "Compared with the rest", 260),
    ("reasons", "Reasons compared with the rest", 260),
)
#: The clip count table (REVIEW-LANES 7): counts only, with no comparison.
FACTOR_CLIPS = "Clips"
CLIPS_NO_COMPARISON = "counts only (clips are few)"
#: CR-5: the limitation that goes with every clip rating shown.
CLIP_RATINGS_NOTE = "rated while seeing the model; not a controlled comparison"
_NOTE = (
    "Observed, not controlled: packs, models and days are mixed, so a difference shows what you kept, not why. "
    f"A difference appears only with at least {MIN_IMAGES_PER_SIDE} images on each side and a 95% interval "
    "(corrected for the number of options) that excludes zero; telling 85% from 80% takes about 900 each. "
    "A reason's share is of the decisions that named any reason. A keep into Rework counts as a keep; "
    "Needed fixing is the share of keeps that went there. "
    "This table changes no setting and no recommendation."
)


class KeepRatesWindow(tk.Toplevel):
    """``load`` is blocking and returns a :class:`Report`; it runs on a worker.

    With ``loop`` the window also has the Suggestions and What changed panes.
    """

    def __init__(
        self,
        master: tk.Misc,
        load: Callable[[], Report],
        *,
        loop: LearningLoop | None = None,
        confirm: Confirm | None = None,
        on_changed: Callable[[], None] | None = None,
        clip_pairs: Callable[[], ClipPairReport] | None = None,
        sfw: Callable[[], bool] | None = None,
        starts: Callable[[Any], Any] | None = None,
        tester: Any = None,
    ) -> None:
        super().__init__(master)
        self.title("What you keep")
        self.geometry(
            f"{min(1100, self.winfo_screenwidth() - 24)}x{min(620, self.winfo_screenheight() - 96)}"
        )
        apply_toplevel_theme(self)
        self._load = load
        self._report: Report | None = None
        self._results: queue.Queue[tuple[Report | None, str]] = queue.Queue()
        self._poll_id: str | None = None
        self._loading = False
        self.loop_panes: LoopPanes | None = None
        self.clip_pairs_pane: ClipPairsPane | None = None

        body: tk.Misc = self
        if loop is not None or clip_pairs is not None:
            self.notebook = ttk.Notebook(self)
            self.notebook.pack(fill="both", expand=True)
            body = ttk.Frame(self.notebook)
            self.notebook.add(body, text="What you keep")

        top = ttk.Frame(body, padding=8)
        top.pack(fill="x")
        self.summary_var = tk.StringVar(value="Reading your decisions...")
        ttk.Label(top, textvariable=self.summary_var, wraplength=1060, justify="left").pack(
            anchor="w"
        )

        picker = ttk.Frame(body, padding=(8, 0))
        picker.pack(fill="x")
        ttk.Label(picker, text="Show").pack(side="left")
        self.factor_var = tk.StringVar(value=FACTOR_MODEL)
        self.factor_box = ttk.Combobox(
            picker, textvariable=self.factor_var, state="readonly", width=28
        )
        self.factor_box.pack(side="left", padx=(6, 12))
        ttk.Label(picker, text="Model").pack(side="left")
        self.model_var = tk.StringVar(value="")
        self.model_box = ttk.Combobox(
            picker, textvariable=self.model_var, state="disabled", width=52
        )
        self.model_box.pack(side="left", padx=(6, 12))
        self.refresh_button = ttk.Button(picker, text="Refresh", command=self.reload)
        self.refresh_button.pack(side="right")
        self.factor_box.bind("<<ComboboxSelected>>", lambda _event: self._factor_chosen())
        self.model_box.bind("<<ComboboxSelected>>", lambda _event: self._model_chosen())

        table = ttk.Frame(body, padding=8)
        table.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(table, columns=[key for key, _title, _width in _COLUMNS])
        self.tree.heading("#0", text="Option")
        self.tree.column("#0", width=260, stretch=True)
        for key, title, width in _COLUMNS:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, stretch=key == "difference")
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        ttk.Label(body, text=_NOTE, wraplength=1060, justify="left", padding=(8, 0, 8, 8)).pack(
            anchor="w", fill="x"
        )
        self.bind("<Destroy>", self._on_destroy, add="+")
        if clip_pairs is not None:
            # LEARN-PAIR P1c: read on first showing (it opens files), then on Refresh while it is the open tab.
            self.clip_pairs_pane = ClipPairsPane(self.notebook, clip_pairs, sfw=sfw)
            self.notebook.add(self.clip_pairs_pane, text="Clip pairs")
            self.clip_pairs_pane.bind("<Map>", self._pane_shown, add="+")
        if loop is not None:
            self.loop_panes = LoopPanes(
                self.notebook,
                loop,
                confirm=confirm,
                on_changed=on_changed,
                starts=starts,
                tester=tester,
            )
        self.reload()

    # -- loading ------------------------------------------------------------------------------------------------

    def _pane_shown(self, _event: Any = None) -> None:
        pane = self.clip_pairs_pane
        if pane is not None and not pane.loaded and not pane.loading:
            pane.reload()

    def reload(self) -> None:
        if self.loop_panes is not None:
            self.loop_panes.reload()
        if self.clip_pairs_pane is not None and self.clip_pairs_pane.loaded:
            self.clip_pairs_pane.reload()
        if self._loading:
            return
        self._loading = True
        self.refresh_button.configure(state="disabled")
        self.summary_var.set("Reading your decisions...")
        load, results = self._load, self._results

        def work() -> None:
            try:
                results.put((load(), ""))
            except Exception as exc:  # noqa: BLE001 - shown in the window
                log.warning("The keep-rates report could not be read", exc_info=True)
                results.put((None, type(exc).__name__))

        get_thread_registry().spawn(
            target=work, name="learning-keep-rates", purpose="read keep rates"
        )
        self._poll_id = self.after(75, self._poll)

    def _poll(self) -> None:
        self._poll_id = None
        try:
            report, error = self._results.get_nowait()
        except queue.Empty:
            self._poll_id = self.after(75, self._poll)
            return
        self._loading = False
        self.refresh_button.configure(state="normal")
        if report is None:
            self.summary_var.set(f"The report could not be read ({error}). See the log.")
            return
        self.show(report)

    def _on_destroy(self, event: Any) -> None:
        if event.widget is self and self._poll_id is not None:
            self.after_cancel(self._poll_id)
            self._poll_id = None

    # -- showing ------------------------------------------------------------------------------------------------

    def show(self, report: Report) -> None:
        self._report = report
        self.summary_var.set("\n".join(summary_lines(report)))
        factors = sorted({factor for groups in report.by_model.values() for factor in groups})
        self.factor_box.configure(values=[FACTOR_MODEL, *factors, FACTOR_BATCH, FACTOR_CLIPS])
        if self.factor_var.get() not in (FACTOR_MODEL, FACTOR_BATCH, FACTOR_CLIPS, *factors):
            self.factor_var.set(FACTOR_MODEL)
        self._factor_chosen()

    def _factor_chosen(self) -> None:
        report = self._report
        if report is None:
            return
        factor = self.factor_var.get()
        if factor in (FACTOR_MODEL, FACTOR_BATCH, FACTOR_CLIPS):
            self.model_box.configure(state="disabled", values=[])
            self.model_var.set("")
        else:
            # Most-decided model first; only models that have this factor.
            models = [
                row.option for row in report.models if factor in report.by_model.get(row.option, {})
            ]
            self.model_box.configure(state="readonly", values=models)
            if self.model_var.get() not in models:
                self.model_var.set(models[0] if models else "")
        self._model_chosen()

    def _rows(self) -> tuple[OptionRow, ...]:
        report = self._report
        if report is None:
            return ()
        factor = self.factor_var.get()
        if factor == FACTOR_MODEL:
            return report.models
        if factor == FACTOR_BATCH:
            return report.batches
        return report.by_model.get(self.model_var.get(), {}).get(factor, ())

    def _values(self, counts: Counts, difference: str, reasons: str) -> tuple[Any, ...]:
        labels = self._report.labels if self._report is not None else {}
        return (
            counts.decided,
            percent(counts.kept, counts.decided),
            percent(counts.favorites, counts.decided),
            fixing_text(counts),
            reason_text(counts.delete_reasons, counts.reasoned_deletes, labels),
            reason_text(counts.keep_reasons, counts.reasoned_keeps, labels),
            difference,
            reasons,
        )

    def _clip_rows(self) -> tuple[ClipRow, ...]:
        return self._report.clips if self._report is not None else ()

    def _show_clips(self) -> None:
        """Clip decisions by engine and workflow, with the clip ratings beside them (CR-5)."""

        reviews = self._report.clip_reviews if self._report is not None else None
        shown = set()
        for clip in self._clip_rows():
            shown.add((clip.engine, clip.workflow))
            rated = reviews.row(clip.engine, clip.workflow) if reviews is not None else None
            self.tree.insert(
                "",
                "end",
                text=f"{clip.engine} · {clip.workflow}",
                values=self._values(
                    clip.counts,
                    rated.text if rated is not None else CLIPS_NO_COMPARISON,
                    CLIP_RATINGS_NOTE if rated is not None else CLIPS_NO_COMPARISON,
                ),
            )
        if reviews is not None:
            for rated in reviews.rows:
                if (rated.engine, rated.workflow) not in shown:
                    self.tree.insert(
                        "",
                        "end",
                        text=f"{rated.engine} · {rated.workflow}",
                        values=self._values(Counts(), rated.text, CLIP_RATINGS_NOTE),
                    )
            for pair in reviews.pairs:
                self.tree.insert(
                    "",
                    "end",
                    text="Best of group",
                    values=self._values(Counts(), pair.text, CLIP_RATINGS_NOTE),
                )
        if not self.tree.get_children() and self._report is not None:
            self.tree.insert("", "end", text="No decided clips yet.")

    def _model_chosen(self) -> None:
        self.tree.delete(*self.tree.get_children())
        if self.factor_var.get() == FACTOR_CLIPS:
            self._show_clips()
            return
        rows = self._rows()
        for row in rows:
            self.tree.insert(
                "",
                "end",
                text=row.option,
                values=self._values(row.counts, row.difference, row.reasons),
            )
        if not rows and self._report is not None:
            empty = (
                "No decided images from a named batch yet."
                if self.factor_var.get() == FACTOR_BATCH
                else "Nothing to show yet."
            )
            self.tree.insert("", "end", text=empty)


def open_keep_rates(owner: Any) -> KeepRatesWindow:
    """Open (or raise) the window for the Learning tab ``owner``."""

    from src.gui.controllers.clip_pairs_loader import load_clip_pair_report
    from src.gui.controllers.keep_rates_loader import load_keep_rates
    from src.learning.learning_paths import (
        get_learning_experiments_root,
        get_learning_records_path,
    )
    from src.review.review_lineage import repository_of
    from src.state.workspace_paths import workspace_paths

    existing: KeepRatesWindow | None = getattr(owner, "_keep_rates_window", None)
    if existing is not None and existing.winfo_exists():
        existing.lift()
        existing.reload()
        return existing
    writer = getattr(owner, "learning_record_writer", None)
    records = getattr(writer, "records_path", None) or get_learning_records_path(
        create_parent=False
    )
    repository = repository_of(getattr(owner, "app_controller", None))
    database = getattr(repository, "path", None) or workspace_paths.job_repository()
    # The Pipeline tab's profile service is the default authority; without it the window stays a report.
    profiles = getattr(getattr(owner, "app_controller", None), "generation_profiles", None)
    loop = None
    if profiles is not None:
        learning = getattr(owner, "learning_controller", None)
        loop = LearningLoop(
            records,
            database,
            profiles=profiles.service,
            experiments_root=get_learning_experiments_root(create=False),
            snapshot_lookup=getattr(learning, "lookup_experiment_snapshot", None),
            catalogs=profiles.catalogs,
            learning=learning,
            app_root=workspace_paths.root,
        )
        # LEARNED-3: a model-level test card is not offered while the PC has no proven start picture for it.
        finder = getattr(getattr(owner, "app_controller", None), "learned_starts", None)
        if finder is not None:
            loop.start_check = finder.starts_of
    window = KeepRatesWindow(
        owner,
        lambda: load_keep_rates(records, database),
        loop=loop,
        on_changed=getattr(profiles, "notify_changed", None),
        clip_pairs=lambda: load_clip_pair_report(
            Path(records), Path(database), workspace_paths.root
        ),
        sfw=lambda: str(getattr(owner, "_content_visibility_mode", "nsfw")).lower() == "sfw",
        # LEARNED-2: the app offers its proven start pictures when it can look (the phone-control context)
        starts=getattr(getattr(owner, "app_controller", None), "learned_start_lines", None),
        tester=getattr(getattr(owner, "app_controller", None), "learned_tester", None),
    )
    owner._keep_rates_window = window
    return window
