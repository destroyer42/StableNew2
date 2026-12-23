"""AUDIT-14: a hung shutdown ends the process by default, and only after the job repository has had its bounded time to close.

The first half drives ``watch_shutdown`` with a fake clock and fake threads. The second half uses the real
``shutdown_app`` path over a real queue stack with a worker that ignores cancellation. ``os._exit`` is always a fake.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.controller.app_controller_services import shutdown_coordinator as coordinator
from src.queue.job_model import JobStatus
from src.queue.job_repository import JobRepository
from src.utils.dispatch_marks import note_sent
from tests.controller.test_shutdown_quiescence_140 import (
    Harness,
    _quiescent,
    _shorten_quiesce_timeout,
    _start_active_job,
    _wait_until,
)

HARD_EXIT = "STABLENEW_HARD_EXIT_ON_SHUTDOWN_HANG"
DELAY = "STABLENEW_SHUTDOWN_WATCHDOG_DELAY"


@pytest.fixture(autouse=True)
def _default_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The suite pins the hard exit off; these tests want what the app does with neither variable set."""
    monkeypatch.delenv(HARD_EXIT, raising=False)
    monkeypatch.delenv(DELAY, raising=False)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


class Finished:
    """``_shutdown_finished``: says whether ``shutdown_app`` returned, and moves the clock to when it did."""

    def __init__(self, clock: Clock, *, returns_after: float | None) -> None:
        self.clock = clock
        self.returns_after = returns_after
        self.waited: list[float] = []

    def wait(self, timeout: float) -> bool:
        self.waited.append(timeout)
        returned = self.returns_after is not None and self.returns_after <= timeout
        self.clock.now += self.returns_after if returned else timeout
        return returned


class FakeWorker:
    def __init__(self, name: str, *, daemon: bool = False) -> None:
        self.name = name
        self.daemon = daemon

    def is_alive(self) -> bool:
        return True


