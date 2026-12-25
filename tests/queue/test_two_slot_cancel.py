"""FARM-2C-1: Stop and Cancel act on the right job. Temporary databases and a fake Mac only.

With two slots Stop means this PC's job. The Mac's job has its own Cancel: what was not sent is cancelled, and for a job
that was sent the PC only stops waiting.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.controller.job_service import JobService
from src.controller.pipeline_controller_services import queue_commands
from src.queue import mac_cancel
from src.queue.job_model import Job, JobStatus
from src.queue.job_queue import JobQueue
from src.queue.serial_attempt import AttemptAcknowledgement, AttemptConflict, AttemptState
from src.queue.serial_attempt_repository import (
    advance_attempt,
    cancel_unsent,
    owns_serial_attempt,
    read_attempt,
)
from src.queue.serial_attempt_runtime import (
    MAC_CANCEL_ANSWER,
    MAC_STOPPED_WAITING,
    refresh_serial_projection,
)
from src.queue.two_slots import MAC
from tests.queue.test_two_slots import (  # noqa: F401 - ``ready`` is a fixture, and ``farm`` asks for it by this name
    DEADLINE,
    QUIET,
    Farm,
    Mac,
    begin,
    claim,
    ready,
    until,
)
from tests.queue.test_two_slots import farm as _farm  # noqa: F401 - the fixture


class SentMac(Mac):
    """A Mac that takes the job and does not answer. The PC looks at it again and again until it stops waiting."""

    receipt_wait_seconds = 60.0
    receipt_poll_seconds = 0.01

    def __init__(self, farm: Farm) -> None:
        super().__init__()
        self.farm = farm
        self.reads = 0

    def execute(self, queue: JobQueue, job: Job, stopping: Callable[[], bool]) -> None:
        begin(self.farm, job.job_id)
        send(self.farm, job.job_id)
        self.ran.append(job.job_id)

    def recover(self, queue: JobQueue, job_id: str, stopping: Callable[[], bool]) -> None:
        self.reads += 1


def send(farm: Farm, name: str) -> None:
    """The send mark and the Mac's answer, as a real route stores them."""
    unknown = advance_attempt(farm.repo, read_attempt(farm.repo, name))
    advance_attempt(farm.repo, unknown, AttemptAcknowledgement(unknown.identity, "prompt_1"))
    project(farm)


def project(farm: Farm) -> None:
    with farm.queue._transition_lock:
        refresh_serial_projection(farm.queue)


class Desk:
    """The controller's side of a cancel: the service and the lines the operator reads."""

    def __init__(self, service: JobService) -> None:
        self.lines: list[str] = []
        self._job_service = service
        self._job_controller = None
        self._app_state = SimpleNamespace(append_operator_log_line=self.lines.append)

    def cancel(self, job_id: str | None = None) -> None:
        queue_commands.cancel_running_job(self, return_to_queue=False, job_id=job_id)


@pytest.fixture
def farm(_farm: Farm) -> Farm:  # noqa: F811
    return _farm


@pytest.fixture
def sent(farm: Farm) -> Iterator[tuple[Farm, SentMac, Desk]]:
    """Both computers work, and the Mac has its job."""
    farm.on()
    mac = SentMac(farm)
    farm.queue.serial_routes.switch("mac_image", mac)
    service = farm.service()
    farm.add("pc1", "mac1")
    service._ensure_runner_started()
    until(lambda: bool(farm.pc.ran) and mac.reads > 2)
    yield farm, mac, Desk(service)


def both_run(farm: Farm, first: str = "mac1", second: str = "pc1") -> JobService:
    service = farm.on().service()
    farm.add(first, second)
    service._ensure_runner_started()
    until(lambda: bool(farm.pc.ran and farm.mac.ran))
    return service


# Stop ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("order", [("mac1", "pc1"), ("pc1", "mac1")])
def test_both_jobs_run_stop_ends_only_the_pcs(farm: Farm, order: tuple[str, str]) -> None:
    desk = Desk(both_run(farm, *order))
    desk.cancel()
    until(lambda: farm.pc.cancelled == ["pc1"])
    assert farm.status("pc1") is JobStatus.CANCELLED
    time.sleep(QUIET)
    assert farm.running() == ["mac1"] and not farm.runner._mac.cancel.is_set()
    farm.mac.go.set()
    until(lambda: farm.done("mac1"))


def test_stop_beside_a_sent_mac_job_leaves_the_mac_waited_for(sent: Any) -> None:
    farm, mac, desk = sent
    desk.cancel()
    until(lambda: farm.pc.cancelled == ["pc1"])
    before = mac.reads
    until(lambda: mac.reads > before + 2)
    assert farm.running() == ["mac1"] and desk.lines == []


