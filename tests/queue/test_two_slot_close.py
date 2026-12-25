"""FARM-2C-2: closing, cancel-and-return and the next start with a job on each computer.

Temporary databases and a fake Mac only. Nothing here can reach a Mac or an engine.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from src.controller import job_service_shutdown
from src.controller.app_controller_services import shutdown_coordinator
from src.queue import mac_return
from src.queue.job_model import Job, JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import AttemptConflict, AttemptState
from src.queue.serial_attempt_repository import (
    advance_attempt,
    owns_serial_attempt,
    read_attempt,
)
from src.queue.two_slots import MAC
from src.video.serial_mac_forward import MacLinkHold
from tests.queue.test_two_slot_cancel import SentMac, both_run, project, send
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

BOTH_ORDERS = pytest.mark.parametrize("order", [("pc1", "mac1"), ("mac1", "pc1")])


@pytest.fixture
def farm(_farm: Farm) -> Farm:  # noqa: F811
    return _farm


def close(service: Any, *, timeout: float = DEADLINE) -> bool:
    """The application's close, as far as the queue goes: the fence, the running jobs, then the workers."""
    job_service_shutdown.begin_shutdown(service)
    service.cancel_current(return_to_queue=True)
    return bool(service.runner.stop(timeout=timeout))


def restart(farm: Farm) -> JobQueue:
    """The next start of the application on the same database."""
    farm.repo.close()
    farm.repo = JobRepository(farm.path)
    again = JobQueue(repository=farm.repo)
    again.serial_routes.switch("mac_image", Mac())
    return again


def marks(farm: Farm, name: str) -> Any:
    return farm.repo.get_job_model(name).execution_metadata.interrupt


def waiting(farm: Farm) -> list[str]:
    """The queued jobs, in the order of the database."""
    rows = farm.repo._connection.execute(
        "SELECT job_id FROM jobs WHERE status = 'queued' ORDER BY priority DESC, queue_order ASC"
    )
    return [row["job_id"] for row in rows]


def both_claimed(farm: Farm, *more: str) -> Any:
    service = farm.on().service()
    farm.add("pc1", "mac1", *more)
    assert claim(farm.queue) == "pc1" and claim(farm.queue, MAC) == "mac1"
    return service


class StubbornMac(Mac):
    """It hears nothing: the job's thread stays inside until ``go``. With ``prepare`` its attempt is made first."""

    def __init__(self, farm: Farm, *, prepare: bool = False) -> None:
        super().__init__()
        self.farm, self.prepare = farm, prepare

    def execute(self, queue: JobQueue, job: Job, stopping: Callable[[], bool]) -> None:
        if self.prepare:
            begin(self.farm, job.job_id)
        self.ran.append(job.job_id)
        assert self.go.wait(DEADLINE)
        raise MacLinkHold("Dispatch fenced")


# Close --------------------------------------------------------------------------------------------------------------


@BOTH_ORDERS
def test_closing_with_two_unsent_jobs_puts_both_back_in_the_queue(farm: Farm, order: Any) -> None:
    service = both_run(farm, *order)
    farm.add("mac2", "pc2")
    assert close(service)
    assert farm.running() == []
    again = restart(farm)
    assert sorted(waiting(farm)) == ["mac1", "mac2", "pc1", "pc2"]
    for name in order:
        assert not marks(farm, name).closing and marks(farm, name).interruptions == 0
    # Each is found once, before the jobs that waited behind it.
    assert claim(again) == "pc1" and claim(again, MAC) == "mac1"
    assert claim(again) is None and claim(again, MAC) is None


def test_the_close_names_both_jobs_in_the_log(farm: Farm, caplog: pytest.LogCaptureFixture) -> None:
    service = both_claimed(farm)
    begin(farm, "mac1")
    send(farm, "mac1")
    with caplog.at_level(logging.INFO):
        close(service)
    lines = [text for text in caplog.messages if text.startswith("QUEUE_CLOSE_RUNNING_JOBS")]
    assert len(lines) == 1
    assert "pc1 (local): back in the queue" in lines[0]
    assert "mac1 (mac): stays open" in lines[0]


def test_a_prepared_attempt_goes_back_too_and_can_never_be_sent(farm: Farm) -> None:
    service = both_claimed(farm, "mac2")
    begin(farm, "mac1")
    project(farm)
    prepared = read_attempt(farm.repo, "mac1")
    assert close(service)
    assert farm.running() == [] and not owns_serial_attempt(farm.repo, "mac1")
    with pytest.raises(AttemptConflict):
        advance_attempt(farm.repo, prepared)  # the send mark, which always comes before the send
    again = restart(farm)
    assert [name for name in waiting(farm) if name.startswith("mac")] == ["mac1", "mac2"]
    assert claim(again) == "pc1" and claim(again, MAC) == "mac1"


