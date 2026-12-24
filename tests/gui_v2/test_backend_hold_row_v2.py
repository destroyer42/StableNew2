"""VIDEO-BACKEND-HOLD-RECHECK: the Queue panel's "ComfyUI didn't start" row and its Try again button."""

from __future__ import annotations

import time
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


def test_a_leftover_engine_is_stopped_only_after_the_confirmation(tk_root) -> None:
    from src.utils.stray_engine_process import STOPPED, StrayEngine

    stray = StrayEngine("Forge", 4711, 1000.0, 2048)
    offered: list[StrayEngine | None] = [stray]
    stopped: list[tuple[int, float]] = []

    def stop(pid: int, created: float) -> str:
        stopped.append((pid, created))
        offered[0] = None
        return STOPPED

    queue = JobQueue()
    messages: list[tuple[str, str]] = []
    row, service = build(tk_root, queue, messages)
    service.webui_outage.first_aid = SimpleNamespace(stray=lambda: offered[0], stop_stray=stop)
    asked: list[str] = []
    answers = iter([False, True])
    row._confirm = lambda _parent, _title, text: asked.append(text) or next(answers)
    try:
        row.refresh()
        assert not row.stop_stray_button.winfo_manager()  # no hold, no button

        queue.hold_admission_dispatch(reason=HOLD_REASON, until_restart=True, owner=HOLD_OWNER)
        row.refresh()
        assert row.stop_stray_button.winfo_manager() and "Forge left over" in row.title.cget("text")

        row.stop_stray_button.invoke()
        assert stopped == [] and "Forge left over" in asked[0]

        row.stop_stray_button.invoke()
        deadline = time.monotonic() + 5
        while not row._stopped and time.monotonic() < deadline:
            time.sleep(0.01)
        row.refresh()
        assert stopped == [(4711, 1000.0)]
        assert messages[-1] == ("The leftover engine was stopped", "info")
        assert not row.stop_stray_button.winfo_manager()
        assert row.visible  # the hold itself stays
    finally:
        row.destroy()