def test_a_stop_between_two_pictures_ends_the_pcs_job_there(
    tmp_path: Path,
    ready: None,  # noqa: F811
) -> None:
    """The first picture is ready and the second has not begun: no second picture, and the Mac goes on."""
    farm = Farm(tmp_path / "pictures.sqlite3")
    between, on = threading.Event(), threading.Event()
    made: list[int] = []

    def pictures(job: Job) -> dict[str, Any]:
        for number in (1, 2):
            if job._cancel_token.is_cancelled():
                return {"success": False, "error": "cancelled"}
            made.append(number)
            if number == 1:
                between.set()
                assert on.wait(DEADLINE)
        return {"success": True}

    farm.runner.run_callable = pictures
    try:
        service = farm.on().service()
        farm.add("mac1", "pc1")
        service._ensure_runner_started()
        assert between.wait(DEADLINE)
        until(lambda: bool(farm.mac.ran))
        Desk(service).cancel()
        on.set()
        until(lambda: farm.runner._local.job is None)
        assert made == [1] and farm.status("pc1") is JobStatus.CANCELLED
        assert farm.running() == ["mac1"]
    finally:
        on.set()
        farm.close()


# Cancel of the Mac's job --------------------------------------------------------------------------------------------


def test_a_mac_job_that_was_not_sent_is_cancelled(farm: Farm) -> None:
    desk = Desk(both_run(farm))
    desk.cancel("mac1")
    until(lambda: farm.runner._mac.job is None)
    assert farm.status("mac1") is JobStatus.CANCELLED
    time.sleep(QUIET)
    assert farm.pc.cancelled == [] and farm.running() == ["pc1"]


def test_a_prepared_attempt_was_not_sent_and_can_never_be_sent_after_the_cancel(farm: Farm) -> None:
    service = farm.on().service()
    farm.add("pc1", "mac1", "mac2")
    assert claim(farm.queue) == "pc1" and claim(farm.queue, MAC) == "mac1"
    begin(farm, "mac1")
    project(farm)
    prepared = read_attempt(farm.repo, "mac1")
    seen: list[tuple[str, JobStatus]] = []
    farm.queue.register_status_callback(lambda job, status: seen.append((job.job_id, status)))
    service.cancel_current(job_id="mac1")
    assert farm.status("mac1") is JobStatus.CANCELLED and seen == [("mac1", JobStatus.CANCELLED)]
    assert not owns_serial_attempt(farm.repo, "mac1") and not farm.queue._serial_attempt_ids
    with pytest.raises(AttemptConflict):
        advance_attempt(farm.repo, prepared)  # the send mark, which always comes before the send
    assert farm.running() == ["pc1"] and claim(farm.queue, MAC) == "mac2"


def test_a_cancel_that_loses_to_the_send_mark_changes_nothing(farm: Farm) -> None:
    farm.on().add("mac1")
    assert claim(farm.queue, MAC) == "mac1"
    begin(farm, "mac1")
    advance_attempt(farm.repo, read_attempt(farm.repo, "mac1"))
    assert cancel_unsent(farm.repo, "mac1", "cancel") is None
    assert mac_cancel.cancel_unsent_job(farm.queue, "mac1", "cancel") is None
    assert read_attempt(farm.repo, "mac1").state is AttemptState.DISPATCH_UNKNOWN
    assert farm.running() == ["mac1"]


def test_a_sent_mac_job_is_no_longer_waited_for_and_says_the_mac_may_finish_it(sent: Any) -> None:
    farm, mac, desk = sent
    desk.cancel("mac1")
    until(lambda: farm.runner._mac.job is None)
    reads = mac.reads
    time.sleep(QUIET)
    assert mac.reads == reads, "the PC stopped waiting"
    # Nobody confirmed a stop, so the job keeps its place and nothing is sent beside it.
    assert farm.running() == ["mac1", "pc1"] and owns_serial_attempt(farm.repo, "mac1")
    assert farm.pc.cancelled == [] and desk.lines == [MAC_STOPPED_WAITING]
    farm.add("mac2")
    time.sleep(QUIET)
    assert mac.ran == ["mac1"]
    # "Check again" waits for the Mac once more.
    farm.runner.recheck_serial()
    until(lambda: mac.reads > reads + 2)


def test_a_cancel_for_a_job_that_has_just_finished_stops_nothing_and_says_so(farm: Farm) -> None:
    desk = Desk(both_run(farm))
    farm.mac.go.set()
    until(lambda: farm.done("mac1"))
    farm.mac.go.clear()
    farm.add("mac2")
    until(lambda: farm.mac.ran == ["mac1", "mac2"])
    desk.cancel("mac1")
    time.sleep(QUIET)
    assert farm.running() == ["mac2", "pc1"] and farm.pc.cancelled == []
    assert farm.done("mac1") and desk.lines == [queue_commands.NOTHING_STOPPED]


# One slot -----------------------------------------------------------------------------------------------------------


def test_with_one_slot_a_sent_mac_job_is_answered_as_ever(farm: Farm) -> None:
    mac = SentMac(farm)
    farm.queue.serial_routes.switch("mac_image", mac)
    service = farm.service()
    farm.add("mac1")
    service._ensure_runner_started()
    until(lambda: mac.reads > 2)
    desk = Desk(service)
    desk.cancel()
    before = mac.reads
    until(lambda: mac.reads > before + 2)
    assert farm.running() == ["mac1"] and desk.lines == [MAC_CANCEL_ANSWER]