def test_a_close_that_loses_to_the_send_mark_leaves_the_job_open(farm: Farm) -> None:
    both_claimed(farm)
    begin(farm, "mac1")
    advance_attempt(farm.repo, read_attempt(farm.repo, "mac1"))
    assert mac_return.return_on_close(farm.queue, "mac1", worker_inside=lambda: False) is None
    assert read_attempt(farm.repo, "mac1").state is AttemptState.DISPATCH_UNKNOWN
    assert farm.running() == ["mac1", "pc1"]


@BOTH_ORDERS
def test_a_sent_mac_job_stays_open_and_holds_only_the_macs_slot(farm: Farm, order: Any) -> None:
    mac = SentMac(farm)
    farm.queue.serial_routes.switch("mac_image", mac)
    service = farm.on().service()
    farm.add(*order)
    service._ensure_runner_started()
    until(lambda: bool(farm.pc.ran) and mac.reads > 2)
    farm.add("mac2")
    assert close(service)
    assert mac.ran == ["mac1"] and farm.running() == ["mac1"]
    again = restart(farm)
    assert farm.running() == ["mac1"] and waiting(farm) == ["pc1", "mac2"]
    assert claim(again) == "pc1"  # it does not wait for the Mac's result
    assert claim(again, MAC) is None  # and nothing is sent beside or instead of the open job
    assert read_attempt(farm.repo, "mac1").state is AttemptState.ACKNOWLEDGED


@pytest.mark.parametrize("prepare", [False, True])
def test_a_route_that_stops_for_the_close_does_not_fail_the_job(farm: Farm, prepare: bool) -> None:
    """The fence stops the Mac's thread before the close reaches its job: that is no failure of the job."""
    mac = StubbornMac(farm, prepare=prepare)
    farm.queue.serial_routes.switch("mac_image", mac)
    service = both_run_with(farm, mac)
    job_service_shutdown.begin_shutdown(service)
    mac.go.set()
    until(lambda: farm.runner._mac.job is None)
    until(lambda: farm.status("mac1") is JobStatus.QUEUED)
    assert not owns_serial_attempt(farm.repo, "mac1") and not marks(farm, "mac1").closing
    assert close(service)
    assert farm.running() == [] and farm.status("pc1") is JobStatus.QUEUED


def both_run_with(farm: Farm, mac: Mac) -> Any:
    service = farm.on().service()
    farm.add("pc1", "mac1")
    service._ensure_runner_started()
    until(lambda: bool(farm.pc.ran and mac.ran))
    return service


# Both hang ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("prepare", [False, True])
def test_two_hung_jobs_share_one_wait_and_both_keep_their_mark(
    farm: Farm, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, prepare: bool
) -> None:
    monkeypatch.setattr(threading, "excepthook", lambda _args: None)  # late writes after the close
    go = threading.Event()
    inside: list[str] = []

    def stubborn(job: Job) -> dict[str, Any]:
        inside.append(job.job_id)
        assert go.wait(DEADLINE)
        return {"success": False, "error": "cancelled"}

    farm.runner.run_callable = stubborn
    mac = StubbornMac(farm, prepare=prepare)
    farm.queue.serial_routes.switch("mac_image", mac)
    service = farm.on().service()
    farm.add("pc1", "mac1")
    service._ensure_runner_started()
    until(lambda: bool(inside and mac.ran))
    try:
        started = time.monotonic()
        assert close(service, timeout=1.0) is False
        assert time.monotonic() - started < 1.9, "one wait for both, not one each"
        assert farm.status("mac1") is farm.status("pc1") is JobStatus.QUEUED
        assert marks(farm, "pc1").closing and marks(farm, "mac1").closing

        def spawn(step: Callable[[], None], *, phase: str) -> Any:
            step()
            return SimpleNamespace(join=lambda _timeout: None)

        host = SimpleNamespace(
            _thread_registry=SimpleNamespace(spawn_shutdown_step=spawn),
            job_service=SimpleNamespace(
                history_store=object(), job_queue=farm.queue, runner=farm.runner
            ),
        )
        left: list[Any] = []

        def close_within(_store: Any, *, lock_timeout: float, interrupted: Any) -> bool:
            left.append(interrupted.job_id)
            farm.repo.close_leaving_interrupted(interrupted)
            return True

        monkeypatch.setattr(shutdown_coordinator, "close_within", close_within)
        monkeypatch.setattr(shutdown_coordinator, "queue_workers", lambda _service: (object(),))
        assert shutdown_coordinator.close_repository_for_forced_exit(host)
        assert left == ["pc1"]
        named = [text for text in caplog.messages if "never stopped" in text]
        assert any("pc1" in text for text in named) and any("mac1" in text for text in named)
        farm.repo = JobRepository(farm.path)  # what the ended process left
        assert farm.status("pc1") is JobStatus.RUNNING and farm.status("mac1") is JobStatus.QUEUED
        assert marks(farm, "mac1").closing and not owns_serial_attempt(farm.repo, "mac1")
    finally:
        go.set()
        mac.go.set()
        farm.runner.stop(timeout=DEADLINE)
    restart(farm)
    # The next start: the Mac's job was never sent, so it is queued once more and its interruption is counted.
    assert farm.status("mac1") is JobStatus.QUEUED
    assert marks(farm, "mac1").interruptions == 1 and not marks(farm, "mac1").closing
    assert farm.running() == []


