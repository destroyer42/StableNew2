"""PC-QUEUE-STATUS: the queue status chip's words (no Tk) and a light widget test (no main window)."""

from __future__ import annotations

import tkinter as tk
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from src.gui.view_contracts.job_summary_contract import estimate_queue
from src.gui.view_contracts.queue_chip_contract import (
    TIME_UNKNOWN,
    build_queue_chip,
    format_elapsed,
    format_remaining,
)
from src.gui.widgets.queue_status_chip_v2 import QueueStatusChip


class _Stats:
    def __init__(self, seconds: float | None) -> None:
        self.seconds = seconds

    def estimate_for_facts(self, facts: object) -> tuple[float, bool] | None:
        return None if self.seconds is None else (self.seconds, False)


def _job(job_id: str = "j", status: str = "queued") -> SimpleNamespace:
    return SimpleNamespace(job_id=job_id, status=status, stage_chain_labels=["txt2img"])


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(None, ""), (-1, ""), (0, "0:00"), (96, "1:36"), (3599, "59:59"), (3661, "1:01:01")],
)
def test_elapsed(seconds, text):
    assert format_elapsed(seconds) == text


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (10, "under 1 min"),
        (60, "about 1 min"),
        (5760, "about 1 h 36 min"),
        (7200, "about 2 h"),
        (26 * 3600, "about 1 d 2 h"),
        (48 * 3600, "about 2 d"),
    ],
)
def test_remaining(seconds, text):
    assert format_remaining(seconds) == text


def test_running_with_estimate():
    view = build_queue_chip(
        is_paused=False, running=True, elapsed=96, queued_count=121, remaining=5760
    )
    assert (view.line1, view.line2) == ("Running · 1:36", "121 left · about 1 h 36 min")
    assert view.severity == "running"


def test_single_item_and_no_estimate():
    view = build_queue_chip(
        is_paused=False, running=False, elapsed=None, queued_count=1, remaining=None
    )
    assert (view.line1, view.line2) == ("Waiting", f"1 left · {TIME_UNKNOWN}")


def test_paused_idle_held_and_rough():
    paused = build_queue_chip(
        is_paused=True, running=False, elapsed=None, queued_count=3, remaining=180
    )
    assert (paused.line1, paused.line2) == ("Paused", "3 left · about 3 min")
    idle = build_queue_chip(
        is_paused=False, running=False, elapsed=None, queued_count=0, remaining=None
    )
    assert (idle.line1, idle.line2) == ("Idle", "nothing queued")
    held = build_queue_chip(
        is_paused=False,
        running=False,
        elapsed=None,
        queued_count=2,
        remaining=120,
        complete=False,
        dispatch_hold="GPU quarantined",
    )
    assert held.line1 == "Held" and held.tooltip == "GPU quarantined"
    assert held.line2 == "2 left · about 2 min (rough)"


def test_last_job_running():
    view = build_queue_chip(is_paused=False, running=True, elapsed=5, queued_count=0, remaining=30)
    assert view.line2 == "last job · under 1 min"


def test_estimate_needs_history_and_never_invents_a_default():
    # no history, no stats, or unreadable stats: no number (the old default stage times are gone)
    assert estimate_queue(_Stats(None), [_job()]).seconds is None
    assert estimate_queue(None, [_job()]).seconds is None
    total = estimate_queue(_Stats(100), [_job(), _job()], _job(status="running"), 40)
    assert (total.seconds, total.rough) == (260.0, False)
    assert estimate_queue(_Stats(100), [_job()]).seconds == 100.0
    only_unknown = estimate_queue(_Stats(None), [_job(), _job()], _job(status="running"))
    assert only_unknown.seconds is None and only_unknown.unknown_jobs == 3


@pytest.fixture
def root():
    try:
        window = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    window.withdraw()
    yield window
    window.destroy()


def test_widget_text_clock_and_click(root):
    clicks: list[int] = []
    running = _job("a", "running")
    running.started_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=96)
    state = SimpleNamespace(
        running_job=running,
        queue_jobs=[_job("a", "running"), _job("b"), _job("c")],
        is_queue_paused=False,
        queue_status="running",
        queue_dispatch_hold="",
    )
    chip = QueueStatusChip(
        root,
        app_state=state,
        stats_provider=lambda: _Stats(60),
        on_click=lambda: clicks.append(1),
    )
    chip.refresh()
    # the job's real start, not the moment the chip first saw it
    assert chip.line1.cget("text") in {"Running · 1:36", "Running · 1:37"}
    assert chip.line2.cget("text") == "2 left · about 2 min"
    running.started_at = None  # start unknown: no invented elapsed time
    chip.refresh()
    assert chip.line1.cget("text") == "Running"
    state.running_job = None
    state.queue_jobs = []
    state.queue_status = "idle"
    chip.refresh()
    assert (chip.line1.cget("text"), chip.line2.cget("text")) == ("Idle", "nothing queued")
    assert all(w.bind("<Button-1>") for w in (chip, chip.line1, chip.line2))
    chip._clicked()
    assert clicks == [1]
    chip.start()
    chip.stop()
    chip.destroy()


def test_chip_never_hides_navigation(root):
    from tkinter import ttk

    bar = ttk.Frame(root, width=400, height=30)
    bar.pack()
    wide = ttk.Frame(bar, width=380, height=20)
    wide.pack(side=tk.LEFT)
    chip = QueueStatusChip(bar, app_state=SimpleNamespace(), stats_provider=None)
    root.update()
    chip.fit_in_bar()
    assert not chip.winfo_manager()  # no room beside the buttons: the chip stays out of the way
    bar.configure(width=900)
    bar.pack_propagate(False)
    root.geometry("1000x100")
    bar.pack(fill=tk.X)
    root.deiconify()
    root.update()
    chip.fit_in_bar()
    assert chip.winfo_manager() == "pack"
    root.withdraw()