class Watched:
    """A controller as the watchdog sees it, recording what the watchdog does in order."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        returns_after: float | None = None,
        completed: bool = False,
        workers: tuple[FakeWorker, ...] = (),
        close_error: Exception | None = None,
    ) -> None:
        self.events: list[str] = []
        self.clock = Clock()
        self.finished = Finished(self.clock, returns_after=returns_after)

        def close() -> None:
            if close_error is not None:
                raise close_error
            self.events.append("close")

        def spawn(run, *, phase: str):
            run()
            return SimpleNamespace(join=lambda timeout: None)

        watchdog, main = FakeWorker("ShutdownWatchdog", daemon=True), FakeWorker("MainThread")
        monkeypatch.setattr(coordinator, "time", self.clock)
        monkeypatch.setattr(
            coordinator,
            "threading",
            SimpleNamespace(
                current_thread=lambda: watchdog,
                main_thread=lambda: main,
                enumerate=lambda: [main, watchdog, *workers],
            ),
        )
        monkeypatch.setattr(coordinator, "active_persistence_thread", lambda: None)
        monkeypatch.setattr(coordinator, "shutdown_persistence_worker", self._record("drain"))
        monkeypatch.setattr(coordinator, "release_owned_comfy", self._record("comfy"))
        monkeypatch.setattr(
            coordinator,
            "log_worker_stacks",
            lambda stuck, **_: self.events.append("stacks:" + ",".join(t.name for t, _r in stuck)),
        )
        monkeypatch.setattr(
            coordinator.os, "_exit", lambda code: self.events.append(f"exit:{code}")
        )
        self.controller = SimpleNamespace(
            _shutdown_finished=self.finished,
            _shutdown_completed=completed,
            _shutdown_phase="cancellation",
            _shutdown_webui=self._record("webui"),
            _thread_registry=SimpleNamespace(spawn_shutdown_step=spawn),
            job_service=SimpleNamespace(
                history_store=SimpleNamespace(close=close),
                job_queue=SimpleNamespace(requeued_on_close=None),
                runner=SimpleNamespace(current_job=None, active_worker_threads=lambda: ()),
            ),
        )

    def _record(self, label: str):
        return lambda *_args, **_kwargs: self.events.append(label)

    def watch(self) -> list[str]:
        coordinator.watch_shutdown(self.controller)
        return self.events


def test_a_shutdown_that_never_returns_logs_closes_releases_and_exits_in_that_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    watched = Watched(monkeypatch, workers=(FakeWorker("stuck"),))

    assert watched.watch() == [
        "stacks:MainThread,stuck",
        "close",
        "drain",
        "comfy",
        "webui",
        "exit:1",
    ]
    assert watched.finished.waited == [16.0]


def test_the_variable_turns_the_exit_off_and_the_stacks_are_still_logged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(HARD_EXIT, "0")
    watched = Watched(monkeypatch, workers=(FakeWorker("stuck"),))

    assert watched.watch() == ["stacks:MainThread,stuck"]


def test_a_completed_shutdown_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    watched = Watched(monkeypatch, returns_after=2.0, completed=True, workers=(FakeWorker("x"),))

    assert watched.watch() == []
    assert watched.clock.slept == []


def test_an_incomplete_shutdown_gets_until_the_deadline_and_then_exits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    watched = Watched(monkeypatch, returns_after=10.0, workers=(FakeWorker("stuck"),))

    events = watched.watch()

    assert watched.clock.slept == [6.0]
    assert events[:3] == ["drain", "stacks:stuck", "close"]
    assert events[-1] == "exit:1"


def test_an_incomplete_shutdown_that_holds_nothing_open_ends_by_itself(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    watched = Watched(monkeypatch, returns_after=10.0, workers=(FakeWorker("d", daemon=True),))

    assert watched.watch() == ["drain"]


def test_a_close_that_raises_still_ends_in_the_exit(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    watched = Watched(
        monkeypatch,
        workers=(FakeWorker("stuck"),),
        close_error=sqlite3.OperationalError("disk I/O error"),
    )

    with caplog.at_level(logging.ERROR):
        assert watched.watch() == ["stacks:MainThread,stuck", "drain", "comfy", "webui", "exit:1"]

    assert "NOT closed before the forced exit: the close failed (OperationalError)" in caplog.text


def test_a_close_step_that_cannot_start_still_ends_in_the_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_thread(_run, *, phase: str):
        raise RuntimeError("can't start new thread")

    watched = Watched(monkeypatch, workers=(FakeWorker("stuck"),))
    watched.controller._thread_registry.spawn_shutdown_step = no_thread

    assert watched.watch() == ["stacks:MainThread,stuck", "exit:1"]


@pytest.mark.parametrize(("delay", "waited"), [("0.1", 16.0), ("60", 60.0)])
def test_the_delay_variable_can_only_give_the_shutdown_more_time(
    monkeypatch: pytest.MonkeyPatch, delay: str, waited: float
) -> None:
    monkeypatch.setenv(DELAY, delay)
    watched = Watched(monkeypatch, returns_after=1.0, completed=True)

    watched.watch()

    assert watched.finished.waited == [waited]


# --- the real shutdown path ----------------------------------------------------------------------


@pytest.fixture
def hung(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A finished ``shutdown_app`` whose job ignored cancellation: its worker is still inside job A."""
    monkeypatch.setattr(threading, "excepthook", lambda _args: None)  # late writes after the close
    monkeypatch.setenv(HARD_EXIT, "0")  # the real watchdog of this shutdown only observes
    _shorten_quiesce_timeout(monkeypatch, 0.3)
    built = Harness(tmp_path, ignore_cancel=True)
    try:
        _start_active_job(built)
        built.controller.shutdown_app("hung-14")
        built.controller._shutdown_watchdog_thread.join(5.0)
        assert built.repository.close_calls == 0
        monkeypatch.delenv(HARD_EXIT)
        yield built
    finally:
        built.cleanup()


def _record_exit(monkeypatch: pytest.MonkeyPatch, built: Harness) -> list[tuple[int, bool]]:
    """Fake ``os._exit`` that notes whether the repository's connection was already closed."""
    exits: list[tuple[int, bool]] = []

    def fake_exit(code: int) -> None:
        try:
            built.repository._connection.execute("SELECT 1")
        except sqlite3.ProgrammingError:
            exits.append((code, True))
        else:
            exits.append((code, False))

    monkeypatch.setattr(coordinator.os, "_exit", fake_exit)
    monkeypatch.setattr(coordinator, "time", Clock())
    return exits


