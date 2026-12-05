"""LEARN-PAIR P1c: the Clip pairs pane opens on a worker with no records and with 10,000 pairs."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from src.gui.controllers.clip_pairs_loader import load_clip_pair_report
from src.gui.views.clip_pairs_pane import ClipPairsPane
from src.gui.views.keep_rates_window import KeepRatesWindow
from src.learning import clip_pair_tables as t
from src.learning.clip_pair_summary import ClipVerdicts
from src.learning.decision_rates import build_report
from tests.learning.test_clip_pair_tables_p1c import pair


def _wait(pane, done) -> None:
    deadline = time.monotonic() + 15
    while not done():
        assert time.monotonic() < deadline, pane.summary_var.get()
        pane.update()
        time.sleep(0.005)


def _texts(pane: ClipPairsPane) -> list[str]:
    out: list[str] = []

    def walk(items) -> None:
        for item in items:
            out.append(
                str(pane.tree.item(item)["text"])
                + " "
                + " ".join(map(str, pane.tree.item(item)["values"]))
            )
            walk(pane.tree.get_children(item))

    walk(pane.tree.get_children())
    return out


def test_the_pane_opens_with_no_records_and_says_so(tk_root) -> None:
    pane = ClipPairsPane(tk_root, t.ClipPairReport)
    pane.pack()
    pane.reload()
    _wait(pane, lambda: pane.loaded)
    assert "No finished clips" in pane.summary_var.get()
    assert any("No clips with a verified picture" in text for text in _texts(pane))
    pane.destroy()


def test_the_loader_returns_an_empty_report_without_a_repository(tmp_path: Path) -> None:
    report = load_clip_pair_report(tmp_path / "r.jsonl", tmp_path / "missing.sqlite3", tmp_path)
    assert report.clips == 0
    assert not list(tmp_path.iterdir())  # reading created nothing


def test_loading_a_real_repository_writes_nothing(tmp_path: Path) -> None:
    from tests.learning.test_clip_pair_report_p1a import evidence, make_database
    from tests.learning.test_clip_pairs_p1a import clip_job

    database, records = tmp_path / "jobs.sqlite3", tmp_path / "records.jsonl"
    make_database(
        database,
        [("c1", "completed", "video_workflow", "video_workflow", clip_job(picture="output/x.png"))],
    )
    evidence(records, [{"metadata": {"record_kind": "other"}}])
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    report = load_clip_pair_report(records, database, tmp_path)
    assert report.clips == 1 and report.unjoined == 1
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_ten_thousand_pairs_load_on_a_worker_and_tk_keeps_running(tk_root) -> None:
    pairs = [
        pair(n, picture=n % 3000, preset=("subtle", "gesture", "dance")[n % 3])
        for n in range(10_000)
    ]
    kept = frozenset(f"c{n}" for n in range(0, 10_000, 2))
    started, release = threading.Event(), threading.Event()
    loader_thread: list[str] = []

    def load() -> t.ClipPairReport:
        loader_thread.append(threading.current_thread().name)
        started.set()
        release.wait(10)
        return t.build_clip_pair_report(pairs, ClipVerdicts(kept=kept))

    pane = ClipPairsPane(tk_root, load)
    pane.pack()
    ticks: list[int] = []

    def tick() -> None:
        ticks.append(1)
        if not pane.loaded:
            pane.after(5, tick)

    pane.reload()
    pane.after(5, tick)
    assert started.wait(5)
    _wait(pane, lambda: len(ticks) >= 5)  # Tk still serves its timers while the worker is held
    assert not pane.loaded and "Reading your clips" in pane.summary_var.get()
    release.set()
    _wait(pane, lambda: pane.loaded)
    assert loader_thread and loader_thread[0] != threading.main_thread().name
    assert pane.tree.get_children()
    pane.destroy()


def test_sfw_mode_hides_helper_names_and_custom_presets_and_there_are_no_thumbnails(
    tk_root,
) -> None:
    report = t.build_clip_pair_report(
        [pair(1, helpers=("secret_lora",), preset="my_own_preset")], ClipVerdicts()
    )
    mode = {"sfw": False}
    pane = ClipPairsPane(tk_root, lambda: report, sfw=lambda: mode["sfw"])
    pane.pack()
    pane.reload()
    _wait(pane, lambda: pane.loaded)
    for item in pane.tree.get_children():
        pane.tree.item(item, open=True)
    assert any("secret_lora" in text for text in _texts(pane))
    mode["sfw"] = True
    pane.show(report)
    shown = " ".join(_texts(pane))
    assert "secret_lora" not in shown and "my_own_preset" not in shown and t.REDACTED in shown
    assert not any(str(pane.tree.item(i).get("image")) for i in pane.tree.get_children())
    pane.destroy()


def test_the_window_adds_the_pane_and_loads_it_on_first_showing(tk_root) -> None:
    calls: list[int] = []

    def load() -> t.ClipPairReport:
        calls.append(1)
        return t.ClipPairReport()

    window = KeepRatesWindow(tk_root, lambda: build_report([], {}), clip_pairs=load)
    _wait(
        window,
        lambda: "images decided" in window.summary_var.get()
        or "decisions" in window.summary_var.get(),
    )
    assert window.clip_pairs_pane is not None and not calls
    window.notebook.select(window.clip_pairs_pane)
    window.update()
    _wait(window, lambda: window.clip_pairs_pane.loaded)
    assert calls == [1]
    window.destroy()
