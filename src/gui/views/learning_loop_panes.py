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
    CHANNEL_DESKTOP,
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
#: LEARNED-3/4: what the one main button does for each kind of card, and what Not now and Never do.
_BUTTON = {
    KIND_MAKE_DEFAULT: "Accept",
    KIND_PROMPT_NOTE: "Got it",
    KIND_TEST_THIS: "Test it",
    KIND_FINISH_OR_CLOSE: "Close finished...",
}
_ASIDE = (
    "Not now hides this card until its evidence changes; Never hides it for this model and factor. "
    "Restore hidden shows both again."
)
_ASIDE_FINISH = "Not now hides this card until its evidence changes; Restore hidden shows it again. There is no Never here."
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
        tester: Any = None,
    ) -> None:
        self._notebook = notebook
        #: LEARNED-2: the proven start pictures of a test card, each as one line (``None``: this PC cannot look).
        self._starts = starts
        self._start_at: dict[str, int] = {}
        #: LEARNED-3: the PC's Test it (``prepare`` then ``admit``); ``None``: this PC cannot start a test.
        self._tester = tester
        self._pending: Any = None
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
        self.restore_button = ttk.Button(
            buttons, text="Restore hidden", command=self.restore_hidden
        )
        self.restore_button.pack(side="left", padx=(6, 0))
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
        if self._pending is not None:
            self._confirm_pending()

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
            notes.append(
                f"{view.hidden} card(s) you put aside are hidden; Restore hidden shows them."
            )
        if view.testing:
            notes.append(
                f"{view.testing} test card(s) wait for their test (rate it under To rate)."
            )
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
                f"{_BUTTON.get(proposal.kind, 'Accept')}: {proposal.changes}",
                f"Evidence: {proposal.evidence_class}. {proposal.limitation}",
            ]
            if proposal.kind == KIND_MAKE_DEFAULT:
                lines.append(SCOPE_TEXT)
            lines.extend(self._start_lines(proposal))
            lines.append(_ASIDE_FINISH if proposal.kind == KIND_FINISH_OR_CLOSE else _ASIDE)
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

        kind = proposal.kind if proposal else ""
        can_test = (
            proposal is not None
            and self._tester is not None
            and self._starts is not None
            and bool(self._starts(proposal))
        )
        allowed = {
            KIND_MAKE_DEFAULT: True,
            KIND_PROMPT_NOTE: True,
            KIND_TEST_THIS: can_test,
            KIND_FINISH_OR_CLOSE: proposal is not None and bool(self._finished(proposal)),
        }
        self.accept_button.configure(
            text=_BUTTON.get(kind, "Accept"),
            state=state(proposal is not None and allowed.get(kind, False)),
        )
        self.restore_button.configure(state=state(not self._busy and self._view.hidden > 0))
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
        self.never_button.configure(
            state=state(proposal is not None and proposal.kind != KIND_FINISH_OR_CLOSE)
        )
        self.undo_button.configure(state=state(bool(entry and entry.undoable)))

    # -- acts ---------------------------------------------------------------------------------------------------

    def _finished(self, proposal: Proposal) -> list[tuple[str, str]]:
        """``(id, name)`` of the card's finished experiments that can be closed here."""

        finished = getattr(self._loop, "finished_experiments", None)
        return list(finished(proposal)) if callable(finished) else []

    def accept_selected(self) -> None:
        proposal = self.selected_proposal()
        if proposal is None or self._busy:
            return
        loop = self._loop
        if proposal.kind == KIND_TEST_THIS:
            self._prepare_test(proposal)
            return
        if proposal.kind == KIND_FINISH_OR_CLOSE:
            self.close_finished_selected()
            return
        if proposal.kind == KIND_MAKE_DEFAULT and not self._confirm(
            "Change this model's recipe?",
            f"{proposal.title}\n\n{proposal.changes}\n\n{SCOPE_TEXT}\n\nYou can undo it under What changed.",
        ):
            return
        self._run(lambda: loop.accept(proposal), "Recording your choice...")

    # -- LEARNED-3: Test it, Close finished, Restore -----------------------------------------------------------------

    def _prepare_test(self, proposal: Proposal) -> None:
        tester = self._tester
        if tester is None:
            return
        loop = self._loop
        index = self._start_at.get(proposal.proposal_id, 0)

        def prepare() -> str:
            self._pending = tester.prepare(proposal, index, loop.planning_resources)
            return "Prepared. Nothing is queued until you confirm."

        self._run(prepare, "Preparing the test from the start picture...")

    def _confirm_pending(self) -> None:
        pending, self._pending = self._pending, None
        tester, loop = self._tester, self._loop
        if pending is None or tester is None:
            return
        if not self._confirm("Queue this test?", "\n".join(pending.lines)):
            self.status_var.set("Not queued. Pick another start picture or press Test it again.")
            return

        def queue_it() -> str:
            return str(
                tester.admit(
                    pending,
                    lambda proposal, experiment, receipt: loop.record_test(
                        proposal, experiment, receipt=receipt, channel=CHANNEL_DESKTOP
                    ),
                )
            )

        self._run(queue_it, "Queueing the test...")

    def close_finished_selected(self) -> None:
        proposal = self.selected_proposal()
        if proposal is None or self._busy or proposal.kind != KIND_FINISH_OR_CLOSE:
            return
        loop = self._loop
        finished = self._finished(proposal)
        if not finished:
            self.suggestion_detail_var.set(
                "No experiment here is finished and ready to close. Rate the others in the Learning tab, or close "
                "the never-finished ones as abandoned."
            )
            return
        names = "\n".join(f"- {name}" for _identity, name in finished[:8])
        more = f"\nand {len(finished) - 8} more" if len(finished) > 8 else ""
        if not self._confirm(
            "Close finished experiments?",
            f"{len(finished)} finished experiment(s):\n{names}{more}\n\nEach is closed as it stands. No picture, "
            "rating or job is changed; Reopen in the Experiment Library undoes it.",
        ):
            return
        self._run(lambda: loop.close_finished(proposal), "Closing...")

    def restore_hidden(self) -> None:
        if self._busy or not self._view.hidden:
            return
        if not self._confirm(
            "Show the hidden cards?",
            f"{self._view.hidden} card(s) you put aside with Not now or Never are shown again. No setting changes.",
        ):
            return
        loop = self._loop
        self._run(lambda: loop.restore_hidden(), "Restoring...")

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
            f"{proposal.title}\n\nThis card will not be offered again for this model and factor, until you "
            "press Restore hidden. No setting changes.",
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
