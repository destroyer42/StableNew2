"""The generation dispatch and its poll thread, characterized before CODE-HEALTH slice 8 moved them.

Everything is driven through ``Pipeline`` and the ``src.pipeline.executor`` module names, so the same file runs on the
code before and after the move. The real poll thread runs against a fake clock that only a progress poll advances, so
the stall, interrupt and restart times are exact and no test sleeps.
"""

from __future__ import annotations

import logging
import threading
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from src.api.client import ProgressInfo
from src.api.types import GenerateError, GenerateErrorCode, GenerateOutcome, GenerateResult
from src.controller.runtime_state import CancellationError
from src.pipeline.executor import EXTERNAL_WEBUI_STALL_ACTION_REQUIRED, Pipeline, PipelineStageError
from src.utils import StructuredLogger

PAYLOAD = {"prompt": "a lighthouse", "steps": 20}
SAFETY_TIMEOUT = 10.0


class _Token:
    def __init__(self) -> None:
        self.cancelled = False

    def is_cancelled(self) -> bool:
        return self.cancelled


class _Rig:
    """A WebUI client, its process manager and the clock, writing one ordered event list."""

    def __init__(self, *, owned: bool = True, post_succeeds: bool = False) -> None:
        self.now = 0.0
        self.owned = owned
        self.post_succeeds = post_succeeds
        self.events: list[tuple[str, float, str]] = []
        self.statuses: list[dict[str, Any]] = []
        self.posted = threading.Event()
        self.release = threading.Event()
        self.release_on_interrupt = False
        self.on_poll: Any = None
        self.poll_threads: set[threading.Thread] = set()

    def _note(self, name: str) -> None:
        worker = threading.current_thread().name.startswith("progress_poll")
        self.events.append((name, self.now, "poll" if worker else "caller"))

    # -- client
    def generate_images(self, *, stage: str, payload: dict[str, Any]) -> GenerateOutcome:
        self._note("post")
        self.posted.set()
        assert self.release.wait(SAFETY_TIMEOUT), "the POST was never released"
        self._note("post-returned")
        if self.post_succeeds:
            return GenerateOutcome(
                result=GenerateResult(images=["image"], info={}, stage=stage, timings={})
            )
        return GenerateOutcome(
            error=GenerateError(
                code=GenerateErrorCode.OUTCOME_UNKNOWN, message="connection broke", stage=stage
            )
        )

    def get_progress(self, *, skip_current_image: bool = True) -> ProgressInfo:
        assert skip_current_image is True
        assert self.posted.wait(SAFETY_TIMEOUT), "polled, but no POST was made"
        self.poll_threads.add(threading.current_thread())
        if not self.release.is_set():
            self.now += 1.0
        if self.on_poll:
            self.on_poll()
        return ProgressInfo(0.5, None, 10, 20, None, {"job_timestamp": "one"})

    def interrupt(self) -> bool:
        self._note("interrupt")
        if self.release_on_interrupt:
            self.release.set()
        return True

    # -- process manager
    @property
    def owns_process(self) -> bool:
        return self.owned

    def is_running(self) -> bool:
        return self.owned

    def restart_webui(self, **kwargs: Any) -> bool:
        assert kwargs == {"wait_ready": True, "max_attempts": 1}
        self._note("restart")
        self.release.set()
        return True

    def get_recent_output_tail(self) -> None:
        return None

    # -- status sink
    def status(self, data: dict[str, Any]) -> None:
        self.statuses.append(dict(data))
        if data.get("event") == EXTERNAL_WEBUI_STALL_ACTION_REQUIRED:
            self._note("action-required")
            self.release.set()

    def reset(self) -> None:
        self.now = 0.0
        self.events.clear()
        self.posted.clear()
        self.release.clear()


