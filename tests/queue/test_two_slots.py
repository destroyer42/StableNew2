"""FARM-2B-3: one queue slot per computer, behind a setting that is off. Temporary databases and a fake Mac only.

The PC's work is a function that waits, the Mac's is a fake route. Nothing here can reach a Mac or an engine.
"""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.controller.app_controller_services.ai_assist_integration import QueueGenerationActivity
from src.controller.job_service import JobService
from src.controller.job_service_two_slots import switch_two_slots
from src.queue import two_slots, worker_slot
from src.queue.job_model import Job, JobPriority, JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import (
    CONSENT_KEY,
    UNREADABLE,
    AttemptIdentity,
    worker_of_job,
)
from src.queue.serial_attempt_repository import begin_attempt
from src.queue.serial_attempt_runtime import SerialRoute
from src.queue.single_node_runner import SingleNodeJobRunner
from src.queue.two_slots import LOCAL, MAC, SETTING, TwoSlotsRefused
from src.queue.worker_slot import WorkerSlot
from src.utils.njr_identity import snapshot_fingerprint
from src.video.serial_mac_forward import MacUnreachable
from tests.helpers.njr_factory import make_queue_job
from tests.helpers.two_workers import mac_job

DEADLINE = 20.0
#: Long enough for a wrong second job to start: an idle slot looks again at once when the queue changes.
QUIET = 0.15
FORGE = {"image": {"backend_id": "forge_webui"}}


def until(done: Callable[[], bool]) -> None:
    end = time.monotonic() + DEADLINE
    while not done():
        assert time.monotonic() < end, "it did not happen in time"
        time.sleep(0.005)


class Pc:
    """The PC's work: it lasts until ``go`` is set or the job is cancelled."""

    def __init__(self) -> None:
        self.go = threading.Event()
        self.ran: list[str] = []
        self.cancelled: list[str] = []
        self.threads: set[str] = set()
        self.errors: dict[str, Exception] = {}

    def __call__(self, job: Job) -> dict[str, Any]:
        self.ran.append(job.job_id)
        self.threads.add(threading.current_thread().name)
        if job.job_id in self.errors:
            raise self.errors[job.job_id]
        while not self.go.wait(0.005):
            if job._cancel_token is not None and job._cancel_token.is_cancelled():
                self.cancelled.append(job.job_id)
                return {"success": False, "error": "cancelled"}
        return {"success": True}


class Mac(SerialRoute):
    """A route to a Mac that does not exist. ``ran`` is every send."""

    def __init__(self, target: str = "mac_image") -> None:
        self.target_id = target  # type: ignore[misc]
        self.enabled = True
        self.busy = threading.Lock()
        self.holds = {}
        self.go = threading.Event()
        self.ran: list[str] = []
        self.threads: set[str] = set()
        self.errors: dict[str, Exception] = {}

    def accepts(self, _record: object) -> bool:
        return True

    def execute(self, queue: JobQueue, job: Job, stopping: Callable[[], bool]) -> None:
        self.ran.append(job.job_id)
        self.threads.add(threading.current_thread().name)
        if job.job_id in self.errors:
            raise self.errors[job.job_id]
        while not self.go.wait(0.005):
            if stopping():
                return
        queue.publish_result(
            job.job_id, status=JobStatus.COMPLETED, result={"success": True}, stage_checkpoints=[]
        )


