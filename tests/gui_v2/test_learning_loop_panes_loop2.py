"""LEARN-LOOP LOOP-2: the Suggestions and What changed panes, on real Tk with an injected confirmation."""

from __future__ import annotations

import time
from pathlib import Path
from tkinter import ttk
from types import SimpleNamespace

import pytest

from src.generation_profiles.service import GenerationProfileService
from src.gui.controllers.learning_loop_loader import LoopView
from src.gui.views.keep_rates_window import KeepRatesWindow, open_keep_rates
from src.learning import learning_digest as ld
from src.learning import learning_journal as journal
from src.learning import proposal_decisions as acts
from src.learning.decision_rates import Counts, build_report
from src.learning.learning_record import LearningRecordWriter


def _card(kind: str, number: int = 1) -> ld.Proposal:
    return ld.Proposal(
        proposal_id=f"prp-{number}",
        kind=kind,
        title=f"Card {number}",
        reasons=("twelve ratings",),
        changes="Makes it the recipe.",
        fingerprint="f",
        evidence_class=ld.CLASS_CONTROLLED,
        limitation="Tested prompts only.",
        model="Alpha",
    )


def _entry(undoable: bool = True) -> journal.JournalEntry:
    return journal.JournalEntry(
        "d1",
        "2026-11-30T10:00:00",
        "Alpha",
        "On 2026-11-30, Alpha's recipe became Learned steps=40.",
        "Because of a controlled finding.",
        journal.KeepSince(Counts(kept=3), Counts()),
        undoable,
    )


class Loop:
    """What the panes call, recorded."""

    def __init__(self, view: LoopView) -> None:
        self.view = view
        self.acts: list[tuple[str, str]] = []
        self.failure: Exception | None = None
        self.load_failure: Exception | None = None

    def capture(self) -> None:
        pass

    def load(self) -> LoopView:
        if self.load_failure:
            raise self.load_failure
        return self.view

    def _act(self, name: str, what: str) -> str:
        self.acts.append((name, what))
        if self.failure:
            raise self.failure
        return f"{name} done."

    def accept(self, proposal: ld.Proposal) -> str:
        return self._act("accept", proposal.proposal_id)

    def dismiss(self, proposal: ld.Proposal, decision: str) -> str:
        return self._act(decision, proposal.proposal_id)

    def undo(self, decision_id: str) -> str:
        return self._act("undo", decision_id)


def _wait(window, done=None) -> None:
    deadline = time.monotonic() + 10
    while window.loop_panes.busy or (done and not done()):
        assert time.monotonic() < deadline, window.loop_panes.status_var.get()
        window.update()
        time.sleep(0.01)


def _window(tk_root, loop: Loop, *, answer: bool = True, changed: list | None = None, starts=None):
    asked: list[str] = []

    def confirm(title: str, text: str) -> bool:
        asked.append(f"{title}\n{text}")
        return answer

    window = KeepRatesWindow(
        tk_root,
        lambda: build_report([], {}),
        loop=loop,  # type: ignore[arg-type]
        confirm=confirm,
        on_changed=lambda: changed.append(True) if changed is not None else None,
        starts=starts,
    )
    _wait(window)
    return window, asked


def test_the_window_has_the_two_panes_and_shows_three_cards_then_more(tk_root) -> None:
    cards = tuple(_card(ld.KIND_MAKE_DEFAULT, n) for n in range(1, 6))
    window, _asked = _window(tk_root, Loop(LoopView(cards, 2, (_entry(),))))
    panes = window.loop_panes

    tabs = [window.notebook.tab(tab, "text") for tab in window.notebook.tabs()]
    assert tabs == ["What you keep", "Suggestions", "What changed"]
    assert len(panes.suggestions.get_children()) == 3
    assert panes.more_button.cget("text") == "More (2)"
    assert "2 card(s) you put aside" in panes.status_var.get()
    detail = panes.suggestion_detail_var.get()
    assert (
        "Accepting: Makes it the recipe." in detail and "Phone pack runs do not read it" in detail
    )
    assert "not enough yet" in panes.journal_detail_var.get()

    panes.more_button.invoke()
    assert len(panes.suggestions.get_children()) == 5
    window.destroy()


def test_accept_and_undo_need_the_confirmation(tk_root) -> None:
    loop = Loop(LoopView((_card(ld.KIND_MAKE_DEFAULT),), journal=(_entry(),)))
    window, asked = _window(tk_root, loop, answer=False)

    window.loop_panes.accept_selected()
    window.loop_panes.undo_selected()

    assert loop.acts == [] and len(asked) == 2
    assert "Phone pack runs do not read it" in asked[0] and "undo it" in asked[0]
    window.destroy()


def test_a_confirmed_accept_and_undo_run_and_refresh_the_model_picker(tk_root) -> None:
    loop = Loop(LoopView((_card(ld.KIND_MAKE_DEFAULT),), journal=(_entry(),)))
    changed: list[bool] = []
    window, _asked = _window(tk_root, loop, changed=changed)

    window.loop_panes.accept_button.invoke()
    _wait(window)
    assert "accept done." in window.loop_panes.status_var.get()
    window.loop_panes.undo_button.invoke()
    _wait(window)

    assert loop.acts == [("accept", "prp-1"), ("undo", "d1")]
    assert len(changed) == 2
    window.destroy()