def _pipeline(monkeypatch: pytest.MonkeyPatch, rig: _Rig) -> Pipeline:
    pipeline = Pipeline(rig, Mock(spec=StructuredLogger), status_callback=rig.status)  # type: ignore[arg-type]
    pipeline._current_job_id = "ch8-job"
    pipeline._current_stage_chain = ["txt2img", "upscale"]
    pipeline._ensure_webui_true_ready = Mock()  # type: ignore[method-assign]
    pipeline._check_webui_health_before_stage = Mock()  # type: ignore[method-assign]
    # Patched after construction, as the existing tests do: every name must be read at call time.
    executor = "src.pipeline.executor."
    monkeypatch.setattr(executor + "time", SimpleNamespace(monotonic=lambda: rig.now))
    monkeypatch.setattr(executor + "PROGRESS_STALL_THRESHOLD_SEC", 5.0)
    monkeypatch.setattr(executor + "STALL_INTERRUPT_THRESHOLD_SEC", 10.0)
    monkeypatch.setattr(executor + "STALL_INTERRUPT_THRESHOLD_BY_STAGE", {"img2img": 7.0})
    monkeypatch.setattr(executor + "POST_INTERRUPT_STALL_GRACE_SEC", 30.0)
    monkeypatch.setattr(executor + "get_global_webui_process_manager", lambda: rig)
    return pipeline


def _generate(pipeline: Pipeline, stage: str = "txt2img", **kwargs: Any) -> dict[str, Any] | None:
    return pipeline._generate_images_with_progress(
        stage, dict(PAYLOAD), poll_interval=0.0, **kwargs
    )


@pytest.mark.parametrize("post_succeeds", [False, True])
@pytest.mark.parametrize(("stage", "interrupted_at"), [("txt2img", 11.0), ("img2img", 8.0)])
def test_stall_then_interrupt_then_restart_from_the_poll_thread(
    monkeypatch, stage: str, interrupted_at: float, post_succeeds: bool
) -> None:
    rig = _Rig(post_succeeds=post_succeeds)
    pipeline = _pipeline(monkeypatch, rig)

    with pytest.raises(PipelineStageError) as raised:
        _generate(pipeline, stage)

    # First progress at 1 s; the hard threshold counts from there, the grace from the interrupt.
    restarted_at = interrupted_at + 30.0
    assert rig.events == [
        ("post", rig.events[0][1], "caller"),
        ("interrupt", interrupted_at, "poll"),
        ("restart", restarted_at, "poll"),
        ("post-returned", restarted_at, "caller"),
    ]
    assert raised.value.error.code is GenerateErrorCode.OUTCOME_UNKNOWN
    if post_succeeds:  # a picture that arrives after the restart is still not trusted
        assert raised.value.error.details == {
            "recovery_classification": "managed_generation_stall",
            "request_may_have_executed": True,
        }
    assert rig.poll_threads and not any(thread.is_alive() for thread in rig.poll_threads)


def test_the_stall_state_does_not_reach_the_next_request(monkeypatch, caplog) -> None:
    rig = _Rig()
    pipeline = _pipeline(monkeypatch, rig)

    def unknown_outcome_lines() -> list[str]:
        return [r.getMessage() for r in caplog.records if "outcome is unknown" in r.getMessage()]

    with caplog.at_level(logging.WARNING), pytest.raises(PipelineStageError):
        _generate(pipeline)
    assert ["recovery_already_in_progress=True" in line for line in unknown_outcome_lines()] == [
        True
    ]

    caplog.clear()
    rig.reset()
    rig.on_poll = (
        rig.release.set
    )  # the second request fails at its first poll, long before any stall
    with caplog.at_level(logging.WARNING), pytest.raises(PipelineStageError):
        _generate(pipeline)
    assert ["recovery_already_in_progress=False" in line for line in unknown_outcome_lines()] == [
        True
    ]
    assert [name for name, _, _ in rig.events] == ["post", "post-returned"]


def test_external_stall_asks_for_action_and_never_restarts(monkeypatch) -> None:
    rig = _Rig(owned=False)
    pipeline = _pipeline(monkeypatch, rig)
    pipeline._current_stage_index = 1
    pipeline._current_actual_seed = 42

    with pytest.raises(PipelineStageError):
        _generate(pipeline)

    assert [event for event in rig.events if event[2] == "poll"] == [
        ("interrupt", 11.0, "poll"),
        ("action-required", 41.0, "poll"),
    ]
    base = {
        "job_id": "ch8-job",
        "current_stage": "txt2img",
        "stage_index": 1,
        "total_stages": 2,
        "progress": 0.5,
        "started_at": None,
        "actual_seed": 42,
        "current_step": 10,
        "total_steps": 20,
    }
    assert rig.statuses[0] == {**base, "stage_detail": None, "eta_seconds": 0.0}
    [action] = [status for status in rig.statuses if "event" in status]
    assert action == {
        **base,
        "event": EXTERNAL_WEBUI_STALL_ACTION_REQUIRED,
        "stage_detail": "external_webui_stall_action_required",
        "eta_seconds": None,
        "seconds_since_meaningful_progress": 40.0,
        "interrupt_sent": True,
        "interrupt_timestamp": 11.0,
        "grace_elapsed": 30.0,
        "recovery_mode": "external_manual",
        "action": "Restart or stop the external A1111 instance, then restore readiness.",
    }


