"""QUEUE-STALL-1214: a video segment's liveness status belongs to the job the runner owns.

``video_sequence_executor`` runs each segment under the id ``<job>_segNN``; the watchdog used to
ignore those statuses, so a healthy long A14B job was reported as a ``queue_runner_stall``.
"""

from __future__ import annotations

from types import SimpleNamespace

from src.services.watchdog_system_v2 import SystemWatchdogV2

OWNER = "1617894d8b1d45c2ef2c32fbba723ca5"
MONO0 = 10_000.0


def _watchdog(
    status_job_id: str, detail: str = "comfy executing (5s)"
) -> tuple[SystemWatchdogV2, SimpleNamespace]:
    status = SimpleNamespace(
        job_id=status_job_id,
        current_stage="video_workflow",
        stage_detail=detail,
        current_step=0,
        total_steps=0,
        progress=0.0,
    )
    app = SimpleNamespace(
        last_runner_activity_ts=MONO0,
        _last_runtime_status=status,
        job_service=SimpleNamespace(
            runner=SimpleNamespace(running_jobs=lambda: [SimpleNamespace(job_id=OWNER)])
        ),
        has_running_jobs=lambda: True,
    )
    return SystemWatchdogV2(app, diagnostics_service=None), app


def _tick_with_liveness(
    watchdog: SystemWatchdogV2, app: SimpleNamespace, seconds: int
) -> list[int]:
    stalled: list[int] = []
    for t in range(0, seconds, 5):
        app._last_runtime_status.stage_detail = f"comfy executing ({t}s)"
        if watchdog._queue_running_but_stalled(MONO0 + t):
            stalled.append(t)
    return stalled


def test_segment_liveness_keeps_a_long_video_job_from_stalling() -> None:
    watchdog, app = _watchdog(f"{OWNER}_seg00")
    assert _tick_with_liveness(watchdog, app, 300) == []


def test_owner_id_liveness_still_counts() -> None:
    watchdog, app = _watchdog(OWNER)
    assert _tick_with_liveness(watchdog, app, 300) == []


def test_silent_segment_job_still_stalls() -> None:
    watchdog, _app = _watchdog(f"{OWNER}_seg00")
    assert watchdog._queue_running_but_stalled(MONO0 + 1) is False
    assert watchdog._queue_running_but_stalled(MONO0 + SystemWatchdogV2.RUNNER_STALL_S + 5) is True


def test_other_jobs_status_does_not_count() -> None:
    for other in ("other-job_seg00", f"{OWNER}x", f"{OWNER}_segment", f"{OWNER}_seg"):
        watchdog, app = _watchdog(other)
        stalled = _tick_with_liveness(watchdog, app, 300)
        assert stalled, other