class Farm:
    """A queue, a runner and both computers."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.repo = JobRepository(path)
        self.queue = JobQueue(repository=self.repo)
        self.pc, self.mac = Pc(), Mac()
        self.queue.serial_routes.switch("mac_image", self.mac)
        self.runner = SingleNodeJobRunner(self.queue, self.pc, poll_interval=0.005)

    def on(self) -> Farm:
        self.queue.set_two_slots(True)
        return self

    def add(self, *names: str) -> None:
        """Jobs in this order; a name that starts with ``mac`` is a job of the Mac."""
        for name in names:
            self.queue.submit(mac_job(name) if name.startswith("mac") else make_queue_job(name))

    def status(self, name: str) -> JobStatus:
        return self.repo.get_job(name).status

    def running(self) -> list[str]:
        entries = self.repo.list_jobs(limit=100)
        return sorted(entry.job_id for entry in entries if entry.status is JobStatus.RUNNING)

    def done(self, *names: str) -> bool:
        return all(self.status(name) is JobStatus.COMPLETED for name in names)

    def service(self) -> JobService:
        """The real service around this runner, with auto-run on."""
        service = JobService(self.queue, runner=self.runner)
        service.auto_run_enabled = True
        return service

    def close(self) -> None:
        self.pc.go.set()
        self.mac.go.set()
        assert self.runner.stop(timeout=DEADLINE)
        self.repo.close()


@pytest.fixture
def ready(monkeypatch: pytest.MonkeyPatch) -> None:
    """The setting may be turned on, whatever the guard says today."""
    monkeypatch.setattr(two_slots, "NOT_READY", "")


@pytest.fixture
def farm(tmp_path: Path, ready: None) -> Iterator[Farm]:
    made = Farm(tmp_path / "jobs.sqlite3")
    yield made
    made.close()


def claim(queue: JobQueue, worker: str = LOCAL) -> str | None:
    job = queue.claim_next_job(worker)
    return job.job_id if job else None


def begin(farm: Farm, name: str) -> None:
    """An attempt that is open on the Mac, for a job that was claimed."""
    fingerprint = snapshot_fingerprint(farm.repo.get_job_model(name).snapshot)
    identity = AttemptIdentity(name, "attempt_1", "mac_image", fingerprint, "a" * 64, "b" * 64)
    begin_attempt(farm.repo, identity)


# 1. The guard and the setting switched off --------------------------------------------------------------------------


def test_it_may_be_turned_on_and_is_off_until_somebody_does(tmp_path: Path) -> None:
    farm = Farm(tmp_path / "jobs.sqlite3")
    try:
        state = farm.queue.two_slots_state()
        assert state == {"on": False, "available": True, "reason": ""}
        assert farm.repo.get_setting(SETTING) is None
    finally:
        farm.close()


def test_a_text_in_the_guard_keeps_it_off_whatever_the_database_says(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(two_slots, "NOT_READY", "It cannot be turned on yet.")
    farm = Farm(tmp_path / "jobs.sqlite3")
    try:
        state = farm.queue.two_slots_state()
        assert state["on"] is False and state["available"] is False and state["reason"]
        with pytest.raises(TwoSlotsRefused, match="cannot be turned on yet"):
            farm.queue.set_two_slots(True)
        assert farm.repo.get_setting(SETTING) is None
        farm.repo.set_setting(SETTING, True)
        assert JobQueue(repository=farm.repo).two_slots_on is False
        farm.queue.set_two_slots(False)  # off is always allowed
        assert farm.repo.get_setting(SETTING) is False
    finally:
        farm.close()


def test_the_setting_is_kept_over_a_restart(farm: Farm) -> None:
    assert not farm.queue.two_slots_on
    farm.on()
    assert JobQueue(repository=farm.repo).two_slots_on
    farm.queue.set_two_slots(False)
    assert not JobQueue(repository=farm.repo).two_slots_on


def test_off_one_job_runs_in_total_on_the_one_thread(farm: Farm) -> None:
    farm.add("pc1", "mac1", "pc2")
    farm.runner.start()
    until(lambda: farm.pc.ran == ["pc1"])
    time.sleep(QUIET)
    assert farm.running() == ["pc1"] and farm.mac.ran == []
    assert [worker.name for worker in farm.runner.active_worker_threads()] == ["QueueWorker"]
    farm.pc.go.set()
    until(lambda: farm.mac.ran == ["mac1"])
    time.sleep(QUIET)
    assert farm.running() == ["mac1"] and farm.pc.ran == ["pc1"]
    farm.mac.go.set()
    until(lambda: farm.done("pc1", "mac1", "pc2"))
    assert farm.pc.threads == farm.mac.threads == {"QueueWorker"}


def test_off_the_mac_slot_claims_nothing(farm: Farm) -> None:
    farm.add("mac1")
    assert claim(farm.queue, MAC) is None
    assert claim(farm.queue) == "mac1"
    farm.add("pc1")
    assert claim(farm.queue) is None and farm.status("pc1") is JobStatus.QUEUED


# 2. Both slots at work ----------------------------------------------------------------------------------------------


def test_a_job_of_each_computer_runs_at_the_same_time_and_never_two_on_one(farm: Farm) -> None:
    farm.on().add("pc1", "pc2", "mac1", "mac2")
    farm.runner.start()
    until(lambda: farm.running() == ["mac1", "pc1"] and bool(farm.pc.ran and farm.mac.ran))
    time.sleep(QUIET)
    assert farm.running() == ["mac1", "pc1"] and farm.runner.is_running()
    assert [job.job_id for job in farm.runner.running_jobs()] == ["pc1", "mac1"]
    farm.pc.go.set()
    farm.mac.go.set()
    until(lambda: farm.done("pc1", "pc2", "mac1", "mac2"))
    assert farm.pc.ran == ["pc1", "pc2"] and farm.mac.ran == [
        "mac1",
        "mac2",
    ]  # each once, each at home
    assert farm.pc.threads == {"QueueWorker"} and farm.mac.threads == {"QueueWorkerMac"}


def test_two_slots_claim_race(farm: Farm) -> None:
    """Two hundred seeded rounds: four claims at once never give one computer two jobs, nor anyone a job twice."""
    farm.on()
    dice = random.Random(20261224)
    claimed: list[str] = []
    waiting = {LOCAL: 0, MAC: 0}
    with ThreadPoolExecutor(4) as pool:
        for number in range(200):
            for worker, kind in ((LOCAL, "pc"), (MAC, "mac")):
                if dice.random() < 0.7:
                    farm.add(f"{kind}-{number}")
                    waiting[worker] += 1
            order = [LOCAL, LOCAL, MAC, MAC]
            dice.shuffle(order)
            start = threading.Barrier(4)

            def race(worker: str, start: threading.Barrier = start) -> tuple[str, str | None]:
                start.wait(DEADLINE)
                return worker, claim(farm.queue, worker)

            won = [(worker, name) for worker, name in pool.map(race, order) if name is not None]
            for worker in (LOCAL, MAC):
                names = [name for who, name in won if who == worker]
                assert len(names) == min(1, waiting[worker]), (number, won)
                assert all(name.startswith("mac") == (worker == MAC) for name in names)
                waiting[worker] -= len(names)
            assert len(farm.queue.running_jobs()) == len(won)
            for _worker, name in won:
                farm.queue.mark_completed(name, {"success": True})
                claimed.append(name)
    assert len(claimed) == len(set(claimed))


def test_two_routes_share_mac_slot(farm: Farm) -> None:
    farm.queue.serial_routes.switch("mac_pilot", Mac("mac_pilot"))
    farm.on().add("mac1", "pc1")
    farm.queue.submit(mac_job("clip", "mac_pilot"))
    assert claim(farm.queue, MAC) == "mac1" and claim(farm.queue, MAC) is None
    assert claim(farm.queue) == "pc1"
    farm.queue.mark_completed("mac1", {"success": True})
    assert claim(farm.queue, MAC) == "clip"


def test_a_running_job_nobody_can_place_closes_both_slots(farm: Farm) -> None:
    farm.on().add("odd")
    odd = farm.queue.mark_running("odd")
    assert odd is not None
    # Such a job never starts (no route takes it), so its marks are damaged while it runs.
    marks = {CONSENT_KEY: {"target": "mac_image", "job_id": "another"}}
    odd._normalized_record = make_queue_job("odd", extra_metadata=marks)._normalized_record
    assert worker_of_job(farm.queue.running_jobs()[0]) == UNREADABLE
    farm.add("pc1", "mac1")
    assert claim(farm.queue) is None and claim(farm.queue, MAC) is None


def test_run_next_uses_the_free_slot(farm: Farm) -> None:
    farm.on().add("pc1", "mac1", "pc2")
    assert farm.runner.run_next_once()
    until(lambda: farm.pc.ran == ["pc1"])
    assert farm.runner.run_next_once()
    until(lambda: farm.mac.ran == ["mac1"])
    assert not farm.runner.run_next_once()
    farm.pc.go.set()
    farm.mac.go.set()
    until(lambda: farm.done("pc1", "mac1"))
    time.sleep(QUIET)
    assert farm.status("pc2") is JobStatus.QUEUED  # one press, one job


# 3. Waking ----------------------------------------------------------------------------------------------------------


def test_wake_per_slot(farm: Farm, monkeypatch: pytest.MonkeyPatch) -> None:
    farm.on()
    farm.queue.clear_wake(LOCAL)
    farm.queue.clear_wake(MAC)
    assert not farm.queue.wait_for_change(0, LOCAL) and not farm.queue.wait_for_change(0, MAC)
    farm.add("pc1")
    farm.queue.clear_wake(LOCAL)  # one slot has looked; the other has not yet
    assert not farm.queue.wait_for_change(0, LOCAL) and farm.queue.wait_for_change(0, MAC)

    monkeypatch.setattr(
        worker_slot, "IDLE_HEARTBEAT_SECONDS", 10 * DEADLINE
    )  # only a wake can do it
    farm.runner.start()
    until(lambda: farm.pc.ran == ["pc1"])
    farm.add("mac1")
    until(lambda: farm.mac.ran == ["mac1"])


# 4. An error in one thread ------------------------------------------------------------------------------------------


def test_an_error_on_one_computer_leaves_the_other_alone(farm: Farm) -> None:
    farm.pc.errors["pc1"] = RuntimeError("the PC's engine")
    farm.mac.errors["mac1"] = RuntimeError("the Mac's engine")
    farm.on().add("pc1", "mac1", "pc2", "mac2")
    farm.runner.start()
    until(lambda: farm.running() == ["mac2", "pc2"])
    assert farm.status("pc1") is farm.status("mac1") is JobStatus.FAILED
    farm.pc.go.set()
    farm.mac.go.set()
    until(lambda: farm.done("pc2", "mac2"))
    assert farm.pc.ran == ["pc1", "pc2"] and farm.mac.ran == ["mac1", "mac2"]


def _break_the_mac_thread(
    farm: Farm, monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> None:
    whole = farm.runner._serial_work

    def work(job: Job, **options: Any) -> None:
        if job.job_id == "mac1":
            farm.mac.ran.append(job.job_id)
            raise error
        whole(job, **options)

    monkeypatch.setattr(farm.runner, "_serial_work", work)


def test_mac_thread_error_keeps_local(farm: Farm, monkeypatch: pytest.MonkeyPatch) -> None:
    """An error nobody expected: the Mac's row stays, so nothing is sent twice, and the PC works on."""
    _break_the_mac_thread(farm, monkeypatch, KeyError("a bug"))
    farm.pc.go.set()
    farm.on().add("mac1", "mac2", "pc1", "pc2")
    farm.runner.start()
    until(lambda: farm.done("pc1", "pc2"))
    time.sleep(QUIET)
    assert farm.runner.is_running()
    assert farm.running() == ["mac1"] and farm.mac.ran == ["mac1"]
    assert farm.status("mac2") is JobStatus.QUEUED


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_mac_thread_that_died_is_started_again_with_the_queue(
    farm: Farm, monkeypatch: pytest.MonkeyPatch
) -> None:
    _break_the_mac_thread(farm, monkeypatch, AssertionError("a bug no handler knows"))
    farm.pc.go.set()
    farm.mac.go.set()
    farm.on().add("mac1", "pc1")
    farm.runner.start()
    until(lambda: farm.done("pc1") and not farm.runner._mac_thread.alive())
    assert not farm.runner.is_running()  # so the next start gives the slot a thread
    farm.runner.start()
    assert farm.runner.is_running()
    farm.add("mac2", "pc2")
    until(lambda: farm.done("pc2"))
    assert farm.running() == ["mac1"] and farm.mac.ran == ["mac1"]