def test_cancel_during_the_post_interrupts_once_and_stops_polling(monkeypatch) -> None:
    rig = _Rig(post_succeeds=True)
    rig.release_on_interrupt = True
    pipeline = _pipeline(monkeypatch, rig)
    token = _Token()

    def cancel_at_three_seconds() -> None:
        token.cancelled = rig.now >= 3.0

    rig.on_poll = cancel_at_three_seconds
    with pytest.raises(CancellationError, match="Cancelled during txt2img generation"):
        _generate(pipeline, cancel_token=token)

    assert rig.events[1:] == [("interrupt", 3.0, "poll"), ("post-returned", 3.0, "caller")]

    # The cancelled token belongs to that request only.
    rig.reset()
    rig.on_poll = rig.release.set
    assert _generate(pipeline) == {
        "images": ["image"],
        "info": {},
        "stage": "txt2img",
        "timings": {},
    }


def test_cancel_before_dispatch_starts_neither_post_nor_poll(monkeypatch) -> None:
    rig = _Rig()
    pipeline = _pipeline(monkeypatch, rig)
    poll_loop = Mock()
    pipeline._poll_progress_loop = poll_loop  # type: ignore[method-assign]
    token = _Token()
    token.cancelled = True

    with pytest.raises(CancellationError, match="Cancelled during txt2img dispatch"):
        _generate(pipeline, cancel_token=token)

    assert rig.events == []
    poll_loop.assert_not_called()


def test_cancel_during_the_readiness_checks_sends_no_post(monkeypatch) -> None:
    rig = _Rig()
    pipeline = _pipeline(monkeypatch, rig)
    token = _Token()

    def cancel_while_checking(_stage: str) -> None:
        token.cancelled = True
        rig.posted.set()  # let a poll that already started come back

    pipeline._check_webui_health_before_stage = cancel_while_checking  # type: ignore[method-assign]
    with pytest.raises(CancellationError, match="Cancelled during txt2img request"):
        _generate(pipeline, cancel_token=token)

    assert "post" not in [name for name, _, _ in rig.events]


def test_a_failing_poll_is_logged_once_and_the_picture_still_arrives(monkeypatch, caplog) -> None:
    rig = _Rig(post_succeeds=True)
    pipeline = _pipeline(monkeypatch, rig)
    polls: list[int] = []

    def fail_three_times() -> None:
        polls.append(1)
        if len(polls) >= 3:
            rig.release.set()
        raise RuntimeError("no progress")

    rig.on_poll = fail_three_times
    with caplog.at_level(logging.WARNING):
        result = _generate(pipeline)

    assert result is not None and result["images"] == ["image"]
    failures = [r for r in caplog.records if r.getMessage().startswith("Progress polling failed")]
    assert [(r.name, r.getMessage()) for r in failures] == [
        (
            "src.pipeline.executor",
            "Progress polling failed for job ch8-job; cancel and stall handling may not act while this lasts",
        )
    ]


def test_a_direct_request_after_a_cancelled_or_stalled_one_starts_clean(
    monkeypatch, caplog
) -> None:
    """The upscale stage calls ``_generate_images`` directly, so only the teardown can clear the earlier state."""

    rig = _Rig()
    pipeline = _pipeline(monkeypatch, rig)
    token = _Token()
    with pytest.raises(PipelineStageError):  # stalls, and WebUI is restarted
        _generate(pipeline, cancel_token=token)
    token.cancelled = True  # a late cancel of the finished request

    caplog.clear()
    rig.reset()
    rig.release.set()
    with caplog.at_level(logging.WARNING), pytest.raises(PipelineStageError):
        pipeline._generate_images("img2img", dict(PAYLOAD))

    assert [name for name, _, _ in rig.events] == ["post", "post-returned"]
    [line] = [r.getMessage() for r in caplog.records if "outcome is unknown" in r.getMessage()]
    assert "recovery_already_in_progress=False" in line
