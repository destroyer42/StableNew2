"""LEARN-LOOP LOOP-2: the Suggestions and What changed panes of the "What you keep" window.

Deliberately small (the owner mostly works on the phone, LOOP-3). Every write needs the owner's click, and a change to
a favourite needs a confirmation. Reading and writing run on a worker; a failure is shown, never reported as done.
"""

from __future__ import annotations

import logging
import queue
import tkinter as tk
from collections.abc import Callable, Sequence
from tkinter import messagebox, ttk
from typing import Any

from src.gui.controllers.learning_loop_loader import LearningLoop, LoopView
from src.learning.learning_digest import (
    CARD_LIMIT,
    KIND_FINISH_OR_CLOSE,
    KIND_MAKE_DEFAULT,
    KIND_PROMPT_NOTE,
    KIND_TEST_THIS,
    Proposal,
)
from src.learning.learning_journal import SCOPE_TEXT, JournalEntry, local_date
from src.learning.proposal_decisions import (
    NEVER,
    NOT_NOW,
    DecisionNotRecorded,
    DecisionRefused,
)
from src.utils.thread_registry import get_thread_registry

log = logging.getLogger(__name__)

KIND_LABELS = {
    KIND_MAKE_DEFAULT: "Make default",
    KIND_TEST_THIS: "Test this",
    KIND_PROMPT_NOTE: "Note",
    KIND_FINISH_OR_CLOSE: "Finish or close",
}
#: What the desktop cannot do from a card yet.
_NOT_HERE = {
    KIND_TEST_THIS: "Preparing the test from this card is not built yet; use the Learning tab's Design step.",
    KIND_FINISH_OR_CLOSE: "Rate or close these in the Learning tab; one whose pictures are gone can only be closed.",
}
_MAX_REASONS = 6

Confirm = Callable[[str, str], bool]