# 5. Turned off while both run ---------------------------------------------------------------------------------------


def test_switch_off_drains(farm: Farm) -> None:
    farm.on().add("pc1", "mac1", "pc2", "mac2")
    farm.runner.start()
    until(lambda: bool(farm.pc.ran and farm.mac.ran))
    farm.queue.set_two_slots(False)
    time.sleep(QUIET)
    assert farm.running() == ["mac1", "pc1"]  # neither is touched
    farm.pc.go.set()
    until(lambda: farm.done("pc1"))
    time.sleep(QUIET)
    assert farm.running() == ["mac1"] and farm.pc.ran == ["pc1"]  # nothing new beside the Mac's job
    farm.mac.go.set()
    until(lambda: farm.done("mac1", "pc2", "mac2"))
    until(lambda: not farm.runner._mac_thread.alive())
    assert farm.pc.ran == ["pc1", "pc2"] and farm.mac.ran == ["mac1", "mac2"]
    assert farm.runner.is_running()


def test_the_switch_starts_and_ends_the_macs_thread_of_a_live_application(farm: Farm) -> None:
    service = farm.service()
    farm.add("pc1", "mac1")
    service._ensure_runner_started()
    until(lambda: farm.pc.ran == ["pc1"])
    switch_two_slots(service, True)
    until(lambda: farm.mac.ran == ["mac1"])
    assert farm.running() == ["mac1", "pc1"]
    switch_two_slots(service, False)
    farm.pc.go.set()
    farm.mac.go.set()
    until(lambda: farm.done("pc1", "mac1") and not farm.runner._mac_thread.alive())