def test_a_mac_job_whose_worker_returns_late_was_closed_normally(farm: Farm) -> None:
    mac = StubbornMac(farm)
    farm.queue.serial_routes.switch("mac_image", mac)
    service = both_run_with(farm, mac)
    assert close(service, timeout=0.2) is False
    assert marks(farm, "mac1").closing
    mac.go.set()
    assert farm.runner.stop(timeout=DEADLINE)
    assert not marks(farm, "mac1").closing and farm.status("mac1") is JobStatus.QUEUED


# A power cut between the two writes ---------------------------------------------------------------------------------


@pytest.mark.parametrize("state", ["no attempt", "prepared", "sent"])
def test_a_power_cut_after_the_first_write_leaves_each_job_once(farm: Farm, state: str) -> None:
    both_claimed(farm, "mac2")
    if state != "no attempt":
        begin(farm, "mac1")
    if state == "sent":
        send(farm, "mac1")
    farm.queue.request_dispatch_fence()
    assert farm.queue.requeue_for_app_close("pc1") is not None  # and the power fails here
    again = restart(farm)
    assert claim(again) == "pc1", "the PC's job is back and waits for nobody"
    if state == "no attempt":
        # The ordinary crash rule: nothing is known about it, so it is not run again by itself.
        assert farm.status("mac1") is JobStatus.FAILED
        assert claim(again, MAC) == "mac2"
    else:
        # Its record says what happened, and the route settles it on the first look. Nothing is sent meanwhile.
        assert farm.running() == ["mac1", "pc1"]
        assert claim(again, MAC) is None


# Cancel and return to the queue -------------------------------------------------------------------------------------


def test_cancel_and_return_puts_an_unsent_mac_job_back(farm: Farm) -> None:
    service = both_run(farm)
    service.pause()  # so that it is not claimed again at once
    service.cancel_current(return_to_queue=True, job_id="mac1")
    until(lambda: farm.runner._mac.job is None)
    time.sleep(QUIET)
    assert farm.status("mac1") is JobStatus.QUEUED and farm.mac.ran == ["mac1"]
    assert farm.running() == ["pc1"] and farm.pc.cancelled == []
    metadata = farm.repo.get_job_model("mac1").execution_metadata
    assert metadata.last_control_action == "return_to_queue" and metadata.return_to_queue_count == 1


def test_cancel_and_return_puts_a_prepared_mac_job_back(farm: Farm) -> None:
    service = both_claimed(farm, "mac2")
    begin(farm, "mac1")
    project(farm)
    prepared = read_attempt(farm.repo, "mac1")
    seen: list[tuple[str, JobStatus]] = []
    farm.queue.register_status_callback(lambda job, status: seen.append((job.job_id, status)))
    service.cancel_current(return_to_queue=True, job_id="mac1")
    assert farm.status("mac1") is JobStatus.QUEUED and seen == [("mac1", JobStatus.QUEUED)]
    assert not owns_serial_attempt(farm.repo, "mac1") and not farm.queue._serial_attempt_ids
    with pytest.raises(AttemptConflict):
        advance_attempt(farm.repo, prepared)
    # At the back, as a returned job of this PC; no old cancel waits for its next run.
    assert claim(farm.queue, MAC) == "mac2"
    assert farm.runner._mac.pending == {} and farm.runner._local.pending == {}


def test_cancel_and_return_of_a_sent_mac_job_only_stops_waiting(farm: Farm) -> None:
    mac = SentMac(farm)
    farm.queue.serial_routes.switch("mac_image", mac)
    service = farm.on().service()
    farm.add("pc1", "mac1")
    service._ensure_runner_started()
    until(lambda: bool(farm.pc.ran) and mac.reads > 2)
    service.cancel_current(return_to_queue=True, job_id="mac1")
    until(lambda: farm.runner._mac.job is None)
    assert farm.running() == ["mac1", "pc1"] and mac.ran == ["mac1"]
    assert owns_serial_attempt(farm.repo, "mac1")