@pytest.mark.parametrize(
    ("sent", "status", "action"),
    [
        (True, JobStatus.FAILED, "restart_interrupted_action_required"),
        (False, JobStatus.QUEUED, "requeued_after_crash"),
    ],
    ids=["sent-to-an-external-backend", "nothing-sent"],
)
def test_a_hung_job_is_recorded_exactly_as_a_crash_records_it(
    hung: Harness,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    sent: bool,
    status: JobStatus,
    action: str,
) -> None:
    if sent:
        note_sent(lambda: False)
    exits = _record_exit(monkeypatch, hung)

    with caplog.at_level(logging.WARNING):
        coordinator.watch_shutdown(hung.controller)

    assert exits == [(1, True)], "the process must end once, after the repository was closed"
    messages = [record.getMessage() for record in caplog.records]
    stacks = next(i for i, text in enumerate(messages) if "role=queue execution" in text)
    closing = next(i for i, text in enumerate(messages) if "Closing the job repository" in text)
    assert stacks < closing
    assert hung.status("A") is JobStatus.RUNNING

    hung.release["A"].set()  # a late result cannot change the record: the database is closed
    _wait_until(lambda: _quiescent(hung.runner))
    next_start = JobRepository(hung.path)
    try:
        assert next_start.recover_interrupted_jobs() == 1
        job = next_start.get_job_model("A")
        assert job.status is status
        assert job.execution_metadata.last_control_action == action
        assert job.execution_metadata.interrupt.interruptions == 1
        assert (job.started_at is not None) is sent
        assert [next_start.get_job_model(j).status for j in "BC"] == [JobStatus.QUEUED] * 2
    finally:
        next_start.close()


def test_a_job_whose_worker_returned_stays_re_queued(
    hung: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    hung.release["A"].set()
    _wait_until(lambda: _quiescent(hung.runner))
    release = threading.Event()
    elsewhere = threading.Thread(target=release.wait, name="stuck-elsewhere", daemon=False)
    elsewhere.start()
    exits = _record_exit(monkeypatch, hung)
    try:
        coordinator.watch_shutdown(hung.controller)
    finally:
        release.set()
        elsewhere.join(5.0)

    assert exits == [(1, True)]
    assert hung.status("A") is JobStatus.QUEUED


@pytest.fixture
def held_lock(hung: Harness):
    """Another thread holds the repository lock, inside a write it has not committed, until ``release`` is set."""
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with hung.repository.transaction() as connection:
            connection.execute("UPDATE jobs SET priority = 99 WHERE job_id = 'B'")
            held.set()
            release.wait(30.0)
            raise RuntimeError("the process ended here")

    holder = threading.Thread(target=hold, name="lock-holder", daemon=True)
    holder.start()
    assert held.wait(5.0)
    yield release
    release.set()
    holder.join(5.0)


def _watch_with_a_limit(built: Harness) -> bool:
    """Whether ``watch_shutdown`` came back; it runs aside, so a wait without a limit fails instead of hanging."""
    watching = threading.Thread(
        target=coordinator.watch_shutdown, args=(built.controller,), daemon=True
    )
    watching.start()
    watching.join(10.0)
    return not watching.is_alive()


def test_a_repository_lock_that_is_never_released_does_not_stop_the_exit(
    hung: Harness,
    held_lock: threading.Event,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    exits = _record_exit(monkeypatch, hung)
    monkeypatch.setattr(coordinator, "FORCED_EXIT_LOCK_SECONDS", 0.05, raising=False)

    with caplog.at_level(logging.ERROR):
        assert _watch_with_a_limit(hung), "the forced exit waited for the lock without a limit"

    assert exits == [(1, False)]
    assert "NOT closed before the forced exit: its lock was still held" in caplog.text


def test_a_lock_that_comes_free_within_the_limit_still_closes_normally(
    hung: Harness, held_lock: threading.Event, monkeypatch: pytest.MonkeyPatch
) -> None:
    exits = _record_exit(monkeypatch, hung)
    threading.Timer(0.1, held_lock.set).start()

    assert _watch_with_a_limit(hung)

    assert exits == [(1, True)]
    assert hung.status("A") is JobStatus.RUNNING  # found as interrupted at the next start


def test_a_close_that_hangs_with_the_lock_does_not_stop_the_exit(
    hung: Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    exits = _record_exit(monkeypatch, hung)
    monkeypatch.setattr(coordinator, "FORCED_EXIT_LOCK_SECONDS", 0.05, raising=False)
    monkeypatch.setattr(coordinator, "FORCED_EXIT_CLOSE_SECONDS", 0.05, raising=False)
    release = threading.Event()
    monkeypatch.setattr(
        hung.repository, "close_leaving_interrupted", lambda _job: release.wait(30.0)
    )
    try:
        with caplog.at_level(logging.ERROR):
            assert _watch_with_a_limit(hung), "the forced exit waited for the close without a limit"
    finally:
        release.set()

    assert exits == [(1, False)]
    assert "NOT closed before the forced exit: the close did not finish" in caplog.text