# 6. Both end together, and who is told ------------------------------------------------------------------------------


def test_two_slots_finish_together(farm: Farm) -> None:
    """The completion handlers take turns, each on its own slot's thread; screens hear through the dispatcher."""
    service = farm.on().service()
    inside = threading.Lock()
    both = threading.Barrier(2)
    together: list[str] = []
    told: dict[str, set[str]] = {}
    heard: list[tuple[str, str]] = []
    waiting: list[Callable[[], None]] = []

    def handler(job: Job, _result: Any) -> None:
        if not inside.acquire(blocking=False):
            together.append(job.job_id)
            return
        try:
            time.sleep(0.05)
            told.setdefault(job.job_id, set()).add(threading.current_thread().name)
        finally:
            inside.release()

    def finish(job: Job) -> dict[str, Any]:
        both.wait(DEADLINE)
        return {"success": True}

    def send(queue: JobQueue, job: Job, _stopping: Callable[[], bool]) -> None:
        both.wait(DEADLINE)
        queue.publish_result(
            job.job_id, status=JobStatus.COMPLETED, result={"success": True}, stage_checkpoints=[]
        )

    farm.runner.run_callable = finish
    farm.mac.execute = send  # type: ignore[method-assign]
    service.register_completion_handler(handler)
    service.set_event_dispatcher(waiting.append)
    service.register_callback(
        JobService.EVENT_JOB_FINISHED,
        lambda job: heard.append((job.job_id, threading.current_thread().name)),
    )
    farm.add("pc1", "mac1")
    service._ensure_runner_started()
    until(lambda: farm.done("pc1", "mac1") and set(told) == {"pc1", "mac1"})
    assert farm.runner.stop(timeout=DEADLINE)
    assert together == [] and told == {"pc1": {"QueueWorker"}, "mac1": {"QueueWorkerMac"}}
    assert heard == []  # no listener ran on a slot's thread
    for call in list(waiting):
        call()
    assert {name for name, _thread in heard} == {"pc1", "mac1"}
    assert {thread for _name, thread in heard} == {threading.current_thread().name}


