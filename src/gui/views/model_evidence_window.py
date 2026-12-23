"""Explicit operator catalog journey. Workers return data; only Tk callbacks touch widgets.

The window lists every cached checkpoint with what StableNew already knows about it (byte identity, registry
family, past queue runs, catalog-derived experiments) and the one next step for it. Opening it reads only the
persisted registry cache; the library-wide assessment and run-history summary run on a background worker and are
read-only. Hashing happens only through Scan & Verify Library or Verify Selected, and each finished hash is persisted
by the AssetRegistry, so a later session reuses it. Nothing here generates, applies or publishes.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import queue
import threading
import tkinter as tk
from collections.abc import Callable, Mapping
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText
from typing import Any

from src.assets.checkpoint_structure import checkpoint_variant_from_metadata
from src.assets.evidence_census import CensusBudget, refresh_census
from src.assets.registry import AssetKind, AssetRegistry
from src.generation_profiles.civitai_lookups import (
    LookupStore,
    LookupSummary,
    base_model_hint,
    batch_lookup,
    describe_result,
    disclosure,
)
from src.generation_profiles.evidence_catalog import (
    EvidenceCatalog,
    load_operator_catalog,
    operator_catalog_root,
    select_operator_catalog,
)
from src.generation_profiles.evidence_refresh import EvidenceRefresh, Lookup
from src.generation_profiles.evidence_report import build_report, export_report
from src.generation_profiles.identity import ModelIdentityResolver, RegistryShaLookup
from src.gui.controllers.model_evidence_next_test import (
    assess_model,
    capture_services,
    revalidate,
)
from src.gui.controllers.model_evidence_proposals import (
    capture_resources,
    preview_selected,
    save_drafts,
)
from src.gui.views.compatibility_probe_dialog import CompatibilityProbeDialog
from src.gui.views.model_evidence_proposals_dialog import (
    ModelEvidenceProposalsDialog,
    choose_prompt_context,
)
from src.gui.views.model_evidence_rows import (
    CHECKPOINT_ROOT_LABEL,
    RowAssessment,
    assess_row,
    compare_with_history,
    disagreeing_families,
    display_name,
)
from src.gui.views.model_page_panel import ModelPagePanel
from src.gui.views.next_test_ai_host import wire_ai_pick
from src.gui.views.next_test_dialog import NextTestDialog
from src.gui.views.probe_verdict_dialog import ProbeVerdictDialog
from src.gui_v2.model_page_view import (
    NEXT_PENDING,
    NEXT_UNKNOWN,
    NextTest,
    build_page,
    message_page,
    next_test_of,
    select_record,
)
from src.gui_v2.next_test_view import build_view, route_for
from src.image_backends.model_policy import RegistryFamilyLookup
from src.learning.evidence_autopilot import (
    EvidenceProposalPlanner,
    ProposalPlan,
    ProposalPlanningContext,
)
from src.learning.evidence_proposals import (
    ExperimentProposal,
    evidence_gaps,
)
from src.learning.intelligence_contracts import (
    WORKFLOW_CATALOG_RESEARCH,
    WORKFLOW_DRAFT_PREPARATION,
    WORKFLOW_IDENTITY_VERIFICATION,
    WORKFLOW_LEARNING_REVIEW,
    WORKFLOW_PROPOSED_EXPERIMENTS,
    WORKFLOW_RECOMMENDATION_APPLY,
    IntelligenceReport,
)
from src.learning.model_facts import ModelFactsReport
from src.learning.model_facts_reader import ModelFactsReader
from src.learning.model_run_history import ModelRunSummary, read_run_history
from src.learning.next_test_pick import planning_context_for
from src.learning.probe_verdict import (
    ProbeVerdict,
    VerdictStore,
    classification_sidecar,
    write_classification,
)
from src.learning.qualification_batch import BatchOutcome
from src.learning.setting_evidence import inspect_experiment
from src.utils.atomic_io import atomic_write_text
from src.utils.checkpoint_identity import checkpoint_key
from src.utils.thread_registry import get_thread_registry

logger = logging.getLogger(__name__)

#: Scan & Verify Library hashes the whole library in one explicit, cancellable pass. Every finished file is
#: persisted as it completes, so cancelling keeps the work done; these limits only stop a runaway pass.
VERIFY_BUDGET = CensusBudget(max_assets=4096, max_hash_bytes=16 * 1024**4, max_seconds=24 * 3600.0)
SCOPE_SELECTION, SCOPE_LIBRARY = "selection", "library"
HOW_TO = (
    "Select a model to see what StableNew knows about it. Advanced holds the technical details, Proposed "
    "Experiments and Compatibility Probe. Nothing generates without your confirmation."
)
FACTS_LOADING = "Reading what StableNew knows about your models. The first time can take a while."
NO_HISTORY_NOTE = "The job history is not available in this window, so past runs are missing here."
#: Every column but Identity, which says whether the file's hash is known; Advanced shows that one too.
PLAIN_COLUMNS = ("family", "runs", "last_run", "ready", "next")
SHARED_BLOCK_TEXT = (
    "Every experiment is blocked by one Learning setting: the variation seed strength is not 0, so the seed "
    "cohort is not fixed. The rows below show only their own reasons."
)


class ModelEvidenceWindow(tk.Toplevel):
    def __init__(self, owner: Any) -> None:
        super().__init__(owner)
        self.owner = owner
        self.title("Model Evidence Catalog")
        self.geometry(
            f"{min(1240, self.winfo_screenwidth() - 24)}x{min(760, self.winfo_screenheight() - 96)}"
        )
        self.registry = AssetRegistry()
        catalog_error = ""
        try:
            self.catalog = load_operator_catalog()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            from src.generation_profiles.evidence_baseline import baseline_catalog

            self.catalog = baseline_catalog()
            catalog_error = (
                f"Saved evidence unavailable ({type(exc).__name__}); displaying curated baseline. "
            )
        self.census: dict[str, Any] = {}
        self.targets: list[Any] = []
        self.proposals: list[ExperimentProposal] = []
        self.proposal_plan: ProposalPlan | None = None
        self.planning_context: ProposalPlanningContext | None = None
        self._qualification_prompt: tuple[str, str, dict[str, Any]] | None = None
        self._proposal_dialog: ModelEvidenceProposalsDialog | None = None
        self._next_dialog: NextTestDialog | None = None
        self._probe_dialog: CompatibilityProbeDialog | None = None
        self._verdict_dialog: ProbeVerdictDialog | None = None
        self.verdicts = VerdictStore()
        self._verdicts: dict[str, ProbeVerdict] = self.verdicts.load_all()
        self.lookups = LookupStore()
        self._lookups: dict[str, dict[str, Any]] = self.lookups.load_all()
        self._next_report: IntelligenceReport | None = None
        self._next_when_ready = False
        self._rows: dict[str, dict[str, Any]] = {}
        #: Absolute file per row ``relative``; kept out of rows so exports stay path-free.
        self._paths: dict[str, Path] = {}
        self._assessments: dict[str, RowAssessment] = {}
        self._history: dict[str, ModelRunSummary] | None = None
        self._history_note = "Past runs: reading job history…"
        self._history_state = "loading"  # loading | ready | unavailable
        self._details_mode = "summary"
        self._sort: tuple[str, bool] = ("#0", False)
        self._events: queue.Queue[tuple[int, str, Any, Any]] = queue.Queue(maxsize=64)
        self._cancel = threading.Event()
        self._bg_cancel = threading.Event()
        self._busy, self._closed, self._generation, self._bg_generation = False, False, 0, 0
        self._work_scope = SCOPE_SELECTION
        self._replan_after_work = False
        self._lookup = EvidenceRefresh()
        self._facts: ModelFactsReport | None = None
        self._facts_note = FACTS_LOADING
        self._facts_cancel = threading.Event()
        self._next_answer = NEXT_UNKNOWN
        self._next_token = 0

        bar = ttk.Frame(self, padding=6)
        bar.pack(fill="x")
        ttk.Button(bar, text="Refresh", command=self._reload).pack(side="left")
        ttk.Button(bar, text="Cancel", command=self._cancel_work).pack(side="left", padx=4)
        self.evidence_menu = tk.Menu(bar, tearoff=False)
        evidence = ttk.Menubutton(bar, text="More…", menu=self.evidence_menu)
        evidence.pack(side="right")
        menu_items: tuple[tuple[str, Callable[[], object]] | None, ...] = (
            ("Quick scan (no hashing; header-only)", lambda: self._refresh(False)),
            None,
            ("Look up selected model on Civitai (sends its SHA-256)…", self._research),
            ("Look up exact Hugging Face revision…", self._hf_dialog),
            ("Import reviewed evidence catalog…", self._import),
            ("Export evidence report…", self._export),
            None,
            ("Inspect active Learning experiment", self._inspect_active),
            ("Raw scan data (JSON)", lambda: self._show(self.census)),
        )
        for item in menu_items:
            if item is None:
                self.evidence_menu.add_separator()
            else:
                self.evidence_menu.add_command(label=item[0], command=item[1])
        ttk.Button(bar, text="Experiment Library", command=owner._on_open_experiment_library).pack(
            side="right", padx=4
        )
        self.scan_button = ttk.Button(
            bar, text="Scan & Verify Library", command=lambda: self._refresh(True)
        )
        self.scan_button.pack(side="right")
        self.verify_button = ttk.Button(
            bar, text="Verify Selected", command=self._verify_selected, state="disabled"
        )
        self.verify_button.pack(side="right", padx=4)
        ttk.Label(self, text=HOW_TO, wraplength=1180, padding=(6, 0)).pack(anchor="w")
        self.status = tk.StringVar(
            value=catalog_error
            + "Showing saved identities from earlier scans. Nothing is hashed or generated until you ask."
        )
        self.summary = tk.StringVar(value="Assessing checkpoints…")
        ttk.Label(self, textvariable=self.summary, wraplength=1180, padding=(6, 2)).pack(fill="x")
        ttk.Label(self, textvariable=self.status, wraplength=1180, padding=(6, 2)).pack(fill="x")
        self.shared_block = ttk.Frame(self, padding=(6, 2))
        self.clear_block_button = ttk.Button(
            self.shared_block,
            text="Set it to 0 in the Learning baseline",
            command=self._clear_shared_block,
        )
        self.clear_block_button.pack(side="right")
        ttk.Label(self.shared_block, text=SHARED_BLOCK_TEXT, wraplength=900).pack(
            side="left", fill="x"
        )
        self._search = search = ttk.Frame(self, padding=(6, 0))
        search.pack(fill="x")
        ttk.Label(search, text="Search").pack(side="left")
        self.filter = tk.StringVar()
        ttk.Entry(search, textvariable=self.filter).pack(side="left", fill="x", expand=True, padx=4)
        self.filter.trace_add("write", lambda *_: self._render_assets())
        self._panes = panes = ttk.Panedwindow(self, orient="vertical")
        panes.pack(fill="both", expand=True, padx=6, pady=4)
        table = ttk.Frame(panes)
        self.tree = ttk.Treeview(
            table,
            columns=("identity", "family", "runs", "last_run", "ready", "next"),
            displaycolumns=PLAIN_COLUMNS,
            height=8,
        )
        for key, title, width in (
            ("#0", "Checkpoint", 330),
            ("identity", "Identity", 100),
            ("family", "Family", 120),
            ("runs", "Past runs", 120),
            ("last_run", "Last run", 85),
            ("ready", "Ready", 55),
            ("next", "Next step", 400),
        ):
            self.tree.heading(key, text=title, command=self._sorter(key))
            self.tree.column(key, width=width, stretch=key in ("#0", "next"))
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._selected_model_changed())
        panes.add(table, weight=2)
        self.page = ModelPagePanel(panes, on_next=self._test_next)
        self.next_button = self.page.next_button
        panes.add(self.page, weight=3)
        self._advanced = advanced = ttk.Frame(panes)
        self.advanced_open = False
        actions = ttk.Frame(advanced, padding=(0, 4))
        actions.pack(fill="x")
        self.details = ScrolledText(advanced, height=10, wrap="word", state="disabled")
        self.details.pack(fill="both", expand=True)
        bottom = ttk.Frame(self, padding=6)
        bottom.pack(fill="x")
        self.proposed_button = ttk.Button(
            actions,
            text="Proposed Experiments (select a model)",
            command=self._plan,
            state="disabled",
        )
        self.proposed_button.pack(side="left")
        self.probe_button = ttk.Button(
            actions,
            text="Compatibility Probe…",
            command=self._probe,
            state="disabled",
        )
        self.probe_button.pack(side="left", padx=4)
        ttk.Button(actions, text="Civitai Lookup…", command=self._batch_lookup).pack(
            side="left", padx=4
        )
        self.review_button = ttk.Button(
            bottom,
            text="Review Probe Result…",
            command=self._review_probe,
            state="disabled",
        )
        self.review_button.pack(side="left")
        self.advanced_button = ttk.Button(
            bottom, command=lambda: self._show_advanced(not self.advanced_open)
        )
        self.advanced_button.pack(side="right")
        self._show_advanced(False)
        ttk.Button(actions, text="Raw Evidence (JSON)", command=self._inspect_asset).pack(
            side="left", padx=4
        )
        self.repo, self.revision = tk.StringVar(), tk.StringVar()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._poll_id = self.after(75, self._poll)
        self._load_cached_assets()
        self._show(
            mode="summary",
            data="Select a checkpoint to see what is known about it.\n\n"
            "Identity — Verified means the file's SHA-256 is known (saved from an earlier scan and still matching "
            "its size and date).\nPast runs — jobs that already ran through the queue with this checkpoint "
            "(observational; never used as a recommendation).\nReady — experiments the evidence catalog can "
            "propose right now with your current Learning baseline.\nNext step — the one thing to do for this "
            "checkpoint.",
        )
        self._start_assessment(read_history=True)
        self._render_page()

    # ----------------------------------------------------------------- lifecycle and workers

    def _close(self) -> None:
        self._closed = True
        self._next_when_ready = False
        self._cancel.set()
        self._bg_cancel.set()
        self._facts_cancel.set()
        self.after_cancel(self._poll_id)
        self.destroy()

    def _on_destroy(self, event: Any) -> None:
        if event.widget is self:
            self._closed = True
            self._cancel.set()
            self._bg_cancel.set()
            self._facts_cancel.set()

    def bring_to_front(self) -> None:
        try:
            self.deiconify()
            self.lift()
            self.focus_force()
        except tk.TclError:
            pass

    def _show_advanced(self, opened: bool) -> None:
        """The strict tools, the technical text and the hash column: one control shows or hides them all."""
        if opened != self.advanced_open:
            if opened:
                self._panes.add(self._advanced, weight=3)
            else:
                self._panes.forget(self._advanced)
        self.advanced_open = opened
        self.advanced_button.configure(text="Hide Advanced" if opened else "Advanced…")
        self.tree.configure(displaycolumns="#all" if opened else PLAIN_COLUMNS)

    def _show(self, data: Any, *, mode: str = "raw") -> None:
        self._details_mode = mode
        if mode == "raw":
            self._show_advanced(True)  # asked for by name: never written where it cannot be seen
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.details.insert(
            "1.0", data if isinstance(data, str) else json.dumps(data, indent=2, ensure_ascii=False)
        )
        self.details.configure(state="disabled")

    def _cancel_work(self) -> None:
        self._cancel.set()
        if self._busy:
            self.status.set("Cancelling… files already verified stay saved.")

    def _work(
        self,
        action: Callable[[Callable[[], bool], Callable[[str], None]], Any],
        success: Callable[[Any], None],
        *,
        scope: str = SCOPE_SELECTION,
    ) -> None:
        if self._busy:
            self.status.set(
                "Another operation is running (see progress above). Wait for it, or press Cancel."
            )
            return
        self._busy = True
        self._work_scope = scope
        if self._proposal_dialog is not None and self._proposal_dialog.winfo_exists():
            self._proposal_dialog.set_busy(True)
        self._cancel = threading.Event()
        self._generation += 1
        generation, cancel = self._generation, self._cancel

        def progress(message: str) -> None:
            try:
                self._events.put_nowait((generation, "progress", message, None))
            except queue.Full:
                pass

        def run() -> None:
            event: tuple[int, str, Any, Any]
            try:
                result = action(cancel.is_set, progress)
                event = (
                    generation,
                    "cancelled"
                    if cancel.is_set() and not isinstance(result, (BatchOutcome, LookupSummary))
                    else "done",
                    result,
                    success,
                )
            except Exception as exc:
                logger.exception("Model evidence operation failed")
                event = (generation, "error", f"{type(exc).__name__}: {exc}", None)
            self._deliver(event)

        get_thread_registry().spawn(
            target=run, name="model-evidence", purpose="bounded operator evidence lookup"
        )

    def _deliver(self, event: tuple[int, str, Any, Any]) -> None:
        # A closing view must not strand a worker on a full result queue.
        while not self._closed:
            try:
                self._events.put(event, timeout=0.1)
                break
            except queue.Full:
                continue

    def _poll(self) -> None:
        for _ in range(64):
            try:
                generation, kind, value, callback = self._events.get_nowait()
            except queue.Empty:
                break
            if self._closed:
                continue
            if kind == "page":
                callback(value)  # checks for itself whether it is still wanted
                continue
            if kind.startswith("bg-"):
                if generation == self._bg_generation:
                    callback(value)
                continue
            if generation != self._generation:
                continue
            if kind == "progress":
                self.status.set(value)
            else:
                self._busy = False
                if self._proposal_dialog is not None and self._proposal_dialog.winfo_exists():
                    self._proposal_dialog.set_busy(False)
                if kind == "error":
                    self.status.set(value)
                    if self._proposal_dialog is not None and self._proposal_dialog.winfo_exists():
                        self._proposal_dialog.status.set(value)
                    if self._probe_dialog is not None and self._probe_dialog.winfo_exists():
                        self._probe_dialog.status.set(value)
                    if (
                        "stale" in str(value).casefold()
                        and self._proposal_dialog is not None
                        and self._proposal_dialog.winfo_exists()
                    ):
                        self._proposal_dialog.refuse_stale()
                elif kind == "cancelled":
                    self.status.set(
                        "Operation cancelled. Verified files, saved drafts and any confirmed admissions remain; inspect exact jobs before retrying."
                    )
                else:
                    callback(value)
                if kind != "done" and self._next_answer is NEXT_PENDING and self._selected():
                    self._set_next_answer(NextTest("not known: the saved evidence was not read."))
                if self._replan_after_work and not self._busy:
                    self._replan_after_work = False
                    self._selected_model_changed()
        self._poll_id = self.after(75, self._poll)

    # ----------------------------------------------------------------- library assessment (background, read-only)

    def _planning_inputs_for_library(self) -> tuple[Mapping[str, Any], Mapping[str, Any]] | None:
        controller = getattr(self.owner, "learning_controller", None)
        if controller is None:
            return None
        try:
            baseline = copy.deepcopy(
                controller.authoring_baseline() or controller._get_baseline_config()
            )
            getter = getattr(controller.app_controller, "get_current_global_prompt_policy", None)
            policy = getter() if callable(getter) else None
            if isinstance(policy, dict):
                from src.pipeline.global_prompt_policy import apply_global_prompt_policy

                baseline = apply_global_prompt_policy(baseline, **policy)
            return baseline, capture_resources(controller)
        except Exception:  # noqa: BLE001 - a missing baseline only hides the Ready column
            logger.debug("Library assessment has no Learning baseline", exc_info=True)
            return None

    def _show_shared_block(
        self, planning: tuple[Mapping[str, Any], Mapping[str, Any]] | None
    ) -> None:
        txt2img = (planning[0].get("txt2img") or {}) if planning else {}
        if txt2img.get("subseed_strength", 0):
            self.shared_block.pack(fill="x", before=self._search)
        else:
            self.shared_block.pack_forget()

    def _clear_shared_block(self) -> None:
        """The click: turn the variation seed off in the Learning baseline; the Pipeline is never touched."""
        controller = getattr(self.owner, "learning_controller", None)
        if controller is None:
            return
        try:
            if not controller.authoring_baseline():
                # Nothing authored yet: copy the Pipeline's settings first, so only this one value differs.
                controller.ensure_baseline()
            if not controller.authoring_baseline():
                self.status.set(
                    "The Learning baseline could not be prepared. Open Learning and copy the Pipeline settings."
                )
                return
            controller.update_baseline_field("txt2img", "subseed_strength", 0)
        except (AttributeError, KeyError, TypeError, ValueError, RuntimeError) as exc:
            self.status.set(f"The setting could not be changed: {exc}")
            return
        notify = getattr(controller, "_notify_resume_state_changed", None)
        if callable(notify):
            notify()
        self.status.set("Variation seed strength is 0 in the Learning baseline. Reassessing…")
        self._start_assessment()
        self._selected_model_changed()

    def _history_repository(self) -> Any | None:
        controller = getattr(self.owner, "learning_controller", None)
        service = getattr(getattr(controller, "app_controller", None), "job_service", None)
        repository = getattr(service, "history_store", None)
        return repository if callable(getattr(repository, "read_run_evidence_page", None)) else None

    def _start_assessment(self, *, read_history: bool = False, refresh: bool = False) -> None:
        """Assess every listed checkpoint (and optionally summarize job history) without blocking actions."""
        rows = [copy.deepcopy(row) for row in self._checkpoint_rows()]
        planning = self._planning_inputs_for_library()
        self._show_shared_block(planning)
        repository = self._history_repository() if read_history else None
        if read_history and repository is None:
            self._history_note = "Past runs: job history is not available in this window."
            self._history_state = "unavailable"
        elif read_history:
            self._history_state, self._history = "loading", None
        catalog = self.catalog
        self._bg_cancel.set()
        self._bg_cancel = threading.Event()
        self._bg_generation += 1
        generation, cancel = self._bg_generation, self._bg_cancel

        def run() -> None:
            try:
                resolver = self._library_resolver()
                assessed: dict[str, RowAssessment] = {}
                for row in rows:
                    if cancel.is_set():
                        return
                    try:
                        assessed[row["relative"]] = assess_row(
                            row, resolver=resolver, catalog=catalog, planning=planning
                        )
                    except Exception as exc:  # noqa: BLE001 - one bad row must not hide the others
                        logger.debug("Assessment failed for a checkpoint", exc_info=True)
                        assessed[row["relative"]] = RowAssessment(
                            "?",
                            str(row.get("family", "unknown")),
                            None,
                            f"Could not assess: {type(exc).__name__}",
                        )
                self._deliver((generation, "bg-assessed", assessed, self._assessed))
                if repository is not None and not cancel.is_set():
                    try:
                        history: Any = read_run_history(repository, cancelled=cancel.is_set)
                    except InterruptedError:
                        return
                    except Exception as exc:  # noqa: BLE001 - history is optional context
                        logger.warning("Run history summary failed: %s", exc)
                        history = exc
                    self._deliver((generation, "bg-history", history, self._history_ready))
            except Exception:  # noqa: BLE001 - never let a background summary crash the app
                logger.exception("Model evidence library assessment failed")

        get_thread_registry().spawn(
            target=run, name="model-evidence-library", purpose="read-only checkpoint assessment"
        )
        self._read_facts(refresh=refresh)

    def _library_resolver(self) -> ModelIdentityResolver:
        # Its own registry instance: never shares in-memory cache state with a running scan or selection worker.
        registry = AssetRegistry()
        return ModelIdentityResolver(
            family_lookup=RegistryFamilyLookup(registry),
            sha_lookup=RegistryShaLookup(registry),
        )

    def _assessed(self, assessed: dict[str, RowAssessment]) -> None:
        self._assessments = assessed
        self._render_assets()
        self._update_summary_status()
        if self._details_mode == "summary":
            self._render_details()

    def _history_ready(self, history: Any) -> None:
        if isinstance(history, Exception):
            self._history = {}
            self._history_note = (
                f"Past runs: job history could not be read ({type(history).__name__})."
            )
        else:
            self._history = history
            runs = sum(summary.total for summary in history.values())
            self._history_note = f"Past runs: {runs} jobs across {len(history)} checkpoint names."
        self._history_state = "ready"
        self._render_assets()
        self._update_summary_status()
        if self._details_mode == "summary":
            self._render_details()

    def _update_summary_status(self) -> None:
        rows = self._checkpoint_rows()
        assessed = (self._assessments.get(row["relative"]) for row in rows)
        verified = sum(bool(a and (a.hashed or a.identity == "Verified")) for a in assessed)
        ready = sum(
            1
            for row in rows
            if (self._assessments.get(row["relative"]) or RowAssessment("", "", 0, "")).ready
        )
        self.summary.set(
            f"{len(rows)} checkpoints: {verified} verified, {len(rows) - verified} need verification; "
            f"{ready} with experiments ready. {self._history_note}"
        )

    def _reload(self) -> None:
        self._load_cached_assets()
        self._start_assessment(read_history=True, refresh=True)

    # ----------------------------------------------------------------- the model's page (read-only)

    def _facts_reader(self) -> ModelFactsReader:
        """One reader per Learning tab, so a second opening reuses what the first one read."""
        reader: ModelFactsReader | None = getattr(self.owner, "_model_facts_reader", None)
        if reader is None:
            from src.learning.learning_paths import get_learning_records_path

            controller = getattr(self.owner, "learning_controller", None)
            writer = getattr(controller, "_learning_record_writer", None)
            records = getattr(writer, "records_path", None)
            reader = ModelFactsReader(
                records_path=Path(records or get_learning_records_path(create_parent=False)),
                repository=self._history_repository(),
            )
            if self._history_repository() is not None:
                self.owner._model_facts_reader = (
                    reader  # one without the history is not worth keeping
                )
        return reader

    def _read_facts(self, *, refresh: bool = False) -> None:
        self._facts_cancel.set()
        self._facts_cancel = cancel = threading.Event()
        reader = self._facts_reader()
        missing = "" if self._history_repository() is not None else NO_HISTORY_NOTE

        def shown(result: Any) -> None:
            if cancel.is_set():
                return
            if isinstance(result, ModelFactsReport):
                self._facts, self._facts_note = result, missing
            else:
                self._facts_note = f"The facts could not be read ({type(result).__name__})."
            self._render_page()

        def run() -> None:
            try:
                result: Any = reader.read(cancelled=cancel.is_set, refresh=refresh)
            except InterruptedError:
                return
            except Exception as exc:  # noqa: BLE001 - the list and the tools work without the facts
                logger.exception("Model facts could not be read")
                result = exc
            self._deliver((0, "page", result, shown))

        get_thread_registry().spawn(
            target=run, name="model-evidence-facts", purpose="read-only facts for the model page"
        )

    def _render_page(self) -> None:
        row = self._selected()
        if row is None:
            self.page.draw(message_page("Select a model", "Its page appears here."))
            return
        title = display_name(row)
        if self._facts is None:
            self.page.draw(message_page(title, self._facts_note, self._next_answer))
            return
        name, digest = Path(row["relative"]).name, str(row.get("sha256") or "")
        record, why = select_record(self._facts, name, digest)
        if record is None:
            self.page.draw(message_page(title, why, self._next_answer))
            return
        problems = [*self._facts.problems, *filter(None, (self._facts_note,))]
        self.page.draw(build_page(record, self._next_answer, title=title, problems=problems))

    def _set_next_answer(self, answer: NextTest) -> None:
        self._next_token += 1
        self._next_answer = answer
        self._render_page()

    def _find_next_answer(self, inputs: tuple[Any, ...]) -> None:
        """Ask What Should I Test Next? for its first answer without opening it; the tools stay usable meanwhile."""
        try:
            services = capture_services(self.owner)
        except (ValueError, AttributeError) as exc:
            self._set_next_answer(NextTest(f"not known: {exc}"))
            return
        self._set_next_answer(NEXT_PENDING)
        token = self._next_token

        def shown(answer: NextTest) -> None:
            if token == self._next_token:
                self._set_next_answer(answer)

        def run() -> None:
            try:
                # Its own registry instance: a verification may be using the window's at the same time.
                own = (*inputs[:-1], self._library_resolver())
                answer = next_test_of(build_view(assess_model(self._context(own), services)))
            except Exception as exc:  # noqa: BLE001 - one sentence of the page, never the window
                logger.debug("No next test for the model page", exc_info=True)
                answer = NextTest(f"not known: {exc}")
            self._deliver((0, "page", answer, shown))

        get_thread_registry().spawn(
            target=run, name="model-evidence-next", purpose="read-only next test for the model page"
        )

    # ----------------------------------------------------------------- rows

    def _checkpoint_rows(self) -> list[dict[str, Any]]:
        return [row for row in self.census.get("assets", []) if row.get("kind") == "checkpoint"]

    def _history_for(self, row: Mapping[str, Any]) -> ModelRunSummary | None:
        if self._history is None:
            return None
        return self._history.get(checkpoint_key(Path(str(row.get("relative", ""))).name))

    def _row_values(self, row: Mapping[str, Any]) -> tuple[str, ...]:
        assessment = self._assessments.get(row["relative"])
        history = self._history_for(row)
        if self._history_state == "unavailable":
            runs, last = "n/a", ""
        elif self._history is None:
            runs, last = "…", ""
        elif history is None:
            runs, last = "none", ""
        else:
            runs, last = history.runs_label(), history.last_run
        warning = (
            "Never completed in past runs (see details). "
            if history is not None and history.failed and not history.completed
            else ""
        )
        if assessment is None:
            identity = (
                "Verified file" if row.get("identity_status") == "verified" else "Not verified"
            )
            return (identity, row.get("family", "unknown"), runs, last, "…", warning + "Assessing…")
        ready = "" if assessment.ready is None else str(assessment.ready)
        verdict = self._verdicts.get(str(row.get("sha256") or ""))
        next_step = assessment.next_step
        family = assessment.family
        if verdict is not None:
            next_step = f"Your verdict: {verdict.describe()[0]}. " + (
                "" if assessment.ready else next_step
            )
            clash = self._clash(row, assessment, verdict)
            if clash:
                family = f"{clash[0]}, verdict {clash[1]} (disagree)"
                next_step = f"Header and verdict disagree: {clash[0]} or {clash[1]}. " + next_step
        return (
            assessment.identity,
            family,
            runs,
            last,
            ready,
            warning + next_step,
        )

    @staticmethod
    def _clash(
        row: Mapping[str, Any], assessment: RowAssessment | None, verdict: ProbeVerdict | None
    ) -> tuple[str, str] | None:
        header = str(row.get("family") or "unknown")
        if header == "unknown" and assessment is not None:
            header = assessment.family
        return disagreeing_families(header, verdict)

    def _render_assets(self) -> None:
        selected_row = self._selected()
        selected_relative = selected_row["relative"] if selected_row else None
        query = self.filter.get().casefold()
        self._rows = {}
        entries = []
        for i, row in enumerate(self.census.get("assets", [])):
            if row["kind"] != "checkpoint":
                continue
            if query not in (row["relative"] + " " + row["kind"] + " " + row["family"]).casefold():
                continue
            entries.append((str(i), row, self._row_values(row)))
        column, reverse = self._sort
        if column != "#0" or reverse:
            index = (
                ("identity", "family", "runs", "last_run", "ready", "next").index(column)
                if column != "#0"
                else -1
            )

            def sort_key(entry: tuple[str, dict[str, Any], tuple[str, ...]]) -> Any:
                text = display_name(entry[1]) if index < 0 else entry[2][index]
                head = text.split(" ", 1)[0]
                return (
                    (0, float(head), text)
                    if head.replace(".", "", 1).isdigit()
                    else (1, 0.0, text.casefold())
                )

            entries.sort(key=sort_key, reverse=reverse)
        if [key for key, _row, _values in entries] == list(self.tree.get_children()):
            # Same rows in the same order: update in place so the selection (and its event) is untouched.
            for key, row, values in entries:
                self._rows[key] = row
                self.tree.item(key, text=display_name(row), values=values)
            return
        self.tree.delete(*self.tree.get_children())
        for key, row, values in entries:
            self._rows[key] = row
            self.tree.insert("", "end", iid=key, text=display_name(row), values=values)
            if row["relative"] == selected_relative:
                self.tree.selection_set(key)

    def _sorter(self, column: str) -> Callable[[], None]:
        return lambda: self._sort_by(column)

    def _sort_by(self, column: str) -> None:
        current, reverse = self._sort
        self._sort = (
            column,
            not reverse if current == column else column in ("runs", "last_run", "ready"),
        )
        self._render_assets()

    def _selected(self) -> dict[str, Any] | None:
        selection = self.tree.selection()
        return self._rows.get(selection[0]) if selection else None

    def _resolver(self) -> ModelIdentityResolver:
        return ModelIdentityResolver(
            family_lookup=RegistryFamilyLookup(self.registry),
            sha_lookup=RegistryShaLookup(self.registry),
        )

    def _render_details(self) -> None:
        row = self._selected()
        if row is None:
            return
        lines = [display_name(row), ""]
        assessment = self._assessments.get(row["relative"])
        if assessment is None:
            lines.append("Assessing… (identity, family and catalog experiments)")
        else:
            lines.append(f"NEXT STEP: {assessment.next_step}")
            lines.append("")
            lines.extend(assessment.lines)
            if assessment.can_test:
                lines.append("")
                lines.append(
                    "WHAT YOU CAN TEST ON THIS MODEL (from its policy and your Learning baseline; nothing is run)"
                )
                lines.extend("  " + line for line in assessment.can_test)
        lines.append("")
        lines.append("PAST RUNS (observational; never used as a recommendation)")
        history = self._history_for(row)
        if self._history is None or self._history_state != "ready":
            lines.append("  " + self._history_note)
        elif history is None:
            lines.append("  No jobs in history for this checkpoint name.")
        else:
            lines.extend("  " + line for line in history.describe())
            from src.gui.controllers.model_evidence_probe import history_recipe

            usual = history_recipe(history)
            if usual is not None:
                lines.append(
                    "  Your usual settings: "
                    + usual.label.removeprefix("Your usual settings (").removesuffix(")")
                    + ". Offered as a Compatibility Probe recipe; not a recommendation."
                )
            if assessment is not None:
                lines.extend(compare_with_history(assessment.catalog_claims, history))
        lookup = describe_result(self._lookups.get(str(row.get("sha256") or "")))
        if lookup:
            lines.append("")
            lines.append(
                "CIVITAI (looked up by SHA-256; unreviewed identification, never settings)"
            )
            lines.append("  " + lookup)
        verdict = self._verdicts.get(str(row.get("sha256") or ""))
        if verdict is not None:
            lines.append("")
            lines.append("YOUR PROBE VERDICT (advisory; changes nothing until you classify)")
            lines.extend("  " + line for line in verdict.describe())
            clash = self._clash(row, assessment, verdict)
            if clash:
                lines.append(
                    f"  They disagree: the file header says {clash[0]}, your verdict says {clash[1]}."
                )
        if assessment is not None and assessment.catalog_claims:
            lines.append("")
            lines.append("CATALOG CLAIMS (advisory; source class and confidence in brackets)")
            for name, values in sorted(assessment.catalog_claims.items()):
                lines.append(f"  {name}: {'; '.join(values[:3])}")
        not_working = "Not Working" in Path(display_name(row)).parts
        if not_working or (history is not None and history.failed and not history.completed):
            from src.learning.model_triage import triage

            family = (
                assessment.family.split(" ", 1)[0]
                if assessment
                else str(row.get("family") or "unknown")
            )
            causes = triage(
                header=row.get("header"),
                family=family,
                history=history,
                civitai_base_model=base_model_hint(self._lookups.get(str(row.get("sha256") or ""))),
            )
            title = (
                "WHY IT MAY NOT WORK (this file is in your 'Not Working' folder; hypotheses, not verdicts)"
                if not_working
                else "WHY IT MAY NOT WORK (no past run completed; hypotheses, not verdicts)"
            )
            # Shown right under the next step, where a 'Not Working' investigation starts.
            lines[3:3] = [title, *("  • " + cause for cause in causes), ""]
        self._show("\n".join(lines), mode="summary")

    def _inspect_asset(self) -> None:
        row = self._selected()
        if not row:
            return

        def inspect(
            _cancelled: Callable[[], bool], _progress: Callable[[str], None]
        ) -> dict[str, Any]:
            target = self._resolver().resolve(Path(row["relative"]).name)
            return {
                "asset": row,
                "identity": target.identity.to_dict(),
                "policy": target.policy.policy_id,
                "coverage": [
                    {
                        "field": c.field,
                        "status": c.status,
                        "claims": [vars(claim) for claim in c.claims],
                        "reason": c.reason,
                    }
                    for c in self.catalog.coverage(
                        target.identity,
                        asset_kind=row["kind"],
                        variant=target.identity.key
                        if target.policy.qualified
                        else "sdxl_turbo"
                        if row["header"].get("checkpoint_variant") == "turbo"
                        else "",
                    )
                ],
                "gaps": [
                    vars(g)
                    for g in evidence_gaps(
                        self.catalog, target, variant=row["header"].get("checkpoint_variant") or ""
                    )
                ],
            }

        self._work(inspect, self._show)

    def _load_cached_assets(self) -> None:
        """Rows from the persisted registry cache: one per real file, with its saved identity (never hashes)."""
        rows: list[dict[str, Any]] = []
        self._paths = {}
        seen: dict[str, int] = {}
        missing = 0
        verified_sha256 = getattr(self.registry, "verified_sha256", None)
        supported = getattr(self.registry, "supported_roots", None)
        roots = []
        for kind, root in supported() if callable(supported) else ():
            if kind is AssetKind.CHECKPOINT:
                try:
                    roots.append(root.resolve())
                except OSError:
                    continue
        for record in self.registry.cached_snapshot().records_for(AssetKind.CHECKPOINT):
            for location in record.locations:
                if location.kind != AssetKind.CHECKPOINT:
                    continue
                try:
                    resolved = location.path.resolve()
                    real = os.path.normcase(str(resolved))
                    exists = location.path.is_file()
                    # Relative to the configured checkpoint folder, so subfolders such as "Not Working" show.
                    relative = (
                        next(
                            (
                                resolved.relative_to(root).as_posix()
                                for root in roots
                                if resolved.is_relative_to(root)
                            ),
                            None,
                        )
                        or location.path.relative_to(location.root).as_posix()
                    )
                except (ValueError, OSError):
                    continue
                if not exists:
                    missing += 1
                    continue
                digest = verified_sha256(location.path) if callable(verified_sha256) else None
                verified = bool(digest) and digest == record.sha256
                family = (
                    record.compatibility.family.value
                    if record.compatibility and record.compatibility.family
                    else "unknown"
                )
                row: dict[str, Any] = {
                    "kind": "checkpoint",
                    "relative": f"{CHECKPOINT_ROOT_LABEL}/{relative}",
                    "family": family,
                    "identity_status": "verified" if verified else "pending",
                    "size": location.byte_size,
                    "sha256": record.sha256 if verified else None,
                    "header": {
                        "checkpoint_variant": checkpoint_variant_from_metadata(
                            record.embedded_metadata
                        )
                    },
                }
                if real in seen:  # the same file reached through a link and its real folder
                    if verified and rows[seen[real]]["identity_status"] != "verified":
                        rows[seen[real]] = row
                    continue
                seen[real] = len(rows)
                rows.append(row)
                self._paths[row["relative"]] = location.path
        rows.sort(key=lambda item: display_name(item).casefold())
        self.census = {"assets": rows, "complete": False, "errors": [], "cached": True}
        if missing:
            self.status.set(
                f"{missing} saved entr{'y points' if missing == 1 else 'ies point'} to a file that no longer exists (ignored). "
                + self.status.get()
            )
        self._render_assets()

    # ----------------------------------------------------------------- scanning and verification

    def _refresh(self, verify: bool) -> None:
        def finished(result: Any) -> None:
            census, self.targets = result
            self.census = census
            webui = getattr(self.registry, "webui_root", None)
            self._paths = (
                {row["relative"]: Path(webui) / row["relative"] for row in census["assets"]}
                if webui
                else {}
            )
            checkpoints = [row for row in census["assets"] if row["kind"] == "checkpoint"]
            pending = sum(row["identity_status"] != "verified" for row in checkpoints)
            self.status.set(
                f"{'Complete' if census['complete'] else 'Partial'}: {len(census['assets'])} files, "
                f"{census['verified']} verified ({census['unchanged']} reused from earlier scans); "
                f"{pending} checkpoints still unverified; {len(census['errors'])} errors."
                + (
                    ""
                    if verify
                    else " Quick scan does not hash: use Scan & Verify Library to identify files."
                )
            )
            self._render_assets()
            self._start_assessment()

        def scan(cancelled: Callable[[], bool], progress: Callable[[str], None]) -> Any:
            census = refresh_census(
                self.registry,
                verify=verify,
                budget=VERIFY_BUDGET if verify else CensusBudget(),
                cancelled=cancelled,
                progress=progress,
            )
            resolver = self._resolver()
            targets = [
                resolver.resolve(Path(row["relative"]).name)
                for row in census["assets"]
                if row["kind"] == "checkpoint"
            ]
            return census, targets

        self.status.set(
            "Scanning and verifying the library. Each finished file is saved; Cancel keeps them."
            if verify
            else "Quick scan (no hashing)…"
        )
        self._work(scan, finished, scope=SCOPE_LIBRARY)

    def _verify_selected(self) -> None:
        row = self._selected()
        path = self._paths.get(row["relative"]) if row else None
        if row is None or path is None:
            self.status.set("Select a checkpoint from the list first.")
            return

        def verify(cancelled: Callable[[], bool], progress: Callable[[str], None]) -> str:
            def on_bytes(_path: Path, done: int, total: int) -> None:
                progress(f"Verifying {display_name(row)}: {done / 1e9:.1f} of {total / 1e9:.1f} GB")

            self.registry.refresh(checkpoint_paths=[path], cancelled=cancelled, progress=on_bytes)
            return str(self.registry.verified_sha256(path) or "")

        def done(digest: str) -> None:
            if digest:
                row.update(identity_status="verified", sha256=digest)
                self.status.set(
                    f"Verified {display_name(row)} (SHA-256 {digest[:12]}…). Saved for next session."
                )
            else:
                self.status.set(f"{display_name(row)} could not be verified.")
            self._start_assessment()

        self._work(verify, done, scope=SCOPE_LIBRARY)

    # ----------------------------------------------------------------- selection

    def _selected_model_changed(self) -> None:
        if self._busy and self._work_scope == SCOPE_LIBRARY:
            # A scan, verification or save keeps running; this selection is planned once it finishes.
            self._replan_after_work = True
        else:
            self._cancel.set()
            self._generation += 1
            self._busy = False
        self.proposal_plan = self.planning_context = None
        self.proposals = []
        if self._proposal_dialog is not None and self._proposal_dialog.winfo_exists():
            self._proposal_dialog.refuse_stale()
        row = self._selected()
        assessment = self._assessments.get(row["relative"]) if row else None
        ready = f" ({assessment.ready})" if assessment and assessment.ready is not None else ""
        self.proposed_button.configure(
            text=f"Proposed Experiments{ready or ' (checking…)'}"
            if row
            else "Proposed Experiments (select a model)",
            state="disabled",
        )
        self.verify_button.configure(state="normal" if row else "disabled")
        self.probe_button.configure(state="normal" if row else "disabled")
        self.review_button.configure(state="normal" if row and row.get("sha256") else "disabled")
        verdict_dialog = self._verdict_dialog
        if (
            verdict_dialog is not None
            and bool(verdict_dialog.winfo_exists())
            and (row is None or row.get("sha256") != verdict_dialog.sha256)
        ):
            verdict_dialog.mark_stale(
                "The selected checkpoint changed. Close this review and open one for it."
            )
        self.next_button.configure(state="disabled")
        probe = self._probe_dialog
        if (
            probe is not None
            and bool(probe.winfo_exists())
            and (row is None or row["relative"] != getattr(probe, "relative", None))
        ):
            probe.mark_stale(
                "The selected checkpoint changed. Close this probe and open one for the new selection."
            )
        self._next_report = None
        dialog = self._next_dialog
        follow = dialog is not None and bool(dialog.winfo_exists())
        if dialog is not None and follow:
            dialog.mark_stale(
                "The selected model changed. Updating for the new selection…"
                if row
                else "The selected model changed. Refresh from the new selection."
            )
        self._render_details()
        can_plan = getattr(self.owner, "learning_controller", None) is not None
        self._set_next_answer(NEXT_PENDING if row and can_plan else NEXT_UNKNOWN)
        if row and can_plan and not self._busy:
            self._next_when_ready = self._next_when_ready or follow
            self._plan(open_dialog=False)

    def _capture_planning_inputs(self, row: Mapping[str, Any] | None = None) -> tuple[Any, ...]:
        row = row or self._selected()
        if not row or row["kind"] != "checkpoint":
            raise ValueError("Select a checkpoint first.")
        controller = self.owner.learning_controller
        baseline = copy.deepcopy(
            controller.authoring_baseline() or controller._get_baseline_config()
        )
        getter = getattr(controller.app_controller, "get_current_global_prompt_policy", None)
        policy = getter() if callable(getter) else None
        if isinstance(policy, dict):
            from src.pipeline.global_prompt_policy import apply_global_prompt_policy

            baseline = apply_global_prompt_policy(baseline, **policy)
        return (
            copy.deepcopy(row),
            baseline,
            capture_resources(controller),
            self.catalog,
            self._resolver(),
        )

    @staticmethod
    def _context(inputs: tuple[Any, ...]) -> ProposalPlanningContext:
        row, baseline, resources, catalog, resolver = inputs
        if load_operator_catalog().revision != catalog.revision:
            raise ValueError("Evidence catalog changed; reopen the window to revalidate findings.")
        variant = (row.get("header") or {}).get("checkpoint_variant") or ""
        return planning_context_for(
            row["relative"],
            baseline,
            resources,
            variant=variant,
            catalog=catalog,
            resolver=resolver,
        )

    def _plan(self, *, open_dialog: bool = True) -> None:
        row = self._selected()
        if not row or row["kind"] != "checkpoint":
            self.status.set("Select a checkpoint first. Accessories receive usage metadata.")
            return
        inputs = self._capture_planning_inputs()

        def planned(
            _cancelled: Callable[[], bool], _progress: Callable[[str], None]
        ) -> tuple[ProposalPlanningContext, ProposalPlan]:
            context = self._context(inputs)
            return context, EvidenceProposalPlanner().plan(context)

        def show(result: Any) -> None:
            self.planning_context, self.proposal_plan = result
            target = self.planning_context.target
            self.proposals = list(self.proposal_plan.proposals)
            if not any(t.identity == target.identity for t in self.targets):
                self.targets.append(target)
            count = sum(p.runnable for p in self.proposals)
            self.proposed_button.configure(text=f"Proposed Experiments ({count})", state="normal")
            self.next_button.configure(state="normal")
            current_row = self._selected()
            if current_row is not None and target.identity.sha256:
                current_row.update(identity_status="verified", sha256=target.identity.sha256)
            if count:
                summary = (
                    f"{count} experiment{'s' if count != 1 else ''} ready for this checkpoint."
                )
            else:
                summary = "No experiment is ready for this checkpoint; the details below say why."
            self.status.set(summary + " Planning used no prompt, network lookup or generation.")
            if open_dialog:
                self._proposal_dialog = ModelEvidenceProposalsDialog(self, self.proposal_plan)
                self._keep_in_front(self._proposal_dialog)
            if self._next_when_ready:
                self._next_when_ready = False
                self._test_next()
            else:
                self._find_next_answer(inputs)

        self._work(planned, show)

    def _keep_in_front(self, dialog: tk.Toplevel) -> None:
        """A child dialog stays above this window, and closing it returns here, not to the main window."""
        try:
            dialog.transient(self)
        except tk.TclError:
            return

        def returned(event: Any) -> None:
            if event.widget is dialog and not self._closed:
                self.after_idle(self.bring_to_front)

        dialog.bind("<Destroy>", returned, add="+")

    def request_next_test(self, model_name: str) -> None:
        """Entry from Learning results: select the experiment's checkpoint, then open the suggestion."""
        wanted = checkpoint_key(Path(str(model_name or "")).name)
        key = next(
            (
                k
                for k, row in self._rows.items()
                if wanted and checkpoint_key(Path(row["relative"]).name) == wanted
            ),
            None,
        )
        if key is None:
            self.status.set(
                "The current model is not in the cached checkpoint list. Select a checkpoint, "
                "or run Scan & Verify Library first."
            )
            return
        self._next_when_ready = True
        self.tree.selection_set(key)
        self.tree.see(key)

    def _test_next(self) -> None:
        row = self._selected()
        if not row or row["kind"] != "checkpoint":
            self.status.set("Select a checkpoint first.")
            return
        try:
            inputs, services = self._capture_planning_inputs(), capture_services(self.owner)
        except (ValueError, AttributeError) as exc:
            self.status.set(f"Cannot assess this model yet: {exc}")
            return
        self.status.set("Reading saved evidence… no generation, network or AI is used.")

        def assess_work(_cancelled: Callable[[], bool], _progress: Callable[[str], None]) -> Any:
            return assess_model(self._context(inputs), services)

        def show(report: IntelligenceReport) -> None:
            self._next_report = report
            view = build_view(report)
            self._set_next_answer(next_test_of(view))
            geometry = None
            if self._next_dialog is not None and self._next_dialog.winfo_exists():
                geometry = self._next_dialog.geometry()
                self._next_dialog.close()
            self._next_dialog = NextTestDialog(
                self,
                view,
                on_open=self._open_next_action,
                on_refresh=self._test_next,
            )
            if geometry:
                self._next_dialog.geometry(geometry)
            wire_ai_pick(self, self._next_dialog, report, inputs[0])
            self._keep_in_front(self._next_dialog)
            self.status.set(
                "What Should I Test Next? is ready and follows your selection. Nothing was started."
            )

        self._work(assess_work, show)

    def _open_next_action(self, action_id: str) -> None:
        """Revalidate against current evidence on the worker, then use an existing workflow."""
        if self._busy:
            self.status.set("Wait for the current bounded operation, then choose the action again.")
            return
        inputs, services = self._capture_planning_inputs(), capture_services(self.owner)

        def check(_cancelled: Callable[[], bool], _progress: Callable[[str], None]) -> Any:
            return revalidate(action_id, self._context(inputs), services)

        def route(result: Any) -> None:
            if result is None:
                message = (
                    "Evidence changed since this suggestion. Refresh What Should I Test Next?."
                )
                if self._next_dialog is not None and self._next_dialog.winfo_exists():
                    self._next_dialog.mark_stale(message)
                self.status.set(message)
                return
            self._route_next(route_for(result[0]), result[0].executable)

        self._work(check, route)

    def _route_next(self, route: Any, executable: bool) -> None:
        """Open the existing operator workflow only. No setting changes and no job admission here."""
        if route.workflow == WORKFLOW_IDENTITY_VERIFICATION:
            # The step is "verify this file": do it, for the selected checkpoint only (hash, persist; no generation).
            if self._paths.get((self._selected() or {}).get("relative", "")) is not None:
                self._verify_selected()
            else:
                self.status.set(
                    route.guidance
                    or "Run Scan & Verify Library to identify this checkpoint's file."
                )
        elif route.workflow == WORKFLOW_CATALOG_RESEARCH:
            self.status.set(
                "Use More… > Look up selected model on Civitai, or import a reviewed catalog. "
                "Lookups ask before sending anything."
            )
        elif route.workflow == WORKFLOW_PROPOSED_EXPERIMENTS and executable:
            self._plan()
        elif route.workflow == WORKFLOW_DRAFT_PREPARATION and executable:
            self.owner._on_open_experiment_library()
            self.status.set(
                "Open the saved draft in the Experiment Library; Run stays an explicit step."
            )
        elif route.workflow == WORKFLOW_LEARNING_REVIEW and executable:
            identity = route.target_id

            def loaded(payload: Any) -> None:
                if payload and self.owner._restore_from_store_payload(
                    payload, experiment_id=identity
                ):
                    self.status.set("Opened the experiment in Learning. Rate or inspect it there.")
                else:
                    self.status.set("That saved experiment could not be opened.")

            self._work(lambda _c, _p: self.owner.experiment_store.load_session(identity), loaded)
        elif route.workflow == WORKFLOW_RECOMMENDATION_APPLY and executable:
            panel = getattr(self.owner, "review_panel", None)
            if panel is not None:
                panel.show_recommendations()
            self.status.set(
                "Recommendations are shown in Learning. Apply still asks for your confirmation."
            )
        else:
            self.status.set(route.guidance or "Nothing can be opened for this suggestion.")

    def _save_selected(
        self, dialog: ModelEvidenceProposalsDialog, *, queue_to_learning: bool
    ) -> None:
        inputs, ids, accepted = self._capture_planning_inputs(), dialog.selection_ids(), dialog.plan
        prompt_context = copy.deepcopy(self._qualification_prompt)

        def saved(identities: Any) -> None:
            self.status.set(
                f"Saved/preserved {len(identities)} Experiment Library drafts. No jobs admitted."
            )
            if dialog.winfo_exists():
                dialog.status.set(self.status.get())
            if queue_to_learning:
                self.owner._on_open_experiment_library()

        self._work(
            lambda cancelled, _p: save_drafts(
                accepted,
                ids,
                self._context(inputs),
                self.owner.experiment_store,
                cancelled=cancelled,
                prompt_context=prompt_context,
            ),
            saved,
            scope=SCOPE_LIBRARY,
        )

    def _choose_qualification_prompt(self, *, change: bool = False) -> Any:
        if self._qualification_prompt is not None and not change:
            return self._qualification_prompt
        panel = getattr(self.owner, "experiment_panel", None)
        selected = panel._get_selected_prompt_payload() if panel is not None else None
        if selected and not change:
            metadata = {
                "prompt_source": "pack",
                "selected_prompt_pack_path": selected.get("prompt_pack_path", ""),
                "selected_prompt_pack_name": selected.get("prompt_pack_name", ""),
                "selected_prompt_index": selected.get("prompt_index", 0),
                "selected_prompt_label": selected.get("label", ""),
            }
            self._qualification_prompt = (
                str(selected.get("prompt_text", "")),
                str(selected.get("negative_prompt_text", "")),
                metadata,
            )
        else:
            experiment = self.owner.learning_controller.learning_state.current_experiment
            prompt = getattr(experiment, "prompt_text", "") if not change else ""
            negative = str(
                (getattr(experiment, "metadata", {}) or {}).get("selected_prompt_negative_text", "")
            )
            if not prompt or change:
                self._qualification_prompt = choose_prompt_context(
                    self, selected, (prompt, negative)
                )
            else:
                metadata = getattr(experiment, "metadata", {}) or {}
                source = {
                    k: copy.deepcopy(v)
                    for k, v in metadata.items()
                    if k == "prompt_source" or k.startswith("selected_prompt_")
                }
                self._qualification_prompt = (
                    prompt,
                    negative,
                    source
                    if source.get("prompt_source") == "pack"
                    else {"prompt_source": "custom"},
                )
        return self._qualification_prompt

    def _preview_selected(self, dialog: ModelEvidenceProposalsDialog) -> None:
        if self._busy:
            self.status.set("Wait for the current bounded operation before Preview.")
            return
        prompt = self._choose_qualification_prompt()
        if prompt is None:
            return
        inputs, ids, accepted = self._capture_planning_inputs(), dialog.selection_ids(), dialog.plan
        getter = getattr(
            getattr(self.owner.learning_controller, "app_controller", None),
            "get_current_global_prompt_policy",
            None,
        )
        policy = copy.deepcopy(getter()) if callable(getter) else None

        def shown(previews: Any) -> None:
            if dialog.winfo_exists():
                dialog.show(
                    "\n\n".join(
                        f"{state.current_experiment.name}\n{summary.headline}\n"
                        + "\n".join(f"{k}: {v}" for k, v in summary.rows)
                        for state, _records, summary in previews
                    )
                )
                dialog.status.set(
                    f"{len(previews)} canonical Learning Previews compiled; no drafts, jobs, ratings or profiles written."
                )

        self._work(
            lambda cancelled, _p: preview_selected(
                accepted,
                ids,
                self._context(inputs),
                prompt=prompt[0],
                negative=prompt[1],
                prompt_metadata=prompt[2],
                global_policy=policy,
                cancelled=cancelled,
            ),
            shown,
            scope=SCOPE_LIBRARY,
        )

    def _queue_selected(self, dialog: ModelEvidenceProposalsDialog) -> None:
        if self._busy or dialog._stale:
            return
        service = getattr(self.owner, "qualification_batch", None)
        if service is None:
            dialog.status.set("Canonical Learning/JobService admission is unavailable.")
            return
        inputs, ids, plan = self._capture_planning_inputs(), dialog.selection_ids(), dialog.plan

        def prepared(batch: Any) -> None:
            if not dialog.winfo_exists() or dialog._stale:
                return
            dialog.show(batch.confirmation)
            if not any(entry.records for entry in batch.experiments):
                dialog.status.set(
                    "Every selected experiment already has jobs. Open Experiment Library to review; reruns require a new experiment."
                )
                return
            generation = self._generation
            if not messagebox.askyesno(
                "Queue qualification batch", batch.confirmation, parent=dialog
            ):
                dialog.status.set(
                    "Generation not confirmed. Drafts remain saved; zero jobs admitted."
                )
                return
            if (
                self._closed
                or generation != self._generation
                or not dialog.winfo_exists()
                or dialog._stale
            ):
                return
            fresh_inputs = self._capture_planning_inputs()

            def admitted(outcome: Any) -> None:
                self.status.set(outcome.describe())
                if dialog.winfo_exists():
                    dialog.status.set(outcome.describe())
                    dialog.show(outcome.describe())

            self._work(
                lambda cancelled, _p: service.admit(
                    batch, self._context(fresh_inputs), confirmed=True, cancelled=cancelled
                ),
                admitted,
                scope=SCOPE_LIBRARY,
            )

        def context_ready(saved_prompt: Any) -> None:
            if not dialog.winfo_exists() or dialog._stale:
                return
            if saved_prompt is not None:
                self._qualification_prompt = saved_prompt
            prompt_context = self._choose_qualification_prompt()
            if prompt_context is None:
                return
            self._work(
                lambda cancelled, _p: service.prepare(
                    plan, ids, self._context(inputs), prompt_context, cancelled=cancelled
                ),
                prepared,
                scope=SCOPE_LIBRARY,
            )

        self._work(
            lambda _cancelled, _p: service.saved_prompt_context(ids),
            context_ready,
            scope=SCOPE_LIBRARY,
        )

    # ----------------------------------------------------------------- compatibility probe (MEC-901)

    def _probe(self) -> None:
        row = self._selected()
        if not row or row["kind"] != "checkpoint":
            self.status.set("Select a checkpoint first.")
            return
        controller = getattr(self.owner, "learning_controller", None)
        if controller is None:
            self.status.set("Learning is unavailable, so a probe cannot be prepared.")
            return
        from src.gui.controllers.model_evidence_probe import probe_options, sidecar_base_model

        row = copy.deepcopy(row)
        resources = capture_resources(controller)
        history = self._history_for(row)
        path = self._paths.get(row["relative"])
        variant = str((row.get("header") or {}).get("checkpoint_variant") or "")
        resolver = self._resolver()

        looked_up = base_model_hint(self._lookups.get(str(row.get("sha256") or "")))

        def resolve(_cancelled: Callable[[], bool], _progress: Callable[[str], None]) -> Any:
            return resolver.resolve(Path(row["relative"]).name), sidecar_base_model(
                path
            ) or looked_up

        def ready(result: Any) -> None:
            target, hint = result
            # Said before any hash is asked for: verifying would never make a fixed profile probeable.
            if target.policy.profile_ref is not None:
                self.status.set(
                    "This checkpoint has a fixed executable profile that owns its settings; no probe is needed."
                )
                return
            if not target.identity.sha256:
                self.status.set(
                    "Verify Selected first: a probe needs the checkpoint's verified SHA-256."
                )
                return
            if target.policy.qualified:
                self.status.set(
                    "This checkpoint has a fixed executable profile that owns its settings; no probe is needed."
                )
                return
            options = probe_options(
                family=target.identity.family,
                variant=variant,
                base_model_hint=hint,
                history=history,
                resources=resources,
            )
            if self._probe_dialog is not None and self._probe_dialog.winfo_exists():
                self._probe_dialog.destroy()
            dialog = CompatibilityProbeDialog(
                self,
                model=target.identity.display_name,
                sha256=target.identity.sha256,
                family=target.identity.family,
                recipes=options.recipes,
                preselected=options.preselected,
                unavailable=options.unavailable,
                notes=options.notes,
                on_queue=self._queue_probe,
            )
            dialog.relative = row["relative"]  # type: ignore[attr-defined]
            self._probe_dialog = dialog
            self._keep_in_front(dialog)

        self._work(resolve, ready)

    def _queue_probe(self, dialog: CompatibilityProbeDialog) -> None:
        if self._busy or dialog._stale:
            return
        service = getattr(self.owner, "qualification_batch", None)
        if service is None:
            dialog.status.set("Canonical Learning/JobService admission is unavailable.")
            return
        try:
            design = dialog.design()
        except ValueError as exc:
            dialog.status.set(str(exc))
            return
        row = next(
            (
                r
                for r in self._checkpoint_rows()
                if r["relative"] == getattr(dialog, "relative", None)
            ),
            None,
        )
        if row is None:
            dialog.mark_stale("This checkpoint is no longer listed. Refresh and reopen the probe.")
            return
        from src.gui.controllers.model_evidence_probe import prepare_probe

        inputs = self._capture_planning_inputs(row)
        dialog.status.set("Preparing the probe Preview… (nothing is generated yet)")

        def prepared(batch: Any) -> None:
            if not dialog.winfo_exists() or dialog._stale:
                return
            dialog.show(batch.confirmation)
            if not any(entry.records for entry in batch.experiments):
                dialog.status.set(
                    "This exact probe already has jobs. Open Experiment Library to review it."
                )
                return
            generation = self._generation
            if not messagebox.askyesno(
                "Queue compatibility probe", batch.confirmation, parent=dialog
            ):
                dialog.status.set(
                    "Generation not confirmed. The probe draft is saved; zero jobs admitted."
                )
                return
            if (
                self._closed
                or generation != self._generation
                or not dialog.winfo_exists()
                or dialog._stale
            ):
                return
            fresh_inputs = self._capture_planning_inputs(row)

            def admitted(outcome: Any) -> None:
                self.status.set(outcome.describe())
                if dialog.winfo_exists():
                    dialog.status.set(outcome.describe())
                    dialog.show(
                        outcome.describe()
                        + "\n\nWhen the images finish, open Experiment Library to compare the recipes, then "
                        "record what you saw (Review Probe Result) from this catalog."
                    )

            self._work(
                lambda cancelled, _p: service.admit(
                    batch, self._context(fresh_inputs), confirmed=True, cancelled=cancelled
                ),
                admitted,
                scope=SCOPE_LIBRARY,
            )

        self._work(
            lambda cancelled, _p: prepare_probe(service, design, self._context(inputs), cancelled),
            prepared,
            scope=SCOPE_LIBRARY,
        )

    # ----------------------------------------------------------------- probe review (MEC-902)

    def _review_probe(self) -> None:
        row = self._selected()
        sha = str((row or {}).get("sha256") or "")
        if not row or not sha:
            self.status.set(
                "Verify Selected first: a verdict is recorded against the checkpoint's SHA-256."
            )
            return
        service = getattr(self.owner, "qualification_batch", None)
        store = getattr(service, "store", None)
        from src.gui.controllers.model_evidence_probe import describe_sessions, probe_sessions

        def load(_cancelled: Callable[[], bool], _progress: Callable[[str], None]) -> Any:
            return probe_sessions(store, sha) if store is not None else ()

        def ready(sessions: Any) -> None:
            if self._verdict_dialog is not None and self._verdict_dialog.winfo_exists():
                self._verdict_dialog.destroy()
            recipes = list(dict.fromkeys(label for s in sessions for label in s.recipes))
            dialog = ProbeVerdictDialog(
                self,
                model=display_name(row),
                sha256=sha,
                summary=describe_sessions(sessions),
                recipes=recipes,
                probe_ids=[s.experiment_id for s in sessions],
                results=[result for s in sessions for result in s.results],
                existing=self._verdicts.get(sha),
                on_save=self._save_verdict,
                on_classify=self._classify,
                on_library=self.owner._on_open_experiment_library,
            )
            dialog.relative = row["relative"]  # type: ignore[attr-defined]
            self._verdict_dialog = dialog
            self._keep_in_front(dialog)

        self._work(load, ready)

    def _save_verdict(self, dialog: ProbeVerdictDialog) -> ProbeVerdict | None:
        try:
            verdict = self.verdicts.save(dialog.verdict())
        except (OSError, ValueError) as exc:
            dialog.status.set(f"Verdict not saved: {exc}")
            return None
        self._verdicts[verdict.sha256] = verdict
        dialog.status.set(
            "Verdict saved (advisory). It is shown in the catalog; nothing else changed."
        )
        self._render_assets()
        self._render_details()
        self._read_facts()
        return verdict

    def _classify(self, dialog: ProbeVerdictDialog) -> None:
        if dialog._stale or self._busy:
            return
        path = self._paths.get(str(getattr(dialog, "relative", "")))
        if path is None:
            dialog.status.set("The checkpoint file is not available; refresh the catalog.")
            return
        try:
            verdict = dialog.verdict()
            target, document = classification_sidecar(path, verdict)
        except ValueError as exc:
            dialog.status.set(str(exc))
            return
        text = json.dumps(document, indent=2)
        if not messagebox.askyesno(
            "Apply classification",
            f"Create this file next to the checkpoint?\n\n{target}\n\n{text}\n\n"
            "StableNew then reads its base model as family evidence. Delete the file to undo.",
            parent=dialog,
        ):
            dialog.status.set("Not classified. Nothing was written.")
            return
        try:
            write_classification(target, document)
        except FileExistsError:
            dialog.status.set(f"{target.name} appeared meanwhile; it was not replaced.")
            return
        except OSError as exc:
            dialog.status.set(f"Could not write {target.name}: {exc}")
            return
        if self._save_verdict(dialog) is None:
            return
        dialog.status.set(f"Classified: wrote {target.name}. Re-reading this checkpoint…")
        self._verify_selected()

    def _open_draft(self, dialog: ModelEvidenceProposalsDialog) -> None:
        selected = dialog.tree.selection()
        if not selected or selected[0] not in dialog.proposals:
            return
        identity = selected[0]

        def loaded(payload: Any) -> None:
            if not payload:
                dialog.status.set("Save the highlighted runnable draft first.")
            elif self.owner._restore_from_store_payload(payload, experiment_id=identity):
                dialog.status.set(
                    "Opened in Learning Design. Choose prompt context, Build Preview, then explicitly Run there."
                )

        self._work(lambda _c, _p: self.owner.experiment_store.load_session(identity), loaded)

    def _hf_dialog(self) -> None:
        window = tk.Toplevel(self)
        window.title("Explicit evidence refresh — exact Hugging Face revision")
        self._keep_in_front(window)
        for row, (label, variable) in enumerate(
            (("Repository", self.repo), ("40-character commit", self.revision))
        ):
            ttk.Label(window, text=label).grid(row=row, column=0, padx=6, pady=6)
            ttk.Entry(window, textvariable=variable, width=50).grid(
                row=row, column=1, padx=6, pady=6
            )
        ttk.Button(window, text="Review disclosure and look up…", command=self._research_hf).grid(
            row=2, column=0, columnspan=2, pady=6
        )

    def _lookup_source(self, lookup: Lookup) -> None:
        if not messagebox.askyesno(
            "External identifier disclosure", lookup.disclosure, parent=self
        ):
            return

        def research(
            cancelled: Callable[[], bool], _progress: Callable[[str], None]
        ) -> dict[str, Any]:
            result = self._lookup.refresh(lookup, confirmed=True, cancelled=cancelled)
            if lookup.service == "civitai" and result["status"] in ("candidate", "service_error"):
                self.lookups.save(lookup.identifier, result)
            if result["status"] == "candidate" and not cancelled():
                root = operator_catalog_root() / "lookups"
                root.mkdir(parents=True, exist_ok=True)
                import hashlib

                atomic_write_text(
                    root / f"{hashlib.sha256(lookup.url.encode()).hexdigest()}.json",
                    json.dumps(result),
                )
            return result

        def shown(result: Any) -> None:
            self._lookups = self.lookups.load_all()
            self._show(result)

        self._work(research, shown, scope=SCOPE_LIBRARY)

    def _batch_lookup(self) -> None:
        rows = [
            row
            for row in self._checkpoint_rows()
            if row.get("identity_status") == "verified" and row.get("sha256")
        ]
        names = {str(row["sha256"]): display_name(row) for row in rows}
        pending = [sha for sha in names if sha not in self._lookups]
        hashes = pending or list(names)
        if not hashes:
            self.status.set(
                "Verify checkpoints first (Scan & Verify Library); lookups use verified SHA-256s."
            )
            return
        if not messagebox.askyesno(
            "Civitai lookup: external disclosure", disclosure(hashes, names), parent=self
        ):
            self.status.set("Nothing was sent.")
            return

        def run(cancelled: Callable[[], bool], progress: Callable[[str], None]) -> LookupSummary:
            return batch_lookup(
                hashes,
                store=self.lookups,
                refresh=self._lookup,
                confirmed=True,
                cancelled=cancelled,
                progress=progress,
            )

        def done(summary: LookupSummary) -> None:
            self._lookups = self.lookups.load_all()
            self.status.set(summary.describe())
            self._render_details()

        self._work(run, done, scope=SCOPE_LIBRARY)

    def _research(self) -> None:
        row = self._selected()
        if row and row.get("sha256") and row["identity_status"] == "verified":
            self._lookup_source(Lookup("civitai", row["sha256"]))
        else:
            self.status.set(
                "Verify the selected checkpoint (Verify Selected) before a hash lookup."
            )

    def _research_hf(self) -> None:
        try:
            self._lookup_source(
                Lookup("huggingface", self.repo.get().strip(), self.revision.get().strip())
            )
        except ValueError as exc:
            self.status.set(str(exc))

    def _import(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Import reviewed model_evidence_catalog/1 (advisory claims)",
            filetypes=[("JSON", "*.json")],
        )
        if not path:
            return

        def load(
            cancelled: Callable[[], bool], _progress: Callable[[str], None]
        ) -> EvidenceCatalog:
            imported = EvidenceCatalog.load(Path(path))
            records = {r.record_id: r for r in (*self.catalog.records, *imported.records)}
            merged = EvidenceCatalog(tuple(records.values()))
            if cancelled():
                raise InterruptedError("Catalog selection cancelled; previous revision preserved")
            select_operator_catalog(merged, operator_catalog_root())
            return merged

        def loaded(catalog: EvidenceCatalog) -> None:
            self.catalog = catalog
            self.status.set(
                "Reviewed catalog imported. Existing Custom, Learning, favorites and startup defaults were not written."
            )
            self._selected_model_changed()

        self._work(load, loaded, scope=SCOPE_LIBRARY)

    def _inspect_active(self) -> None:
        controller = self.owner.learning_controller
        experiment = controller.learning_state.current_experiment
        if not experiment:
            self.status.set("Open a saved experiment first.")
            return
        plan = copy.deepcopy(controller.learning_state.plan)
        experiment = copy.deepcopy(experiment)

        def inspect(
            _cancelled: Callable[[], bool], _progress: Callable[[str], None]
        ) -> dict[str, Any]:
            writer = controller._learning_record_writer
            ratings = (
                writer.get_rating_details_for_experiment(experiment.experiment_id) if writer else {}
            )
            return inspect_experiment(experiment, plan, ratings)

        self._work(inspect, self._show, scope=SCOPE_LIBRARY)

    def _export(self) -> None:
        directory = filedialog.askdirectory(
            parent=self, title="Export relative-path evidence report"
        )
        if directory:
            controller = self.owner.learning_controller
            experiment = copy.deepcopy(controller.learning_state.current_experiment)
            plan = copy.deepcopy(controller.learning_state.plan)

            def export(_cancelled: Callable[[], bool], _progress: Callable[[str], None]) -> Any:
                outcomes = []
                if experiment and experiment.metadata.get("evidence_proposal"):
                    writer = controller._learning_record_writer
                    ratings = (
                        writer.get_rating_details_for_experiment(experiment.experiment_id)
                        if writer
                        else {}
                    )
                    outcomes.append(inspect_experiment(experiment, plan, ratings))
                return export_report(
                    Path(directory),
                    build_report(self.census, self.catalog, self.targets, self.proposals, outcomes),
                )

            self._work(
                export,
                lambda paths: self.status.set("Exported " + ", ".join(path.name for path in paths)),
                scope=SCOPE_LIBRARY,
            )


def open_model_evidence(owner: Any) -> ModelEvidenceWindow:
    """One catalog window per owner: a second request brings the open window forward with its state intact."""
    existing = getattr(owner, "_model_evidence_window", None)
    if isinstance(existing, ModelEvidenceWindow) and not existing._closed:
        try:
            if existing.winfo_exists():
                existing.bring_to_front()
                return existing
        except tk.TclError:
            pass
    window = ModelEvidenceWindow(owner)
    try:
        owner._model_evidence_window = window
    except AttributeError:
        pass
    return window
