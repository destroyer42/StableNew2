"""FARM-2C-3: the cases of the two-slot design that had no test of their own.

A cancel at the very moment of the publication, a lost graphics card while the Mac works, and a program that knows only
one slot on a database that two slots have used.
"""

from __future__ import annotations

import random
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from src.queue import two_slots
from src.queue.job_model import JobStatus
from src.queue.job_queue import JobQueue
from src.queue.two_slots import MAC, SETTING
from src.utils.gpu_device_health import HostGpuState
from tests.queue.test_two_slot_cancel import send
from tests.queue.test_two_slots import DEADLINE, Farm, begin, claim, ready, until  # noqa: F401
from tests.queue.test_two_slots import farm as _farm  # noqa: F401 - the fixture
from tests.queue.two_slot_faults import FINAL, App, Ledger, World


@pytest.fixture
def farm(_farm: Farm) -> Farm:  # noqa: F811
    return _farm


class Both:
    """The whole application with one job at work on each computer; the Mac has its job."""

    def __init__(self, path: Path) -> None:
        self.world, self.ledger = World(random.Random(1)), Ledger()
        self.app = App(path, self.world, self.ledger)
        self.app.on()
        self.app.add("pc1", "pc2", "mac1", "mac2")
        self.world.let("mac1:prepare")
        self.world.let("mac1:send")
        self.app.begin()
        until(lambda: self.world.pc_ran["pc1"] == 1 and self.world.sent["mac1"] == 1)

    def ends(self, name: str) -> list[JobStatus]:
        return [state for state in self.ledger.states[name] if state in FINAL]


@pytest.fixture
def both(tmp_path: Path, ready: None) -> Iterator[Both]:  # noqa: F811
    made = Both(tmp_path / "jobs.sqlite3")
    yield made
    made.world.open.set()
    made.app.close()


def elsewhere(call: Callable[[], Any]) -> threading.Thread:
    thread = threading.Thread(target=call)
    thread.start()
    return thread


@pytest.mark.parametrize("moment", ["finished, not published", "inside the commit"])
def test_cancel_local_during_publish(
    both: Both, monkeypatch: pytest.MonkeyPatch, moment: str
) -> None:
    app = both.app
    cancels: list[threading.Thread] = []

    def cancel() -> None:
        cancels.append(elsewhere(lambda: app.jobs.cancel_current(job_id="pc1")))

    if moment == "inside the commit":
        commit = app.repo._apply_transition

        def slow(connection: Any, job: Any, status: JobStatus, **more: Any) -> Any:
            if job.job_id == "pc1" and status is JobStatus.COMPLETED:
                cancel()  # it meets the queue's lock and goes on after the commit
            return commit(connection, job, status, **more)

        monkeypatch.setattr(app.repo, "_apply_transition", slow)
    else:

        def finished(name: str) -> None:
            if name == "pc1":
                cancel()
                cancels[0].join(DEADLINE)

        both.world.at_pc_end = finished
    both.world.let("pc1")
    until(lambda: bool(both.ends("pc1")) and bool(cancels))
    cancels[0].join(DEADLINE)
    assert both.ends("pc1") == [app.status("pc1")]
    expected = JobStatus.COMPLETED if moment == "inside the commit" else JobStatus.CANCELLED
    assert app.status("pc1") is expected
    assert "mac1" in app.running() and both.ends("mac1") == []
    both.world.let("mac1")
    until(lambda: app.done("mac1"))


@pytest.mark.parametrize("moment", ["before", "after"])
def test_cancel_mac_during_publish(both: Both, moment: str) -> None:
    """The receipt is here. The job is published once and is never "cancelled" with a picture."""
    app = both.app

    def cancel(now: str) -> None:
        if now == moment:
            thread = elsewhere(lambda: app.jobs.cancel_current(job_id="mac1"))
            thread.join(DEADLINE)
            assert not thread.is_alive()

    both.world.at_mac_end = cancel
    both.world.let("mac1")
    until(lambda: app.status("mac1") is JobStatus.COMPLETED)
    until(lambda: "mac2" in app.running())  # the Mac's slot goes on
    assert both.ends("mac1") == [JobStatus.COMPLETED] and both.world.sent["mac1"] == 1
    assert "pc1" in app.running() and both.world.pc_ran == {"pc1": 1}


def test_a_lost_card_holds_the_pc_and_the_mac_goes_on(both: Both) -> None:
    """From the failed job over the driver's answer to the hold; ``quarantine_leaves_mac`` has only the hold."""
    app, world = both.app, both.world
    world.card = HostGpuState.DEVICE_LOST
    world.lost.add("pc1")
    world.let("pc1")
    until(app.queue.is_gpu_quarantined)
    until(lambda: "pc1" not in app.running())
    world.let("mac1")
    until(lambda: app.done("mac1") and app.running() == ["mac2"])
    for step in ("mac2:prepare", "mac2:send", "mac2"):
        world.let(step)
    until(lambda: app.done("mac2"))
    assert app.status("pc2") is JobStatus.QUEUED and world.pc_ran == {"pc1": 1}
    assert claim(app.queue) is None


@pytest.mark.parametrize("reader", ["the guard is back", "one slot"])
def test_single_slot_reader_of_two_slot_db(
    farm: Farm, monkeypatch: pytest.MonkeyPatch, reader: str
) -> None:
    """A program with one slot finds a job open on the Mac: nothing starts, is sent again or runs here."""
    farm.on().add("pc1", "mac1", "pc2", "mac2")
    assert claim(farm.queue) == "pc1" and claim(farm.queue, MAC) == "mac1"
    begin(farm, "mac1")
    send(farm, "mac1")
    if reader == "one slot":
        farm.repo.set_setting(SETTING, False)
    else:
        monkeypatch.setattr(two_slots, "NOT_READY", "Not yet.")
    after = JobQueue(repository=farm.repo)
    after.serial_routes.switch("mac_image", farm.mac)
    assert after.two_slots_on is False
    assert farm.running() == ["mac1"]  # the PC's row was settled by the start, the Mac's is open
    assert claim(after) is None and claim(after, MAC) is None
    assert farm.mac.ran == [] and farm.status("mac2") is JobStatus.QUEUED
    assert farm.status("pc2") is JobStatus.QUEUED


def test_a_stop_at_the_moment_the_macs_attempt_begins_is_no_error(
    farm: Farm, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With one slot. Found by the fault rounds: the attempt came between the look for one and the commit."""
    service = farm.service()
    farm.add("mac1")
    assert claim(farm.queue) == "mac1"
    commit = farm.queue.mark_cancelled

    def late(*args: Any) -> Any:
        begin(farm, "mac1")
        return commit(*args)

    monkeypatch.setattr(farm.queue, "mark_cancelled", late)
    stopped = service.cancel_current()
    assert stopped is not None and stopped.job_id == "mac1"
    assert farm.running() == ["mac1"]  # as for a job whose attempt was there before the Stop
