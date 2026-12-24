"""PRESET-UPSCALER-NAME: a missing upscaler is named before queueing; an unread list never blocks."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.controller.pipeline_controller import PipelineController
from src.controller.pipeline_controller_services.queue_submission_service import (
    QueueSubmissionService,
)
from src.controller.pipeline_controller_services.upscaler_admission import (
    missing_upscaler_message,
)
from src.queue.job_history_store import JobHistoryEntry
from src.queue.job_model import Job, JobStatus
from src.utils.snapshot_builder_v2 import build_job_snapshot
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config

_INSTALLED = ("Lanczos", "Nearest", "4xUltrasharp_4xUltrasharpV10", "ESRGAN_4x")


def _state(*names: str, raw: dict | None = None) -> SimpleNamespace:
    entries = [SimpleNamespace(name=name, raw=raw or {"name": name}) for name in names]
    return SimpleNamespace(resources={"upscalers": entries})


def _record(*stages: tuple[str, dict], enable_hr: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        config={"enable_hr": enable_hr},
        stages=[
            SimpleNamespace(stage_type=kind, enabled=True, extra=extra) for kind, extra in stages
        ],
    )


@pytest.fixture(autouse=True)
def _on_forge(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "src.controller.pipeline_controller_services.upscaler_admission.classify_record",
        lambda record: SimpleNamespace(held_by_webui_outage=not getattr(record, "comfy", False)),
    )


def test_a_missing_upscaler_is_named_with_the_close_installed_ones() -> None:
    message = missing_upscaler_message(
        [_record(("upscale", {"upscaler": "4x-UltraSharp"}))], _state(*_INSTALLED)
    )

    assert message is not None
    assert "'4x-UltraSharp' is not installed" in message
    assert "4xUltrasharp_4xUltrasharpV10" in message


def test_a_hires_upscaler_is_checked_only_while_hires_is_on() -> None:
    stage = ("txt2img", {"hr_upscaler": "R-ESRGAN 4x+"})

    assert missing_upscaler_message([_record(stage)], _state(*_INSTALLED))
    assert missing_upscaler_message([_record(stage, enable_hr=False)], _state(*_INSTALLED)) is None


@pytest.mark.parametrize("name", ["lanczos", "Latent (nearest)", "None", ""])
def test_installed_latent_and_empty_names_pass(name: str) -> None:
    record = _record(("txt2img", {"hr_upscaler": name}))

    assert missing_upscaler_message([record], _state(*_INSTALLED)) is None


def test_an_unread_or_folder_only_list_never_blocks() -> None:
    record = _record(("upscale", {"upscaler": "Missing"}))

    assert missing_upscaler_message([record], _state()) is None
    assert missing_upscaler_message([record], SimpleNamespace()) is None
    assert missing_upscaler_message([record], _state("ESRGAN_4x", raw={"path": "x.pth"})) is None


def test_work_that_does_not_run_on_forge_is_left_alone() -> None:
    record = _record(("upscale", {"upscaler": "Missing"}))
    record.comfy = True

    assert missing_upscaler_message([record], _state(*_INSTALLED)) is None


def test_the_queue_path_refuses_before_submitting() -> None:
    job_service = Mock()
    controller = PipelineController.__new__(PipelineController)
    controller._app_state = _state(*_INSTALLED)
    controller._get_queue_submission_service = lambda: QueueSubmissionService(
        job_service=job_service
    )

    with pytest.raises(ValueError, match="not installed"):
        controller._submit_normalized_jobs([_record(("upscale", {"upscaler": "Missing"}))])

    job_service.submit_njrs.assert_not_called()


def test_a_saved_list_never_blocks() -> None:
    record = _record(("upscale", {"upscaler": "Added later"}))
    assert missing_upscaler_message([record], _state("Other", raw={"saved_copy": True})) is None


def test_a_history_replay_is_refused_before_anything_is_queued() -> None:
    record = make_pipeline_njr(
        job_id="history-job",
        config={"model": "sdxl", "enable_hr": True},
        stage_chain=[make_stage_config(extra={"hr_upscaler": "Missing"})],
    )
    job = Job(
        job_id=record.job_id,
        config_snapshot=record.to_queue_snapshot(),
        run_mode="queue",
        source="gui",
        prompt_source="manual",
    )
    entry = JobHistoryEntry(
        job_id=job.job_id,
        created_at=datetime.now(),
        status=JobStatus.COMPLETED,
        payload_summary="",
        snapshot=build_job_snapshot(job, record, run_config={"run_mode": "queue"}),
    )
    job_service = Mock()
    controller = PipelineController.__new__(PipelineController)
    controller._app_state = _state(*_INSTALLED)
    controller._get_queue_submission_service = lambda: QueueSubmissionService(
        job_service=job_service
    )
    controller.get_job_history_service = lambda: SimpleNamespace(
        get_history_record=lambda _job_id: entry
    )

    with pytest.raises(ValueError, match="'Missing' is not installed"):
        controller.replay_job_from_history("history-job")

    job_service.submit_njrs.assert_not_called()