def test_a_failed_record_is_shown_and_not_reported_as_accepted(tk_root) -> None:
    loop = Loop(LoopView((_card(ld.KIND_MAKE_DEFAULT),)))
    loop.failure = acts.DecisionNotRecorded("Not accepted: the decision could not be written.")
    changed: list[bool] = []
    window, _asked = _window(tk_root, loop, changed=changed)

    window.loop_panes.accept_selected()
    _wait(window)

    assert window.loop_panes.status_var.get() == "Not accepted: the decision could not be written."
    assert changed == []
    window.destroy()


def test_notes_need_no_confirmation_and_tests_cannot_be_accepted_here(tk_root) -> None:
    loop = Loop(LoopView((_card(ld.KIND_PROMPT_NOTE, 1), _card(ld.KIND_TEST_THIS, 2))))
    window, asked = _window(tk_root, loop)
    panes = window.loop_panes

    assert panes.accept_button.cget("text") == "Noted"
    panes.accept_button.invoke()
    _wait(window)
    assert loop.acts == [("accept", "prp-1")] and asked == []

    panes.suggestions.selection_set("1")
    panes.suggestion_chosen()
    assert str(panes.accept_button.cget("state")) == "disabled"
    assert "not built yet" in panes.suggestion_detail_var.get()
    panes.not_now_button.invoke()
    _wait(window)
    panes.suggestions.selection_set("1")
    panes.never_button.invoke()
    _wait(window)

    assert loop.acts[1:] == [(acts.NOT_NOW, "prp-2"), (acts.NEVER, "prp-2")]
    assert len(asked) == 1  # only Never asks
    window.destroy()


def test_empty_and_unreadable_panes_say_so(tk_root) -> None:
    loop = Loop(LoopView())
    window, _asked = _window(tk_root, loop)
    panes = window.loop_panes
    assert panes.suggestion_detail_var.get() == "No suggestions right now."
    assert panes.journal_detail_var.get() == "No recipe has been changed yet."
    assert str(panes.undo_button.cget("state")) == "disabled"

    loop.load_failure = OSError("locked")
    window.reload()
    _wait(window)

    assert "could not be read (OSError)" in panes.status_var.get()
    assert panes.suggestion_detail_var.get() == "" and panes.journal_detail_var.get() == ""
    window.destroy()


def test_without_the_profile_service_the_window_is_the_report_alone(tk_root) -> None:
    window = KeepRatesWindow(tk_root, lambda: build_report([], {}))

    assert window.loop_panes is None and not hasattr(window, "notebook")
    window.destroy()


def test_the_learning_tab_wires_the_panes_to_the_apps_profile_service(
    tk_root, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.learning import learning_paths
    from src.review import review_lineage

    database = tmp_path / "jobs.sqlite3"
    monkeypatch.setattr(
        review_lineage, "repository_of", lambda _controller: SimpleNamespace(path=database)
    )
    monkeypatch.setattr(
        learning_paths,
        "get_learning_experiments_root",
        lambda **_kwargs: tmp_path / "experiments",
    )
    owner = ttk.Frame(tk_root)
    owner.learning_record_writer = LearningRecordWriter(tmp_path / "learning_records.jsonl")
    owner.app_controller = SimpleNamespace(
        generation_profiles=SimpleNamespace(
            service=GenerationProfileService(), catalogs=dict, notify_changed=lambda: None
        )
    )

    window = open_keep_rates(owner)
    _wait(window, lambda: "images decided" in window.summary_var.get())

    assert window.loop_panes.suggestion_detail_var.get() == "No suggestions right now."
    assert list(tmp_path.glob("*.jsonl")) == []  # reading writes nothing
    window.destroy()
    owner.destroy()


def test_a_test_card_shows_the_pcs_start_picture_and_pick_another_cycles(tk_root) -> None:
    lines = ["job-new.png, 18 Dec", "job-old.png, 17 Dec"]
    window, _asked = _window(
        tk_root, Loop(LoopView((_card(ld.KIND_TEST_THIS, 1),))), starts=lambda _card: lines
    )
    panes = window.loop_panes
    panes.suggestions.selection_set("0")
    panes.suggestion_chosen()

    assert "Start picture 1 of 2: job-new.png, 18 Dec" in panes.suggestion_detail_var.get()
    assert str(panes.another_button.cget("state")) == "normal"
    panes.another_button.invoke()
    assert "Start picture 2 of 2: job-old.png, 17 Dec" in panes.suggestion_detail_var.get()
    panes.another_button.invoke()
    assert "Start picture 1 of 2" in panes.suggestion_detail_var.get()
    window.destroy()


def test_a_test_card_with_no_proven_picture_says_so_plainly(tk_root) -> None:
    window, _asked = _window(
        tk_root, Loop(LoopView((_card(ld.KIND_TEST_THIS, 1),))), starts=lambda _card: []
    )
    panes = window.loop_panes
    panes.suggestions.selection_set("0")
    panes.suggestion_chosen()

    assert "no finished picture made with this model" in panes.suggestion_detail_var.get()
    assert str(panes.another_button.cget("state")) == "disabled"
    window.destroy()