def test_another_thread_never_waits_for_a_turn(farm: Farm) -> None:
    """A Cancel from a screen must get through while a slot's handler waits for that screen."""
    passed = threading.Event()

    def screen() -> None:
        with farm.runner.completion_turn():
            passed.set()

    with farm.runner._completion_lock:
        thread = threading.Thread(target=screen)
        thread.start()
        assert passed.wait(DEADLINE)
    thread.join(DEADLINE)


# 7. Stop, cancel and close ------------------------------------------------------------------------------------------


def test_the_main_stop_stops_only_the_pcs_job(farm: Farm) -> None:
    service = farm.on().service()
    farm.add("mac1", "pc1")
    service._ensure_runner_started()
    until(lambda: bool(farm.pc.ran and farm.mac.ran))
    stopped = service.cancel_current()
    assert stopped is not None and stopped.job_id == "pc1"
    until(lambda: farm.pc.cancelled == ["pc1"])
    assert farm.status("pc1") is JobStatus.CANCELLED
    time.sleep(QUIET)
    assert farm.running() == ["mac1"] and not farm.runner._mac.cancel.is_set()
    farm.mac.go.set()
    until(lambda: farm.done("mac1"))


def test_a_named_cancel_reaches_the_macs_job_and_no_other(farm: Farm) -> None:
    service = farm.on().service()
    farm.add("pc1", "mac1")
    service._ensure_runner_started()
    until(lambda: bool(farm.pc.ran and farm.mac.ran))
    stopped = service.cancel_current(job_id="mac1")
    assert stopped is not None and stopped.job_id == "mac1"
    until(lambda: farm.status("mac1") is JobStatus.CANCELLED and farm.runner._mac.job is None)
    time.sleep(QUIET)
    assert farm.pc.cancelled == [] and farm.running() == ["pc1"]
    farm.pc.go.set()
    until(lambda: farm.done("pc1"))