class LoopPanes:
    """Adds two panes to ``notebook``. ``on_changed`` runs on the GUI thread after a favourite changed."""

    def __init__(
        self,
        notebook: ttk.Notebook,
        loop: LearningLoop,
        *,
        confirm: Confirm | None = None,
        on_changed: Callable[[], None] | None = None,
        starts: Callable[[Proposal], Sequence[str] | None] | None = None,
    ) -> None:
        self._notebook = notebook
        #: LEARNED-2: the proven start pictures of a test card, each as one line (``None``: this PC cannot look).
        self._starts = starts
        self._start_at: dict[str, int] = {}
        self._loop = loop
        self._confirm = confirm or (
            lambda title, text: bool(messagebox.askyesno(title, text, parent=notebook))
        )
        self._on_changed = on_changed
        self._view = LoopView()
        self._show_all = False
        self._busy = False
        #: The last read failed, so an empty pane says nothing about the evidence.
        self._failed = False
        self._results: queue.Queue[tuple[LoopView | None, str, bool]] = queue.Queue()
        self._poll_id: str | None = None
        self.status_var = tk.StringVar(master=notebook, value="")
        self._build_suggestions()
        self._build_journal()
        notebook.bind("<Destroy>", self._on_destroy, add="+")

    # -- widgets ------------------------------------------------------------------------------------------------

    def _pane(self, title: str) -> tuple[ttk.Frame, ttk.Treeview, ttk.Frame, tk.StringVar]:
        frame = ttk.Frame(self._notebook, padding=8)
        self._notebook.add(frame, text=title)
        ttk.Label(frame, textvariable=self.status_var, wraplength=1040, justify="left").pack(
            side="top", anchor="w", fill="x"
        )
        buttons = ttk.Frame(frame)
        buttons.pack(side="bottom", fill="x", pady=(6, 0))
        detail = tk.StringVar(master=frame, value="")
        ttk.Label(frame, textvariable=detail, wraplength=1040, justify="left").pack(
            side="bottom", anchor="w", fill="x", pady=(6, 0)
        )
        tree = ttk.Treeview(frame, show="tree", height=6, selectmode="browse")
        tree.pack(side="top", fill="both", expand=True, pady=(4, 0))
        return frame, tree, buttons, detail

    def _build_suggestions(self) -> None:
        _frame, self.suggestions, buttons, self.suggestion_detail_var = self._pane("Suggestions")
        self.accept_button = ttk.Button(buttons, text="Accept", command=self.accept_selected)
        self.accept_button.pack(side="left")
        self.not_now_button = ttk.Button(
            buttons, text="Not now", command=lambda: self.dismiss_selected(NOT_NOW)
        )
        self.not_now_button.pack(side="left", padx=(6, 0))
        self.never_button = ttk.Button(
            buttons, text="Never", command=lambda: self.dismiss_selected(NEVER)
        )
        self.never_button.pack(side="left", padx=(6, 0))
        self.another_button = ttk.Button(buttons, text="Pick another", command=self.pick_another)
        self.another_button.pack(side="left", padx=(6, 0))
        self.abandon_button = ttk.Button(
            buttons, text="Close as abandoned...", command=self.abandon_selected
        )
        self.abandon_button.pack(side="left", padx=(6, 0))
        self.more_button = ttk.Button(buttons, text="More", command=self._toggle_more)
        self.more_button.pack(side="right")
        self.suggestions.bind("<<TreeviewSelect>>", lambda _event: self.suggestion_chosen())

    def _build_journal(self) -> None:
        _frame, self.journal, buttons, self.journal_detail_var = self._pane("What changed")
        self.undo_button = ttk.Button(buttons, text="Undo", command=self.undo_selected)
        self.undo_button.pack(side="left")
        self.journal.bind("<<TreeviewSelect>>", lambda _event: self.entry_chosen())

    # -- worker -------------------------------------------------------------------------------------------------

    def reload(self) -> None:
        self._run(None, "Reading your evidence...")

    def _run(self, act: Callable[[], str] | None, busy: str) -> None:
        if self._busy:
            return
        self._busy = True
        self.status_var.set(busy)
        self._enable()
        self._loop.capture()
        loop, results = self._loop, self._results

        def work() -> None:
            message, changed = "", False
            try:
                if act is not None:
                    message = act()
                    changed = True
            except (DecisionRefused, DecisionNotRecorded) as exc:
                message = str(exc)
            except Exception as exc:  # noqa: BLE001 - shown in the window
                log.warning("A Learning proposal action failed", exc_info=True)
                message = f"It failed ({type(exc).__name__}); check What changed. See the log."
            try:
                results.put((loop.load(), message, changed))
            except Exception as exc:  # noqa: BLE001 - shown in the window
                log.warning("The Learning suggestions could not be read", exc_info=True)
                failed = f"Suggestions could not be read ({type(exc).__name__}). See the log."
                results.put((None, f"{message} {failed}".strip(), changed))

        get_thread_registry().spawn(
            target=work, name="learning-loop", purpose="read or record Learning proposals"
        )
        self._poll_id = self._notebook.after(75, self._poll)

    def _poll(self) -> None:
        self._poll_id = None
        try:
            view, message, changed = self._results.get_nowait()
        except queue.Empty:
            self._poll_id = self._notebook.after(75, self._poll)
            return
        self._busy = False
        if changed and self._on_changed is not None:
            self._on_changed()
        self._failed = view is None
        self.show(view or LoopView(), message)

    def _on_destroy(self, event: Any) -> None:
        if event.widget is self._notebook and self._poll_id is not None:
            self._notebook.after_cancel(self._poll_id)
            self._poll_id = None

    @property
    def busy(self) -> bool:
        return self._busy

    # -- showing ------------------------------------------------------------------------------------------------

    def show(self, view: LoopView, message: str = "") -> None:
        self._view = view
        notes = [message] if message else []
        notes.extend(view.problems[:2])
        if view.hidden:
            notes.append(f"{view.hidden} card(s) you put aside are hidden.")
        self.status_var.set(" ".join(notes))
        self._show_proposals()
        self.journal.delete(*self.journal.get_children())
        for index, entry in enumerate(view.journal):
            self.journal.insert("", "end", iid=str(index), text=entry.headline)
        if view.journal:
            self.journal.selection_set("0")
        self.entry_chosen()

    def _show_proposals(self) -> None:
        proposals = self._view.proposals
        shown = proposals if self._show_all else proposals[:CARD_LIMIT]
        self.suggestions.delete(*self.suggestions.get_children())
        for index, proposal in enumerate(shown):
            self.suggestions.insert(
                "",
                "end",
                iid=str(index),
                text=f"{KIND_LABELS.get(proposal.kind, proposal.kind)}: {proposal.title}",
            )
        rest = len(proposals) - CARD_LIMIT
        self.more_button.configure(
            text="Fewer" if self._show_all else f"More ({max(rest, 0)})",
            state="normal" if rest > 0 else "disabled",
        )
        if shown:
            self.suggestions.selection_set("0")
        self.suggestion_chosen()

    def _toggle_more(self) -> None:
        self._show_all = not self._show_all
        self._show_proposals()

    def selected_proposal(self) -> Proposal | None:
        chosen = self.suggestions.selection()
        return self._view.proposals[int(chosen[0])] if chosen else None

    def selected_entry(self) -> JournalEntry | None:
        chosen = self.journal.selection()
        return self._view.journal[int(chosen[0])] if chosen else None

    def suggestion_chosen(self) -> None:
        proposal = self.selected_proposal()
        if proposal is None:
            quiet = self._busy or self._failed
            self.suggestion_detail_var.set("" if quiet else "No suggestions right now.")
        else:
            reasons = list(proposal.reasons[:_MAX_REASONS])
            if len(proposal.reasons) > _MAX_REASONS:
                reasons.append(f"and {len(proposal.reasons) - _MAX_REASONS} more.")
            lines = [
                *reasons,
                f"Accepting: {proposal.changes}",
                f"Evidence: {proposal.evidence_class}. {proposal.limitation}",
            ]
            if proposal.kind == KIND_MAKE_DEFAULT:
                lines.append(SCOPE_TEXT)
            lines.extend(self._start_lines(proposal))
            if proposal.kind in _NOT_HERE:
                lines.append(_NOT_HERE[proposal.kind])
            self.suggestion_detail_var.set("\n".join(lines))
        self._enable()

    def _start_lines(self, proposal: Proposal) -> list[str]:
        """LEARNED-2: the picture the PC would start this test from, or plainly that it has none."""

        if proposal.kind != KIND_TEST_THIS or self._starts is None:
            return []
        found = self._starts(proposal)
        if found is None:
            return []
        if not found:
            return [
                "The PC has no finished picture made with this model that it can start a test from "
                "(its file may be gone, moved or not in the phone library)."
            ]
        at = self._start_at.get(proposal.proposal_id, 0) % len(found)
        return [f"Start picture {at + 1} of {len(found)}: {found[at]}"]

    def pick_another(self) -> None:
        proposal = self.selected_proposal()
        if proposal is None or self._starts is None:
            return
        self._start_at[proposal.proposal_id] = self._start_at.get(proposal.proposal_id, 0) + 1
        self.suggestion_chosen()

    def entry_chosen(self) -> None:
        entry = self.selected_entry()
        if entry is None:
            quiet = self._busy or self._failed
            self.journal_detail_var.set("" if quiet else "No recipe has been changed yet.")
        else:
            lines = [entry.because, entry.keep.text if entry.keep else ""]
            if entry.keep:
                lines.append(SCOPE_TEXT)
            self.journal_detail_var.set("\n".join(line for line in lines if line))
        self._enable()

    def _enable(self) -> None:
        proposal = None if self._busy else self.selected_proposal()
        entry = None if self._busy else self.selected_entry()

        def state(allowed: bool) -> str:
            return "normal" if allowed else "disabled"

        self.accept_button.configure(
            text="Noted" if proposal and proposal.kind == KIND_PROMPT_NOTE else "Accept",
            state=state(proposal is not None and proposal.kind not in _NOT_HERE),
        )
        many = bool(
            proposal
            and proposal.kind == KIND_TEST_THIS
            and self._starts is not None
            and len(self._starts(proposal) or ()) > 1
        )
        self.another_button.configure(state=state(many))
        self.abandon_button.configure(
            state=state(proposal is not None and proposal.kind == KIND_FINISH_OR_CLOSE)
        )
        self.not_now_button.configure(state=state(proposal is not None))
        self.never_button.configure(state=state(proposal is not None))
        self.undo_button.configure(state=state(bool(entry and entry.undoable)))

    # -- acts ---------------------------------------------------------------------------------------------------

    def accept_selected(self) -> None:
        proposal = self.selected_proposal()
        if proposal is None or self._busy or proposal.kind in _NOT_HERE:
            return
        if proposal.kind == KIND_MAKE_DEFAULT and not self._confirm(
            "Change this model's recipe?",
            f"{proposal.title}\n\n{proposal.changes}\n\n{SCOPE_TEXT}\n\nYou can undo it under What changed.",
        ):
            return
        loop = self._loop
        self._run(lambda: loop.accept(proposal), "Recording your choice...")

    def abandon_selected(self) -> None:
        """LEARNED-1: close the card's never-finished experiments as abandoned (the phone's act, same rules)."""

        proposal = self.selected_proposal()
        if proposal is None or self._busy or proposal.kind != KIND_FINISH_OR_CLOSE:
            return
        loop = self._loop
        stuck = loop.stuck_experiments(proposal)
        if not stuck:
            self.suggestion_detail_var.set("None of these experiments is unfinished without a job.")
            return
        names = "\n".join(f"- {name}" for _identity, name in stuck[:8])
        more = f"\nand {len(stuck) - 8} more" if len(stuck) > 8 else ""
        if not self._confirm(
            "Close as abandoned?",
            f"{len(stuck)} experiment(s) never finished and have no job left:\n{names}{more}\n\n"
            "Each is closed as abandoned and recorded as a decision. No picture, rating or job is "
            "changed; Reopen in the Experiment Library undoes it.",
        ):
            return
        self._run(lambda: loop.abandon_stuck(proposal), "Closing...")

    def dismiss_selected(self, decision: str) -> None:
        proposal = self.selected_proposal()
        if proposal is None or self._busy:
            return
        if decision == NEVER and not self._confirm(
            "Never suggest this again?",
            f"{proposal.title}\n\nThis card will not be offered again for this model and factor.",
        ):
            return
        loop = self._loop
        self._run(lambda: loop.dismiss(proposal, decision), "Recording your choice...")

    def undo_selected(self) -> None:
        entry = self.selected_entry()
        if entry is None or self._busy or not entry.undoable:
            return
        if not self._confirm(
            "Undo this change?",
            f"Put back the favourite {entry.model} had before the change of {local_date(entry.timestamp)}?",
        ):
            return
        loop = self._loop
        self._run(lambda: loop.undo(entry.decision_id), "Undoing...")
