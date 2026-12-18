"""VIDEO-BACKEND-HOLD-RECHECK: the Queue panel's "ComfyUI didn't start" row and its Try again button."""

from __future__ import annotations

from types import SimpleNamespace

from src.controller.job_service_outage import try_video_backend_again
from src.controller.video_backend_hold import (
    HOLD_OWNER,
    HOLD_REASON,
    HOLD_REMEDY,
    VideoBackendHold,
)
from src.gui.panels_v2.backend_hold_row_v2 import BackendHoldRow
from src.queue.job_queue import JobQueue


def build(tk_root, queue: JobQueue, messages: list[tuple[str, str]]):
    hold = VideoBackendHold(queue)
    service = SimpleNamespace(
        job_queue=queue,
        webui_outage=SimpleNamespace(try_video_backend_again=hold.try_again),
    )
    row = BackendHoldRow(
        tk_root,
        controller=SimpleNamespace(job_service=service),
        on_message=lambda text, level: messages.append((text, level)),
    )
    return row, service


def test_the_row_is_hidden_until_the_video_backend_holds_the_queue(tk_root) -> None:
    queue = JobQueue()
    row, _ = build(tk_root, queue, [])
    try:
        assert row.refresh() is False and not row.visible

        queue.hold_admission_dispatch(reason="two WebUI trees")  # another hold: not this row's
        assert row.refresh() is False

        queue.release_admission_dispatch()
        queue.hold_admission_dispatch(reason=HOLD_REASON, until_restart=True, owner=HOLD_OWNER)
        assert row.refresh() is True and row.visible
        text = row.title.cget("text")
        assert HOLD_REASON in text and HOLD_REMEDY in text
    finally:
        row.destroy()


def test_the_button_makes_the_same_call_as_the_phone_and_releases_the_hold(tk_root) -> None:
    queue = JobQueue()
    messages: list[tuple[str, str]] = []
    row, service = build(tk_root, queue, messages)
    try:
        queue.hold_admission_dispatch(reason=HOLD_REASON, until_restart=True, owner=HOLD_OWNER)
        row.refresh()

        row.try_again_button.invoke()

        assert queue.admission_hold_info() is None
        assert row.visible is False
        assert messages and messages[-1][1] == "info"
        assert (
            try_video_backend_again(service) == "not_held"
        )  # the call the button used, asked again
    finally:
        row.destroy()


def test_a_gpu_quarantine_hides_the_row_and_is_not_released(tk_root) -> None:
    queue = JobQueue()
    messages: list[tuple[str, str]] = []
    row, _ = build(tk_root, queue, messages)
    try:
        queue.hold_admission_dispatch(reason=HOLD_REASON, until_restart=True, owner=HOLD_OWNER)
        queue.quarantine_gpu_dispatch({"incident_id": "gpu-test"})

        assert row.refresh() is False

        row.try_again_button.invoke()  # a stale click
        assert queue.is_gpu_quarantined()
        assert queue.admission_hold_info() is not None
        assert messages[-1][1] == "warning"
    finally:
        row.destroy()
