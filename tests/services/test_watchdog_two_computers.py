"""FARM-2C-3: a stuck job on one computer is noticed while the other computer works. Fake clock, fake Mac, no waiting."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.queue.job_model import JobStatus
from src.queue.mac_hold_watch import STALL_SECONDS, MacHoldWatch
from src.queue.serial_attempt_repository import advance_attempt, read_attempt
from src.queue.two_slots import LOCAL, MAC
from src.services import watchdog_system_v2
from src.services.watchdog_system_v2 import SystemWatchdogV2
from tests.queue.test_two_slot_cancel import project, send
from tests.queue.test_two_slots import (  # noqa: F401 - ``ready`` is a fixture, and ``farm`` asks for it by this name
    Farm,
    begin,
    claim,
    ready,
)
from tests.queue.test_two_slots import farm as _farm  # noqa: F401 - the fixture

STEP = 5.0
LIMIT = SystemWatchdogV2.RUNNER_STALL_S


class Room:
    """The watchdog beside a queue whose two slots are claimed by hand, on one fake clock."""

    def __init__(self, farm: Farm, monkeypatch: pytest.MonkeyPatch) -> None:
        self.farm = farm
        self.now = 10_000.0
        self.reports: list[dict[str, Any]] = []
        farm.queue.serial_routes.watch = MacHoldWatch(clock=lambda: self.now)
        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=lambda _seconds: None)
        monkeypatch.setattr(watchdog_system_v2, "time", clock)
        self.app = SimpleNamespace(
            last_runner_activity_ts=self.now,
            _last_runtime_status=None,
            app_state=SimpleNamespace(running_job=None),
            job_service=SimpleNamespace(
                job_queue=farm.queue, runner=SimpleNamespace(running_jobs=farm.queue.running_jobs)
            ),
            has_running_jobs=lambda: bool(farm.queue.running_jobs()),
        )
        self.watchdog = SystemWatchdogV2(self.app, self, comfy_manager_getter=lambda: None)

    def build_async(self, *, reason: str, context: dict[str, Any], on_done: Any, **_: Any) -> None:
        self.reports.append({"reason": reason, "at": self.now, **context})
        on_done()

    def pc_status(self, job_id: str, step: int) -> None:
        self.app._last_runtime_status = SimpleNamespace(
            job_id=job_id,
            current_stage="txt2img",
            stage_detail=None,
            current_step=step,
            progress=0.0,
        )

    def pass_time(self, seconds: float, each: Any = lambda: None) -> None:
        end = self.now + seconds
        while self.now < end:
            self.now += STEP
            each()
            self.watchdog._check()

    def mac_moves(self) -> None:
        """The Mac's record gets a new revision, as after each step of a real route."""
        self.farm.queue.serial_routes.watch.observe({"mac1": (None, ("attempt_1", self.now))})


@pytest.fixture
def room(_farm: Farm, monkeypatch: pytest.MonkeyPatch) -> Iterator[Room]:  # noqa: F811
    yield Room(_farm, monkeypatch)


def mac_has_it(farm: Farm, name: str = "mac1") -> None:
    assert claim(farm.queue, MAC) == name
    begin(farm, name)
    send(farm, name)


def lines(caplog: pytest.LogCaptureFixture, job_id: str) -> list[str]:
    return [text for text in caplog.messages if text.startswith("MAC_") and job_id in text]


# The PC's job is stuck ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("with_mac", [False, True])
def test_a_stuck_pc_job_is_noticed_while_the_macs_job_makes_progress(
    room: Room, with_mac: bool
) -> None:
    """In the same time as with one job, and only the PC's job is named."""
    room.farm.on().add("mac1", "pc1")
    if with_mac:
        mac_has_it(room.farm)
    assert claim(room.farm.queue) == "pc1"
    room.pc_status("pc1", step=3)
    begun = room.now
    room.pass_time(LIMIT + 60, room.mac_moves if with_mac else lambda: None)
    assert [(item["reason"], item["job_id"]) for item in room.reports] == [
        ("queue_runner_stall", "pc1")
    ]
    # The first look comes one step after the start; the limit counts from there.
    assert room.reports[0]["at"] == begun + 2 * STEP + LIMIT
    assert room.reports[0]["execution_owner_job_id"] == "pc1"
    assert room.farm.running() == (["mac1", "pc1"] if with_mac else ["pc1"])


def test_a_pc_job_that_moves_is_no_stall_and_neither_is_an_idle_pc(room: Room) -> None:
    room.farm.on().add("mac1", "pc1")
    mac_has_it(room.farm)
    room.pass_time(3 * LIMIT)
    assert room.reports == []
    assert claim(room.farm.queue) == "pc1"
    room.pass_time(3 * LIMIT, lambda: room.pc_status("pc1", step=int(room.now)))
    assert room.reports == []