def test_late_cancel_names_its_job() -> None:
    """Two cancels that arrive between claim and start: each waits for its own job, and dies with another's start."""
    slot = WorkerSlot(LOCAL)
    first, second, third = (make_queue_job(name) for name in ("first", "second", "third"))
    assert not slot.signal("mac1", return_to_queue=False)
    assert not slot.signal("first", return_to_queue=True)
    slot.take(first, closing=False)
    assert slot.cancel.is_set() and first._cancel_token.is_cancelled() and slot.return_to_queue
    slot.drop(first)
    slot.forget_cancel()
    slot.signal("second", return_to_queue=False)
    slot.unname("second")  # the other slot has it
    slot.take(second, closing=False)
    assert not slot.cancel.is_set()
    slot.drop(second)
    slot.signal("another", return_to_queue=False)
    slot.take(third, closing=False)
    assert not slot.cancel.is_set() and not slot.pending
    assert slot.signal("third", return_to_queue=False) and third._cancel_token.is_cancelled()


def test_close_requeues_local_keeps_attempt(farm: Farm) -> None:
    farm.on().add("pc1", "mac1")
    assert claim(farm.queue) == "pc1" and claim(farm.queue, MAC) == "mac1"
    begin(farm, "mac1")
    assert farm.queue.requeue_for_app_close("mac1", worker_returned=True) is None
    assert farm.queue.requeue_for_app_close("pc1", worker_returned=True) is not None
    assert farm.running() == ["mac1"] and farm.status("pc1") is JobStatus.QUEUED
    assert farm.queue.requeued_on_close.job_id == "pc1"
    assert farm.queue.requeued_by_close("mac1") is None


