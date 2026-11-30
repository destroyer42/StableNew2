"""The state-fallback job path honours the GUI's batch size and batch runs (owner decision, 2026-11-30)."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from src.contracts import PreviewRequest
from src.controller.pipeline_controller import PipelineController
from src.gui.app_state_v2 import AppStateV2
from src.gui_v2.adapters.config_adapter_v26 import GuiConfigAdapterV26
from src.utils.config import ConfigManager

LOGGER = "src.controller.pipeline_controller_services.state_batch_settings"


def _controller(tmp_path: Path, pipeline: dict | None) -> PipelineController:
    app_state = AppStateV2()
    app_state.prompt = "a lighthouse at dusk"
    if pipeline is not None:
        GuiConfigAdapterV26(app_state).apply_run_config({"pipeline": pipeline})
    config_manager = ConfigManager(presets_dir=tmp_path / "presets")
    return PipelineController(app_state=app_state, config_manager=config_manager)


def _fallback_jobs(controller: PipelineController):
    return controller.get_preview_jobs_for_request(PreviewRequest(use_state_fallback=True))


def test_batch_size_and_batch_runs_shape_the_records(tmp_path: Path) -> None:
    jobs = _fallback_jobs(_controller(tmp_path, {"images_per_prompt": 3, "loop_count": 2}))

    assert [(job.batch_index, job.batch_total) for job in jobs] == [(0, 2), (1, 2)]
    assert [job.images_per_prompt for job in jobs] == [3, 3]
    assert len({job.job_id for job in jobs}) == 2


def test_values_changed_after_startup_are_read_on_the_next_build(tmp_path: Path) -> None:
    controller = _controller(tmp_path, {"images_per_prompt": 2})
    assert [job.images_per_prompt for job in _fallback_jobs(controller)] == [2]

    controller._app_state.set_run_config({"pipeline": {"images_per_prompt": 4, "loop_count": 3}})

    assert [job.images_per_prompt for job in _fallback_jobs(controller)] == [4, 4, 4]


@pytest.mark.parametrize("pipeline", [None, {}])
def test_defaults_are_unchanged_and_logged_when_the_gui_holds_no_value(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, pipeline: dict | None
) -> None:
    controller = _controller(tmp_path, pipeline)

    with caplog.at_level(logging.INFO, logger=LOGGER):
        jobs = _fallback_jobs(controller)

    assert [(job.images_per_prompt, job.batch_total) for job in jobs] == [(1, 1)]
    messages = [record.getMessage() for record in caplog.records if record.name == LOGGER]
    assert any("images_per_prompt is not set" in message for message in messages)
    assert any("loop_count is not set" in message for message in messages)


@pytest.mark.parametrize("bad", ["many", 0, -2])
def test_an_unusable_value_falls_back_with_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, bad: object
) -> None:
    controller = _controller(tmp_path, {"images_per_prompt": bad, "loop_count": 2})

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        jobs = _fallback_jobs(controller)

    assert [job.images_per_prompt for job in jobs] == [1, 1]
    assert any("is not usable" in record.getMessage() for record in caplog.records)
