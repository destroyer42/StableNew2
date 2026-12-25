"""STALL-BUNDLE-OFF-PATH: a clip job waiting on a live ComfyUI is not a stalled runner; a dead one still is.

18-19 Dec: 34 of 55 slow clip jobs wrote a ``queue_runner_stall`` bundle at ``video_workflow`` progress 0.0, while
ComfyUI was starting or loading models and the backend (which reports liveness only after the prompt is queued,
PR-RUNTIME-110) said nothing for 90+ s.
"""

from __future__ import annotations

import time
import zipfile
from types import SimpleNamespace

import pytest

from src.pipeline.image_admission import IMAGE_STAGE_NAMES
from src.pipeline.njr_core_v26 import freeze_json
from src.services.watchdog_system_v2 import SystemWatchdogV2
from src.utils import diagnostics_bundle_v2 as bundle

OWNER = "b9c1e4015b945fa816bd23bf3da1edda"
MONO0 = 10_000.0


def _watchdog(*, stage="video_workflow", comfy_running=True, manager=True):
    status = SimpleNamespace(
        job_id=OWNER,
        current_stage=stage,
        stage_detail=None,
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
    fake = SimpleNamespace(is_running=lambda: comfy_running) if manager else None
    watchdog = SystemWatchdogV2(app, None, comfy_manager_getter=lambda: fake)
    watchdog._queue_running_but_stalled(MONO0)  # first look at the job starts its progress clock
    return watchdog


def test_live_comfy_during_startup_wait_is_not_a_stall() -> None:
    watchdog = _watchdog()
    for t in range(0, 600, 5):
        assert watchdog._queue_running_but_stalled(MONO0 + t) is False


def test_dead_comfy_still_stalls_at_the_threshold() -> None:
    watchdog = _watchdog(comfy_running=False)
    assert watchdog._queue_running_but_stalled(MONO0 + 1) is False
    assert watchdog._queue_running_but_stalled(MONO0 + SystemWatchdogV2.RUNNER_STALL_S + 2) is True


def test_no_manager_still_stalls() -> None:
    watchdog = _watchdog(manager=False)
    assert watchdog._queue_running_but_stalled(MONO0 + SystemWatchdogV2.RUNNER_STALL_S + 2) is True


def _picture_watchdog(
    *, engine="comfyui", stage=None, comfy_running=True, activity=MONO0
) -> SystemWatchdogV2:
    """A picture job as the runner owns it. ComfyUI pictures report no stage before their prompt is queued."""

    record = SimpleNamespace(backend_options=freeze_json({"image": {"backend_id": engine}}))
    job = SimpleNamespace(job_id=OWNER, _normalized_record=record)
    status = None
    if stage is not None:
        status = SimpleNamespace(job_id=OWNER, current_stage=stage, progress=0.0)
    app = SimpleNamespace(
        last_runner_activity_ts=activity,
        _last_runtime_status=status,
        job_service=SimpleNamespace(runner=SimpleNamespace(running_jobs=lambda: [job])),
        has_running_jobs=lambda: True,
    )
    manager = SimpleNamespace(is_running=lambda: comfy_running)
    return SystemWatchdogV2(app, None, comfy_manager_getter=lambda: manager)


def _stalls_after(watchdog: SystemWatchdogV2, seconds: float) -> bool:
    assert watchdog._queue_running_but_stalled(MONO0) is False  # the job's clock starts here
    return watchdog._queue_running_but_stalled(MONO0 + seconds)


PAST_THRESHOLD_S = SystemWatchdogV2.RUNNER_STALL_S + 2


@pytest.mark.parametrize("stage", [None, "txt2img", "img2img", "adetailer", "upscale"])
def test_a_picture_waiting_for_live_comfy_is_not_a_stall(stage) -> None:
    assert _stalls_after(_picture_watchdog(stage=stage), PAST_THRESHOLD_S) is False


def test_a_picture_wait_past_the_cap_is_a_stall() -> None:
    cap = SystemWatchdogV2.COMFY_PICTURE_ALIVE_MAX_S
    assert cap < SystemWatchdogV2.COMFY_ALIVE_MAX_S
    assert _stalls_after(_picture_watchdog(), cap - 1) is False
    assert _stalls_after(_picture_watchdog(), cap + 1) is True


def test_a_picture_on_a_dead_comfy_is_a_stall() -> None:
    assert _stalls_after(_picture_watchdog(comfy_running=False), PAST_THRESHOLD_S) is True


@pytest.mark.parametrize("stage", [None, "txt2img"])
def test_a_picture_on_forge_is_a_stall_though_comfy_is_kept_warm(stage) -> None:
    watchdog = _picture_watchdog(engine="forge_webui", stage=stage)
    assert _stalls_after(watchdog, PAST_THRESHOLD_S) is True


def test_picture_stages_are_the_pipelines_own() -> None:
    assert SystemWatchdogV2.COMFY_PICTURE_STAGES == IMAGE_STAGE_NAMES


@pytest.mark.parametrize("in_runner", [True, False])
def test_the_first_job_after_a_long_pause_starts_its_own_clock(in_runner) -> None:
    """``in_runner=False``: the queue row is claimed (or not settled yet) while the runner holds no job."""

    watchdog = _picture_watchdog(engine="forge_webui", activity=MONO0 - 3 * 3600)
    if not in_runner:
        watchdog.app.job_service.runner.running_jobs = lambda: []
    for t in (0, 1, SystemWatchdogV2.RUNNER_STALL_S - 1):
        assert watchdog._queue_running_but_stalled(MONO0 + t) is False
    assert watchdog._queue_running_but_stalled(MONO0 + PAST_THRESHOLD_S) is True


def test_the_next_job_does_not_inherit_the_last_jobs_clock() -> None:
    watchdog = _picture_watchdog(engine="forge_webui")
    assert _stalls_after(watchdog, PAST_THRESHOLD_S) is True
    following = SimpleNamespace(job_id="next", _normalized_record=None)
    watchdog.app.job_service.runner.running_jobs = lambda: [following]
    start = MONO0 + PAST_THRESHOLD_S + 1
    assert watchdog._queue_running_but_stalled(start) is False
    assert watchdog._queue_running_but_stalled(start + PAST_THRESHOLD_S) is True


def test_other_stage_with_live_comfy_still_stalls() -> None:
    watchdog = _watchdog(stage="txt2img")
    assert watchdog._queue_running_but_stalled(MONO0 + SystemWatchdogV2.RUNNER_STALL_S + 2) is True


def test_live_comfy_exemption_ends_at_the_cap() -> None:
    watchdog = _watchdog()
    assert (
        watchdog._queue_running_but_stalled(MONO0 + SystemWatchdogV2.COMFY_ALIVE_MAX_S - 1) is False
    )
    assert (
        watchdog._queue_running_but_stalled(MONO0 + SystemWatchdogV2.COMFY_ALIVE_MAX_S + 1) is True
    )


def test_manager_that_raises_counts_as_not_alive() -> None:
    watchdog = _watchdog()

    def boom():
        raise RuntimeError("no manager")

    watchdog._comfy_manager_getter = boom
    assert watchdog._queue_running_but_stalled(MONO0 + SystemWatchdogV2.RUNNER_STALL_S + 2) is True


def test_stall_bundle_copies_only_a_small_tail_of_the_newest_logs(tmp_path, monkeypatch) -> None:
    big = b'{"message": "x"}\n' * 400_000  # ~6.4 MB
    paths = []
    for name in ("s.jsonl", "s.jsonl.1", "s.jsonl.2", "s.jsonl.3"):
        path = tmp_path / name
        path.write_bytes(big)
        paths.append(path)
    config = SimpleNamespace(enabled=True, path=paths[0])
    monkeypatch.setattr(bundle, "get_jsonl_log_config", lambda: config)

    def names(reason: str) -> dict[str, int]:
        out = tmp_path / f"{reason}.zip"
        with zipfile.ZipFile(out, "w") as zf:
            bundle._include_jsonl_logs(zf, reason=reason)
        with zipfile.ZipFile(out) as zf:
            return {i.filename: i.file_size for i in zf.infolist()}

    stall = names("queue_runner_stall")
    assert sorted(stall) == ["logs/s.jsonl", "logs/s.jsonl.1"]
    assert all(size < 2.5 * 1024 * 1024 for size in stall.values())
    other = names("crash")
    assert len(other) == 4 and all(size > 5 * 1024 * 1024 for size in other.values())


def test_stall_bundle_log_copy_is_fast_enough(tmp_path) -> None:
    log = tmp_path / "l.jsonl"
    log.write_bytes(b'{"message": "x"}\n' * 400_000)
    started = time.monotonic()
    text = bundle._redacted_log_tail(log, bundle._STALL_LOG_TAIL_BYTES, yield_gil=True)
    assert text.count("\n") > 100_000
    assert time.monotonic() - started < 10
