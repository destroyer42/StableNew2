"""CODE-HEALTH slice 1: the controller behaviour that sits next to the removed code.

Written before the removal. The running-job panel's ``*_current_job`` methods stay while their ``on_pause_queue`` /
``on_resume_queue`` neighbours go, and shutdown keeps cancelling the controller's token while the token loses its
unused methods.
"""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import Mock

import pytest

from src.controller.app_controller import CancelToken
from src.pipeline.executor import Pipeline
from tests.helpers.app_controller_factory import make_test_app_controller

_SRC = Path(__file__).resolve().parents[2] / "src"

#: Names CODE-HEALTH slice 1 removed. A ``getattr`` string counts as a reference, so the search is textual.
_REMOVED_NAMES = (
    "DeprecatedPipelineConfigSnapshot",
    "_build_pipeline_config",
    "_get_active_prompt_text",
    "_resolve_prompt_from_pack",
    "require_stop_to_finish",
    "clear_stop_requirement",
    "needs_stop_to_finish",
    "_needs_stop_to_finish",
    "_update_gui_dropdowns",
    "_dropdown_loader",
    "_lora_settings_payload",
    "_build_job_from_draft",
    "_job_payload_from_draft",
    "_run_pipeline_via_runner_only",
    "on_add_job_to_queue",
    "on_run_job_now",
    "on_run_queue_now_clicked",
    "on_pause_queue",
    "on_resume_queue",
    "_model_discovery_attempted",
    "reset_stage_events",
    "get_stage_events",
    "_record_stage_event",
    "_stage_events",
    "LifecycleState",
)


def test_no_source_file_still_refers_to_a_removed_name() -> None:
    pattern = re.compile(rf"\b({'|'.join(_REMOVED_NAMES)})\b")

    found = sorted(
        f"{path.relative_to(_SRC).as_posix()}: {name}"
        for path in _SRC.rglob("*.py")
        for name in set(pattern.findall(path.read_text(encoding="utf-8", errors="replace")))
    )

    assert found == []


def test_the_executor_no_longer_has_its_own_eta_formatter() -> None:
    # The live copy belongs to the running-job panel, so the name still exists elsewhere in src.
    assert not hasattr(Pipeline, "_format_eta")


@pytest.mark.parametrize(
    ("method", "service_call"),
    [
        ("on_cancel_current_job", "cancel_current"),
        ("on_pause_current_job", "pause"),
        ("on_resume_current_job", "resume"),
    ],
)
def test_running_job_panel_commands_still_reach_the_job_service(
    method: str, service_call: str
) -> None:
    service = Mock()
    controller = make_test_app_controller(job_service=service, _stopping_display=None)
    controller.pipeline_controller._job_service = service  # slice 3: the queue commands' owner

    getattr(controller, method)()

    getattr(service, service_call).assert_called_once_with()


def test_shutdown_cancels_the_controllers_token() -> None:
    token = CancelToken()
    controller = make_test_app_controller(_cancel_token=token)

    controller._cancel_active_jobs("test shutdown")

    assert token.is_cancelled() is True


@pytest.mark.parametrize("method", ["on_cancel_job_v2", "on_cancel_job_and_return_v2"])
def test_queue_cancel_commands_also_cancel_the_controllers_token(method: str) -> None:
    token = CancelToken()
    controller = make_test_app_controller(
        _cancel_token=token, job_service=Mock(), _stopping_display=None
    )

    getattr(controller, method)()

    assert token.is_cancelled() is True


@pytest.mark.parametrize("method", ["on_run_clicked", "start_run"])
def test_the_run_entry_points_hand_over_to_the_queue_run(method: str) -> None:
    # Nothing in src ever marked the controller as running, so neither entry point can refuse for that.
    started: list[str] = []
    controller = make_test_app_controller(
        start_run_v2=lambda: started.append(method),
        _validate_pipeline_config=lambda: (True, ""),
    )

    getattr(controller, method)()

    assert started == [method]