def test_restart_two_running_rows(farm: Farm) -> None:
    farm.on().add("pc1", "mac1", "mac2")
    assert claim(farm.queue) == "pc1" and claim(farm.queue, MAC) == "mac1"
    begin(farm, "mac1")
    farm.repo.close()
    farm.repo = JobRepository(farm.path)
    again = JobQueue(repository=farm.repo)
    again.serial_routes.switch("mac_image", Mac())
    assert farm.running() == ["mac1"] and farm.status("pc1") is JobStatus.QUEUED
    assert claim(again, MAC) is None  # its open attempt holds the Mac's slot
    assert claim(again) == "pc1"  # and no longer this PC's


# 8. What each hold keeps back ---------------------------------------------------------------------------------------


def test_link_loss_holds_only_mac(farm: Farm) -> None:
    farm.mac.errors["mac1"] = MacUnreachable("no channel")
    farm.pc.go.set()
    farm.on().add("mac1", "pc1", "pc2")
    farm.runner.start()
    until(lambda: farm.done("pc1", "pc2") and farm.mac.ran == ["mac1"])
    until(lambda: farm.status("mac1") is JobStatus.QUEUED)
    time.sleep(QUIET)
    assert farm.mac.ran == ["mac1"] and farm.pc.ran == [
        "pc1",
        "pc2",
    ]  # it waits; the PC never takes it


def test_quarantine_leaves_mac(farm: Farm) -> None:
    farm.on().add("pc1", "mac1")
    farm.queue.quarantine_gpu_dispatch({"incident_id": "gpu-1"})
    assert claim(farm.queue) is None and claim(farm.queue, MAC) == "mac1"


def test_reservation_is_local(farm: Farm) -> None:
    farm.on().add("mac1", "pc1", "mac2")
    assert claim(farm.queue, MAC) == "mac1"
    begin(farm, "mac1")
    assert (
        farm.queue.try_reserve_dispatch()
    )  # an open attempt on the Mac does not keep this PC busy
    assert claim(farm.queue) is None
    farm.queue.release_dispatch_reservation()
    assert claim(farm.queue) == "pc1" and not farm.queue.try_reserve_dispatch()


@pytest.mark.parametrize("on", [False, True])
def test_a_runtime_hold_that_is_not_only_for_the_webui(farm: Farm, on: bool) -> None:
    """Off, a Mac job would take the PC's only place, so it waits as it always has. On, it never waits for this PC."""
    farm.queue.set_two_slots(on)
    farm.add("pc1", "mac1")
    farm.queue.hold_admission_dispatch(reason="not enough memory")
    assert claim(farm.queue) is None
    assert claim(farm.queue, MAC) == ("mac1" if on else None)


@pytest.mark.parametrize("on", [False, True])
def test_a_low_mac_job_behind_a_pc_job_that_only_the_webui_hold_stops(farm: Farm, on: bool) -> None:
    farm.queue.set_two_slots(on)
    farm.queue.submit(make_queue_job("pc1", backend_options=FORGE))
    farm.queue.submit(mac_job("mac1", priority=JobPriority.LOW))
    farm.queue.submit(make_queue_job("low", priority=JobPriority.LOW))
    farm.queue.hold_webui_dispatch(reason="offline")
    assert claim(farm.queue) is None  # no LOW job of this PC overtakes it, on or off
    assert claim(farm.queue, MAC) == ("mac1" if on else None)


@pytest.mark.parametrize("on", [False, True])
def test_a_local_helper_waits_for_this_pcs_jobs(farm: Farm, on: bool) -> None:
    farm.queue.set_two_slots(on)
    activity = QueueGenerationActivity(lambda: SimpleNamespace(job_queue=farm.queue))
    farm.add("mac1")
    assert claim(farm.queue, MAC if on else LOCAL) == "mac1"
    assert activity().running_jobs == (0 if on else 1)
    if on:
        farm.add("pc1")
        assert claim(farm.queue) == "pc1" and activity().running_jobs == 1
