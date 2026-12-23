"""MODEL-PAGE part 2: the catalog shows one page per model, and every former button is still there."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from src.gui.views import model_evidence_window as module
from src.gui.views.model_evidence_window import ModelEvidenceWindow
from src.gui_v2.model_page_view import FAILS, NEXT, WORTH
from src.learning import model_facts as mf
from tests.gui_v2.test_model_evidence_catalog_900 import census_row, make_owner, pump

SHA = "a" * 64
FORMER_BUTTONS = {
    "Scan & Verify Library",
    "Verify Selected",
    "Civitai Lookup…",
    "Cancel",
    "Refresh",
    "More…",
    "Experiment Library",
    "What Should I Test Next?",
    "Compatibility Probe…",
    "Review Probe Result…",
    "Raw Evidence (JSON)",
}


class Reader:
    """Stands in for ``ModelFactsReader``; waits for ``gate`` as the first real read does."""

    def __init__(self, report=None, *, wait=False):
        self.report, self.gate = report or mf.ModelFactsReport(), threading.Event()
        self.reads, self.cancelled = [], threading.Event()
        if not wait:
            self.gate.set()

    def read(self, *, cancelled, refresh=False):
        self.reads.append(refresh)
        while not self.gate.wait(0.01):
            if cancelled():
                self.cancelled.set()
                raise InterruptedError
        if isinstance(self.report, Exception):
            raise self.report
        return self.report


def report():
    rate = mf.Fact(mf.KeepRate(3, 1, 0, True), mf.SOURCE_DECISIONS, "2026-12-01")
    return mf.ModelFactsReport(
        (mf.ModelRecord("test", "test", sha256=SHA, keep_rate=mf.Answer((rate,))),)
    )


def open_window(tk_root, reader, **attrs):
    window = ModelEvidenceWindow(make_owner(tk_root, _model_facts_reader=reader, **attrs))
    window.census = {"assets": [census_row(sha256=SHA), census_row("models/b.safetensors")]}
    window._render_assets()
    return window


def select(tk_root, window, index=0):
    window.tree.selection_set(window.tree.get_children()[index])
    tk_root.update()


def buttons(widget):
    found = {}
    for child in widget.winfo_children():
        if child.winfo_class() in ("TButton", "TMenubutton"):
            found[str(child.cget("text"))] = child
        found.update(buttons(child))
    return found


def test_selecting_a_model_shows_its_page(tk_root):
    window = open_window(tk_root, Reader(report()))
    pump(tk_root, lambda: window.page_host.facts is not None)
    select(tk_root, window)
    assert "3 of 4 kept" in window.page.blocks[WORTH].text.get()
    assert "not known" in window.page.blocks[FAILS].text.get()
    select(tk_root, window, 1)
    assert "Nothing is recorded about this file yet" in window.page.shown_text()
    assert not window.page.blocks[WORTH].winfo_manager()
    window._close()


def test_every_former_button_is_reachable_and_the_strict_ones_sit_behind_advanced(tk_root):
    window = open_window(tk_root, Reader())
    tk_root.update()
    plain = {text for text, button in buttons(window).items() if button.winfo_ismapped()}
    strict = {"Civitai Lookup…", "Compatibility Probe…", "Raw Evidence (JSON)"}
    assert not strict & plain
    assert not any(text.startswith("Proposed Experiments") for text in plain)
    assert "identity" not in window.tree.cget("displaycolumns")

    window.advanced.toggle.invoke()
    tk_root.update()
    shown = {text for text, button in buttons(window).items() if button.winfo_manager()}
    assert FORMER_BUTTONS <= shown
    assert any(text.startswith("Proposed Experiments") for text in shown)
    assert window.advanced.winfo_ismapped() and window.details.winfo_manager()
    assert "#all" in str(window.tree.cget("displaycolumns"))

    window.advanced.toggle.invoke()
    tk_root.update()
    assert not window.advanced.winfo_ismapped()
    window._close()


def test_output_that_was_asked_for_opens_advanced(tk_root):
    window = open_window(tk_root, Reader())
    window._show({"raw": 1})
    assert window.advanced.opened and '"raw": 1' in window.details.get("1.0", "end")
    window._close()


def test_the_window_works_while_the_facts_are_read(tk_root):
    reader = Reader(report(), wait=True)
    started = time.monotonic()
    window = open_window(tk_root, reader)
    pump(tk_root, lambda: bool(reader.reads))
    select(tk_root, window)
    assert time.monotonic() - started < 4  # the reader has not answered, and nothing waited for it
    assert "first time can take a while" in window.page.note.get()
    assert not window._busy  # the tools are usable
    reader.gate.set()
    pump(tk_root, lambda: "3 of 4 kept" in window.page.shown_text())
    window._close()


def test_closing_cancels_the_read(tk_root):
    reader = Reader(wait=True)
    window = open_window(tk_root, reader)
    pump(tk_root, lambda: bool(reader.reads))
    window._close()
    assert reader.cancelled.wait(3)


def test_facts_that_cannot_be_read_leave_the_window_usable(tk_root):
    window = open_window(tk_root, Reader(RuntimeError("private detail")))
    pump(tk_root, lambda: "could not be read" in window.page_host.note)
    select(tk_root, window)
    shown = window.page.shown_text()
    assert "The facts could not be read" in shown and "private detail" not in shown
    window._close()


def test_refresh_reads_everything_again(tk_root):
    reader = Reader(report())
    window = open_window(tk_root, reader)
    pump(tk_root, lambda: reader.reads == [False])
    window._reload()
    pump(tk_root, lambda: reader.reads == [False, True])
    window._close()


@pytest.fixture
def next_window(tk_root, monkeypatch):
    seen = SimpleNamespace(contexts=[], opened=[], view=None)
    monkeypatch.setattr(module, "capture_services", lambda _owner: "services")
    monkeypatch.setattr(
        module, "assess_model", lambda context, services: seen.contexts.append(context) or "report"
    )
    monkeypatch.setattr(
        module,
        "build_view",
        lambda _report: SimpleNamespace(
            primary=SimpleNamespace(
                title="Compare steps",
                purpose="Find the best step count.",
                ready=True,
                button="Open",
                blockers=(),
                reasons=(),
            ),
            status="Ready.",
        ),
    )
    window = open_window(tk_root, Reader(report()))
    window._context = lambda inputs: inputs
    yield window, seen
    window._close()


def test_block_five_shows_the_first_answer_without_opening_it(tk_root, next_window):
    window, seen = next_window
    select(tk_root, window)
    window._find_next_answer(("row", "resolver"))
    assert "Looking at the saved evidence" in window.page.blocks[NEXT].text.get()
    pump(tk_root, lambda: "Compare steps" in window.page.blocks[NEXT].text.get())
    assert window._next_dialog is None and not window._busy
    assert seen.contexts[0][0] == "row" and seen.contexts[0][1] != "resolver"  # its own registry


def test_an_answer_for_another_model_is_dropped(tk_root, next_window):
    window, _seen = next_window
    select(tk_root, window)
    window._find_next_answer(("row", "resolver"))
    select(tk_root, window, 1)
    deadline = time.monotonic() + 0.5
    while time.monotonic() < deadline:
        tk_root.update()
        time.sleep(0.01)
    assert "Compare steps" not in window.page.shown_text()


def test_the_page_button_is_the_existing_entry(tk_root, next_window):
    window, seen = next_window
    assert window.next_button is window.page.next_button
    select(tk_root, window)
    window.next_button.configure(state="normal")
    window._capture_planning_inputs = lambda: seen.opened.append("asked") or ("row", "resolver")
    window._work = lambda action, show, **_kw: seen.opened.append(show)
    window.next_button.invoke()
    assert seen.opened[0] == "asked" and len(seen.opened) == 2


def test_the_bottom_bar_stays_in_the_window_when_advanced_is_open(tk_root):
    window = open_window(tk_root, Reader(report()))
    window.geometry("1000x600")
    window.advanced.show(True)
    tk_root.update()
    for button in (window.advanced.toggle, window.review_button):
        bottom = button.winfo_rooty() + button.winfo_height()
        assert button.winfo_ismapped()
        assert bottom <= window.winfo_rooty() + window.winfo_height()
    window._close()
