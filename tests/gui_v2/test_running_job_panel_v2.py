from __future__ import annotations

import tkinter as tk
from dataclasses import replace
from datetime import datetime
from unittest.mock import Mock

import pytest

from src.gui.app_state_v2 import AppStateV2
from src.gui.panels_v2.running_job_panel_v2 import RunningJobPanelV2
from src.pipeline.job_facts import JobFacts
from src.pipeline.job_models_v2 import RuntimeJobStatus, UnifiedJobSummary


def _make_running_job() -> UnifiedJobSummary:
    return UnifiedJobSummary(
        job_id="job-1",
        prompt_pack_id="pack-1",
        prompt_pack_name="Pack",
        prompt_pack_row_index=0,
        positive_prompt_preview="prompt",
        negative_prompt_preview=None,
        lora_preview="",
        embedding_preview="",
        base_model="model.safetensors",
        sampler_name="Euler a",
        cfg_scale=7.0,
        steps=20,
        width=512,
        height=512,
        stage_chain_labels=["svd_native"],
        randomization_enabled=False,
        matrix_mode=None,
        matrix_slot_values_preview="",
        variant_index=0,
        batch_index=0,
        config_variant_label="default",
        config_variant_index=0,
        estimated_image_count=1,
        status="RUNNING",
        created_at=datetime.utcnow(),
        completed_at=None,
    )


def test_running_job_panel_displays_runtime_stage_detail() -> None:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk unavailable: {exc}")
    root.withdraw()

    try:
        app_state = AppStateV2()
        panel = RunningJobPanelV2(root, app_state=app_state)
        app_state.running_job = _make_running_job()
        app_state.runtime_status = RuntimeJobStatus(
            job_id="job-1",
            current_stage="svd_native",
            stage_detail="postprocess: interpolation",
            stage_index=0,
            total_stages=1,
            progress=0.75,
            eta_seconds=None,
            started_at=datetime.utcnow(),
            actual_seed=123,
            current_step=1,
            total_steps=1,
        )

        panel.update_from_app_state(app_state)

        assert (
            panel.stage_chain_label.cget("text")
            == "Stage: 1/1 svd_native - postprocess: interpolation"
        )
    finally:
        root.destroy()


def test_running_job_panel_skips_redundant_timeline_clear_for_identical_state() -> None:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk unavailable: {exc}")
    root.withdraw()

    try:
        app_state = AppStateV2()
        app_state.running_job = _make_running_job()
        panel = RunningJobPanelV2(root, app_state=app_state)
        panel._timeline = Mock()
        panel._timeline_is_clear = False

        panel.update_from_app_state(app_state)
        panel.update_from_app_state(app_state)

        panel._timeline.clear.assert_called_once()
    finally:
        root.destroy()


# FARM-2A-3: no job, one job, and one on each computer ------------------------------------------------------------


def _pc() -> UnifiedJobSummary:
    return replace(_make_running_job(), job_id="pc", facts=JobFacts(engine="pc-model"))


def _mac() -> UnifiedJobSummary:
    facts = JobFacts(engine="mac-model", worker="mac")
    return replace(_make_running_job(), job_id="mac", facts=facts)


def _progress(job_id: str, value: float) -> RuntimeJobStatus:
    return RuntimeJobStatus(
        job_id=job_id,
        current_stage="txt2img",
        stage_index=0,
        total_stages=1,
        progress=value,
        eta_seconds=None,
        started_at=datetime.utcnow(),
        actual_seed=None,
        current_step=0,
        total_steps=1,
    )


def _panel(root: tk.Tk, *jobs: UnifiedJobSummary) -> tuple[RunningJobPanelV2, AppStateV2, Mock]:
    state = AppStateV2()
    controller = Mock(spec=["on_cancel_job_v2", "on_cancel_job_and_return_v2"])
    panel = RunningJobPanelV2(root, controller=controller, app_state=state)
    state.set_running_jobs(jobs)
    panel.update_from_app_state(state)
    return panel, state, controller


def test_no_running_job_shows_no_row(tk_root: tk.Tk) -> None:
    panel, _state, _controller = _panel(tk_root)
    assert panel.other_rows.rows == [] and not panel.other_rows.winfo_manager()
    assert panel.cancel_button.instate(["disabled"])


@pytest.mark.parametrize("make", [_pc, _mac])
def test_one_running_job_looks_and_cancels_as_before(tk_root: tk.Tk, make) -> None:
    panel, _state, controller = _panel(tk_root, make())
    line = panel.job_info_label.cget("text")
    assert "model" in line and "This PC" not in line and "The Mac" not in line
    assert panel.other_rows.rows == [] and not panel.other_rows.winfo_manager()
    panel._on_cancel()
    controller.on_cancel_job_v2.assert_called_once_with()
    panel._on_cancel_and_return()
    controller.on_cancel_job_and_return_v2.assert_called_once_with()


def test_two_rows_name_their_computers_and_cancel_their_own_job(tk_root: tk.Tk) -> None:
    panel, _state, controller = _panel(tk_root, _pc(), _mac())
    (row,) = panel.other_rows.rows
    assert panel.job_info_label.cget("text").startswith("This PC: ")
    assert row.info_label.cget("text").startswith("The Mac: ")
    assert panel.other_rows.winfo_manager() == "pack"
    row.cancel_button.invoke()
    controller.on_cancel_job_v2.assert_called_once_with("mac")
    controller.on_cancel_job_v2.reset_mock()
    panel._on_cancel()
    controller.on_cancel_job_v2.assert_called_once_with("pc")
    panel._on_cancel_and_return()
    controller.on_cancel_job_and_return_v2.assert_called_once_with("pc")


def test_the_macs_progress_does_not_move_the_pc_row(tk_root: tk.Tk) -> None:
    panel, state, _controller = _panel(tk_root, _pc(), _mac())
    state.set_runtime_status(_progress("pc", 0.25))
    panel.update_from_app_state(state)
    assert panel._runtime_status is state.runtime_status
    state.set_runtime_status(_progress("mac", 0.75))
    panel.update_from_app_state(state)
    assert panel._runtime_status is None


def test_a_finish_leaves_the_other_row_and_keeps_the_widgets(tk_root: tk.Tk) -> None:
    panel, state, _controller = _panel(tk_root, _pc(), _mac())
    (row,) = panel.other_rows.rows
    state.set_running_jobs((_pc(),))
    panel.update_from_app_state(state)
    assert panel.other_rows.rows == [] and not panel.other_rows.winfo_manager()
    assert "pc-model" in panel.job_info_label.cget("text")
    state.set_running_jobs((_pc(), _mac()))
    panel.update_from_app_state(state)
    assert panel.other_rows.rows == [row]
    state.set_running_jobs((_mac(),))
    panel.update_from_app_state(state)
    assert panel.other_rows.rows == []
    assert "mac-model" in panel.job_info_label.cget("text")
