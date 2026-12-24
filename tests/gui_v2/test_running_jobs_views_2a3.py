"""FARM-2A-3: the small readers of the running jobs, with none, one and one on each computer."""

from __future__ import annotations

import tkinter as tk
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from src.gui import site_connection_dialog
from src.gui.panels_v2.debug_hub_panel_v2 import _PipelineTab
from src.gui.view_contracts.queue_chip_state import queue_chip_of
from src.gui.view_contracts.queue_status_contract import resolve_queue_status_display
from src.gui.view_contracts.running_jobs import computer_of, pc_job_first, running_jobs_of
from src.gui.views import daily_ten_window
from src.gui.views.diagnostics_dashboard_v2 import DiagnosticsDashboardV2
from src.pipeline.job_facts import JobFacts


def _row(name: str, seconds: int = 60) -> SimpleNamespace:
    return SimpleNamespace(
        job_id=name,
        status="running",
        facts=JobFacts(worker="mac" if name == "mac" else "local"),
        started_at=datetime.utcnow() - timedelta(seconds=seconds),
    )


def _state(*rows: Any) -> SimpleNamespace:
    return SimpleNamespace(running_job=rows[0] if rows else None, running_jobs=rows, queue_jobs=[])


def test_the_list_follows_the_one_running_job() -> None:
    pc, mac = _row("pc"), _row("mac")
    assert running_jobs_of(None) == () and running_jobs_of(_state()) == ()
    assert running_jobs_of(SimpleNamespace(running_job=pc)) == (pc,)
    assert running_jobs_of(_state(pc, mac)) == (pc, mac)
    assert running_jobs_of(SimpleNamespace(running_job=None, running_jobs=(pc,))) == ()
    assert running_jobs_of(SimpleNamespace(running_job=mac, running_jobs=(pc, mac))) == (mac,)
    assert [computer_of(job) for job in pc_job_first([mac, pc])] == ["This PC", "The Mac"]


def test_the_chip_and_the_status_line_count_only_above_one() -> None:
    pc, mac = _row("pc"), _row("mac", 900)
    assert queue_chip_of(_state(), None).line1 == "Idle"
    assert queue_chip_of(_state(pc), None).line1.startswith("Running · 1:0")
    assert queue_chip_of(_state(pc, mac), None).line1.startswith("2 running · 1:0")
    one = resolve_queue_status_display(is_paused=False, has_running_job=True, queue_count=1)
    assert one.text == "Queue: Running job..."


@pytest.mark.parametrize("names", [(), ("pc",), ("pc", "mac")])
def test_the_debug_hub_offers_every_running_job(tk_root: tk.Tk, names: tuple[str, ...]) -> None:
    state = _state(*(_row(name) for name in names))
    tab = _PipelineTab(tk_root, controller=None, app_state=state)
    labels = [label for label in tab._build_job_choices() if label.startswith("RUNNING")]
    assert [label.rsplit(" | ", 1)[-1] for label in labels] == list(names)


def test_the_diagnostics_dashboard_names_each_computer(tk_root: tk.Tk) -> None:
    rows = [
        {"job_id": "pc", "display_label": "first", "worker": "local"},
        {"job_id": "mac", "display_label": "second", "worker": "mac"},
    ]

    def words(count: int) -> tuple[str, str]:
        listed = rows[:count]
        snapshot = {
            "app_state": {"running_job": listed[0] if listed else None, "running_jobs": listed},
            "queue": {
                "current_job_id": listed[0]["job_id"] if listed else None,
                "running_job_ids": [row["job_id"] for row in listed],
            },
        }
        controller = SimpleNamespace(get_diagnostics_snapshot=lambda: snapshot)
        view = DiagnosticsDashboardV2(tk_root, controller=controller)
        view._refresh_snapshot()
        return view._runtime_var.get(), view._queue_state_var.get()

    assert "Running Jobs" not in words(0)[0] and words(0)[1].endswith("current=none")
    assert words(1)[0].startswith("Running Job: first") and words(1)[1].endswith("current=pc")
    runtime, queue = words(2)
    assert runtime.startswith("Running Jobs (2): This PC: first")
    assert runtime.endswith(" | The Mac: second") and queue.endswith("current=pc, mac")


@pytest.mark.parametrize("count", [0, 1, 2])
def test_the_two_is_anything_running_checks(monkeypatch, tmp_path, count: int) -> None:
    jobs = [SimpleNamespace(job_id=str(number)) for number in range(count)]
    runner = SimpleNamespace(running_jobs=lambda: jobs)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(site_connection_dialog, "SitePhoneConnector", Mock())
    monkeypatch.setattr(site_connection_dialog, "PhoneReviewDialog", Mock())
    app = SimpleNamespace(
        _packs_dir=tmp_path,
        packs=[],
        _is_shutting_down=False,
        _config_manager=SimpleNamespace(load_pack_config=lambda _name: {}),
        app_state=SimpleNamespace(resources={}),
        _ui_dispatch=lambda fn: fn(),
        job_service=SimpleNamespace(runner=runner),
    )
    dialog = site_connection_dialog.SiteConnectionDialog(Mock(), app)
    assert dialog._preview_idle() is (count == 0)

    window = Mock()
    monkeypatch.setattr(daily_ten_window, "DailyTenWindow", window)
    monkeypatch.setattr("src.app.daily_ten_source.daily_ten_of", Mock())
    daily_ten_window.open_daily_ten(SimpleNamespace(app_controller=app))
    assert window.call_args.kwargs["busy"]() is (count > 0)