def test_a_report_never_names_the_macs_job_as_the_pcs(room: Room) -> None:
    """The queue has the PC's row and the runner does not hold it yet: the panel's one row may be the Mac's."""
    room.farm.on().add("mac1", "pc1")
    mac_has_it(room.farm)
    assert claim(room.farm.queue) == "pc1"
    mac = next(job for job in room.farm.queue.running_jobs() if job.job_id == "mac1")
    room.app.job_service.runner.running_jobs = lambda: [mac]
    room.app.job_service.running_jobs = room.farm.queue.running_jobs
    room.app.app_state.running_job = mac
    room.pass_time(LIMIT + 60)
    assert [item["job_id"] for item in room.reports] == [None]


# The Mac's job is stuck ---------------------------------------------------------------------------------------------


def test_a_stuck_mac_job_is_reported_once_while_the_pc_works(
    room: Room, caplog: pytest.LogCaptureFixture
) -> None:
    """The PC's activity neither hides it nor hurries it, and the report changes nothing."""
    farm = room.farm
    farm.on().add("mac1", "mac2", "pc1")
    mac_has_it(farm)
    assert claim(farm.queue) == "pc1"
    busy = lambda: room.pc_status("pc1", step=int(room.now))  # noqa: E731
    with caplog.at_level(logging.WARNING):
        room.pass_time(STALL_SECONDS - 2 * STEP, busy)
        assert lines(caplog, "mac1") == []
        room.pass_time(STALL_SECONDS, busy)
    assert len(lines(caplog, "mac1")) == 1 and "has not moved" in lines(caplog, "mac1")[0]
    assert room.reports == []  # no stall of this PC
    assert farm.running() == ["mac1", "pc1"] and claim(farm.queue, MAC) is None
    for number in range(2, 5):
        farm.queue.mark_completed(f"pc{number - 1}", {"success": True})
        farm.add(f"pc{number}")
        assert claim(farm.queue) == f"pc{number}"  # never mac1 or mac2


def test_a_mac_job_that_moves_is_not_reported(room: Room, caplog: pytest.LogCaptureFixture) -> None:
    room.farm.on().add("mac1")
    mac_has_it(room.farm)
    with caplog.at_level(logging.WARNING):
        room.pass_time(3 * STALL_SECONDS, room.mac_moves)
    assert lines(caplog, "mac1") == []


def test_a_mac_job_that_never_got_an_attempt_is_reported_once_too(
    room: Room, caplog: pytest.LogCaptureFixture
) -> None:
    """Its thread hangs or failed before the attempt was stored: only the running row says that it is there."""
    farm = room.farm
    farm.on().add("mac1", "pc1")
    assert claim(farm.queue, MAC) == "mac1" and claim(farm.queue, LOCAL) == "pc1"
    busy = lambda: room.pc_status("pc1", step=int(room.now))  # noqa: E731
    with caplog.at_level(logging.WARNING):
        room.pass_time(STALL_SECONDS - 2 * STEP, busy)
        assert lines(caplog, "mac1") == []
        room.pass_time(STALL_SECONDS, busy)
    assert len(lines(caplog, "mac1")) == 1 and "nothing was sent" in lines(caplog, "mac1")[0]
    assert room.reports == [] and farm.running() == ["mac1", "pc1"]
    farm.queue.mark_completed("mac1", {"success": True})
    farm.add("mac2")
    assert claim(farm.queue, MAC) == "mac2"
    with caplog.at_level(logging.WARNING):
        room.pass_time(STALL_SECONDS - 2 * STEP, busy)
    assert lines(caplog, "mac2") == []  # each job has its own age


def test_a_prepared_attempt_counts_from_its_own_last_move(
    room: Room, caplog: pytest.LogCaptureFixture
) -> None:
    farm = room.farm
    farm.on().add("mac1")
    assert claim(farm.queue, MAC) == "mac1"
    begin(farm, "mac1")
    project(farm)
    with caplog.at_level(logging.WARNING):
        room.pass_time(STALL_SECONDS - STEP)
        advance_attempt(farm.repo, read_attempt(farm.repo, "mac1"))
        project(farm)
        room.pass_time(STALL_SECONDS - STEP)
        assert lines(caplog, "mac1") == []
        room.pass_time(2 * STEP)
    assert len(lines(caplog, "mac1")) == 1
    assert farm.status("mac1") is JobStatus.RUNNING


def test_the_watchdog_lives_without_a_queue(tmp_path: Path) -> None:
    watchdog = SystemWatchdogV2(SimpleNamespace(), None, comfy_manager_getter=lambda: None)
    watchdog._check()
    watchdog.app.job_service = SimpleNamespace(job_queue=object())
    watchdog._mac_slot.observe(0.0, watchdog.app.job_service)
