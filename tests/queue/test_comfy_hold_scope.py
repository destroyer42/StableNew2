"""COMFY-LISTS: when ComfyUI cannot start, its pictures wait like its videos, and Forge work keeps running."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.controller.app_controller_services.dispatch_hold_status import format_dispatch_hold
from src.controller.video_backend_hold import (
    HOLD_OWNER,
    HOLD_REASON,
    TRIED,
    video_backend_hold_info,
)
from src.queue.job_model import JobStatus
from src.queue.job_queue import JobQueue
from src.services.operator_readiness_service import OperatorReadinessService
from tests.queue.test_comfy_picture_independence import picture
from tests.queue.test_webui_outage_containment_171 import Stack, comfy, failed, settle, wait_for


class Runs:
    """A stack whose ComfyUI starts only while ``comfy_up``; Forge always answers."""

    def __init__(self, tmp_path: Path) -> None:
        self.comfy_up = False
        self.stack = Stack(tmp_path, self._run)

    def _run(self, job: Any) -> dict[str, Any]:
        if job.job_id.startswith("f") or self.comfy_up:
            return {"success": True, "variants": [{"path": f"{job.job_id}.png"}]}
        return failed(exception_type="ComfyLaunchFailed")


@pytest.fixture
def runs(tmp_path: Path):
    built = Runs(tmp_path)
    yield built
    built.stack.close()


def forge(job_id: str) -> Any:
    return picture(job_id, "forge_webui")


def test_pictures_are_held_forge_runs_on_and_try_again_brings_them_back(runs) -> None:
    stack = runs.stack
    stack.submit(picture("c1"), picture("c2"), picture("c3"), comfy("cv"), forge("f1"), forge("f2"))
    stack.start()
    wait_for(lambda: stack.status("f2") is JobStatus.COMPLETED)
    settle(0.1)

    # As for videos: the first failed start is that job's own, the second holds the rest. No further tries.
    assert stack.calls == ["c1", "c2", "f1", "f2"]
    assert stack.status("c1") is JobStatus.FAILED
    assert stack.queued_order() == ["c2", "c3", "cv"]
    info = video_backend_hold_info(stack.queue)
    assert info is not None and info["reason"] == HOLD_REASON
    sentence = format_dispatch_hold(stack.queue.dispatch_summary())
    assert "3 held because ComfyUI is failing" in sentence and HOLD_REASON in sentence

    runs.comfy_up = True
    assert stack.coordinator.try_video_backend_again() == TRIED
    wait_for(lambda: stack.queue.dispatch_summary()["queued"] == 0)
    wait_for(lambda: stack.status("cv") is JobStatus.COMPLETED)
    assert stack.calls[4:] == ["c2", "c3", "cv"]


def test_a_forge_refusal_and_a_comfy_hold_stand_side_by_side() -> None:
    queue = JobQueue()
    queue.submit(picture("c1"))
    queue.submit(forge("f1"))
    assert queue.hold_admission_dispatch(
        reason="comfy", until_restart=True, owner=HOLD_OWNER, comfy_only=True
    )
    assert not queue.is_job_held("f1") and queue.is_job_held("c1")

    assert queue.hold_admission_dispatch(reason="forge refused", webui_only=True)
    assert queue.is_job_held("f1") and queue.is_job_held("c1")
    sentence = format_dispatch_hold(queue.dispatch_summary())
    assert "1 held because ComfyUI is failing - comfy" in sentence
    assert "1 held because the image runtime refused new work - forge refused" in sentence

    assert queue.release_admission_dispatch() is True  # the runtime's own hold only
    assert not queue.is_job_held("f1") and queue.is_job_held("c1")
    assert queue.release_admission_dispatch() is False
    assert queue.release_admission_dispatch(HOLD_OWNER) is True
    assert not queue.is_admission_held()


def test_work_that_needs_only_comfyui_never_asks_for_forge(tmp_path: Path) -> None:
    stack = Stack(tmp_path, startup_gate=True)
    try:
        stack.submit(picture("c1"))
        message = stack.coordinator.snapshot()["message"]
        assert "no waiting job needs it" in message and "Launch" not in message
        service = OperatorReadinessService(webui_outage_provider=stack.coordinator.snapshot)
        assert service._webui_record().operator_actions == ()

        stack.submit(forge("f1"))
        assert "WebUI jobs stay queued" in stack.coordinator.snapshot()["message"]
        assert service._webui_record().operator_actions
    finally:
        stack.close()
