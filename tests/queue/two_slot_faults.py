"""One seeded round of faults over both queue slots (FARM-2C-3). The queue, runner, service and database are real.

The two computers are fakes that wait at gates, so a round never sleeps for a length of time. What the Mac has received
outlives the application, as the real one does: ``World`` is kept over a close, a restart and a power cut.
"""

from __future__ import annotations

import random
import sqlite3
import threading
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src.controller import job_service_shutdown
from src.controller.job_service_two_slots import switch_two_slots
from src.queue.job_model import Job, JobStatus
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import (
    AttemptAcknowledgement,
    AttemptConflict,
    AttemptIdentity,
    AttemptReceipt,
    AttemptState,
    ReceiptOutcome,
)
from src.queue.serial_attempt_repository import (
    KEY,
    advance_attempt,
    begin_attempt,
    finish_attempt,
    read_attempt,
    release_attempt,
)
from src.queue.serial_attempt_runtime import refresh_serial_projection
from src.queue.two_slots import LOCAL, MAC
from src.utils.gpu_device_health import HostGpuEvidence, HostGpuState
from src.utils.njr_identity import snapshot_fingerprint
from src.video.serial_mac_forward import MacLinkHold, MacUnreachable
from tests.queue.test_two_slots import DEADLINE, Farm, Mac, until

FINAL = {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED}
CARD_LOST = {"success": False, "error": "txt2img failed: CUDA error: unknown error", "metadata": {}}


def worker_named(job_id: str) -> str:
    return MAC if job_id.startswith("mac") else LOCAL


class Ledger:
    """Every committed state of every job, and every moment one computer had two running rows."""

    def __init__(self) -> None:
        self.states: dict[str, list[JobStatus]] = defaultdict(list)
        self.crowded: list[list[str]] = []

    def watch(self, repository: JobRepository) -> None:
        whole = repository._apply_transition

        def commit(connection: sqlite3.Connection, job: Job, status: JobStatus, **more: Any) -> Any:
            done = whole(connection, job, status, **more)
            self.states[job.job_id].append(status)
            rows = connection.execute("SELECT job_id FROM jobs WHERE status = 'running'").fetchall()
            running = [str(row["job_id"]) for row in rows]
            if max(Counter(map(worker_named, running)).values(), default=0) > 1:
                self.crowded.append(running)
            return done

        repository._apply_transition = commit  # type: ignore[method-assign]


class World:
    """What is outside the application: the gates of both computers, the link, the card and what the Mac received."""

    def __init__(self, dice: random.Random) -> None:
        self.dice = dice
        self.now = 0.0
        self.gates: dict[str, threading.Event] = defaultdict(threading.Event)
        self.open = threading.Event()  # every gate, at the end of the round
        # The power is off: nothing of this world is waited for any more.
        self.ended = threading.Event()
        self.sent: Counter[str] = Counter()
        self.pc_ran: Counter[str] = Counter()
        self.unreachable = False
        self.silent = False
        self.lost: set[str] = set()  # the PC's jobs that meet a lost card
        self.broken: set[str] = set()
        self.card = HostGpuState.HEALTHY
        self.at_pc_end: Callable[[str], None] = lambda _job: None  # done, and not yet published
        self.at_mac_end: Callable[[str], None] = lambda _moment: None  # "before" or "after" that

    def after_power_cut(self, sent: Counter[str]) -> World:
        after = World(self.dice)
        after.now, after.sent, after.pc_ran = self.now, sent, Counter(self.pc_ran)
        after.unreachable, after.silent, after.card = self.unreachable, self.silent, self.card
        after.lost, after.broken = set(self.lost), set(self.broken)
        for name in [name for name, gate in list(self.gates.items()) if gate.is_set()]:
            after.let(name)
        return after

    def let(self, job_id: str) -> None:
        self.gates[job_id].set()

    def ready(self, job_id: str) -> bool:
        return self.open.is_set() or self.gates[job_id].is_set()

    def wait(self, job_id: str, stop: Callable[[], bool]) -> bool:
        while not self.ready(job_id):
            if stop() or self.ended.is_set():
                return False
            self.gates[job_id].wait(0.002)
        return True

    def pc(self, job: Job) -> dict[str, Any]:
        self.pc_ran[job.job_id] += 1
        if not self.wait(job.job_id, job._cancel_token.is_cancelled):
            return {"success": False, "error": "cancelled"}
        if job.job_id in self.lost and self.card is not HostGpuState.HEALTHY:
            return dict(CARD_LOST)
        if job.job_id in self.broken:
            raise RuntimeError("the PC's engine")
        self.at_pc_end(job.job_id)
        return {"success": True, "output": f"{job.job_id}.png"}


class RoundMac(Mac):
    """A route with a real stored attempt: prepared, send mark, send, answer, receipt, publication."""

    receipt_wait_seconds = 2 * DEADLINE
    receipt_poll_seconds = 0.01

    def __init__(self, world: World, repository: JobRepository) -> None:
        super().__init__()
        self.world, self.repo = world, repository

    def execute(self, queue: JobQueue, job: Job, stopping: Callable[[], bool]) -> None:
        name = job.job_id
        if self.world.unreachable:
            raise MacUnreachable("no channel")
        if not self.world.wait(f"{name}:prepare", stopping):
            raise MacLinkHold("Dispatch fenced")
        fingerprint = snapshot_fingerprint(self.repo.get_job_model(name).snapshot)
        prepared = begin_attempt(
            self.repo,
            AttemptIdentity(name, "attempt_1", "mac_image", fingerprint, "a" * 64, "b" * 64),
        )
        self._project(queue)
        if not self.world.wait(f"{name}:send", stopping):
            if not queue.is_dispatch_fenced() and self._end_unsent(queue, name):
                return
            raise MacLinkHold("Dispatch fenced")
        # Refused after a cancel: then nothing is sent.
        unknown = advance_attempt(self.repo, prepared)
        self.world.sent[name] += 1
        self._project(queue)
        if self.world.silent:
            # It was sent, and nobody knows: from now on it is only looked up.
            raise MacLinkHold("No answer")
        advance_attempt(self.repo, unknown, AttemptAcknowledgement(unknown.identity, "prompt_1"))
        self._project(queue)

    def recover(self, queue: JobQueue, job_id: str, stopping: Callable[[], bool]) -> None:
        if self._end_unsent(queue, job_id):
            return
        if self.world.silent or not self.world.ready(job_id) or not self.world.sent[job_id]:
            return
        found = read_attempt(self.repo, job_id)
        if found.state is AttemptState.DISPATCH_UNKNOWN:
            found = advance_attempt(
                self.repo, found, AttemptAcknowledgement(found.identity, "prompt_1")
            )
        if found.state is AttemptState.ACKNOWLEDGED:
            good = job_id not in self.world.broken
            outcome = ReceiptOutcome.SUCCEEDED if good else ReceiptOutcome.FAILED
            assert found.acknowledgement is not None
            found = advance_attempt(
                self.repo, found, AttemptReceipt(found.acknowledgement, outcome, "c" * 64)
            )
        assert found.receipt is not None
        good = found.receipt.outcome is ReceiptOutcome.SUCCEEDED
        result = {"success": good, "run_id": job_id, KEY: found.receipt.to_dict()}
        self.world.at_mac_end("before")
        with queue._transition_lock:  # as the queue's own pass over the receipts
            finish_attempt(self.repo, found, result)
            refresh_serial_projection(queue)
        self.world.at_mac_end("after")

    def _end_unsent(self, queue: JobQueue, job_id: str) -> bool:
        """As the picture route: without the send mark it was never sent, and that is a plain failure."""
        found = read_attempt(self.repo, job_id)
        if found.state is not AttemptState.PREPARED:
            return False
        with queue._transition_lock:
            release_attempt(self.repo, found, error_message="It stopped before the send")
            refresh_serial_projection(queue)
        return True

    @staticmethod
    def _project(queue: JobQueue) -> None:
        with queue._transition_lock:
            refresh_serial_projection(queue)


class App(Farm):
    """One run of the application on the round's database."""

    def __init__(self, path: Path, world: World, ledger: Ledger) -> None:
        super().__init__(path)
        # Only faster: no real power fails here.
        self.repo._connection.execute("PRAGMA synchronous = OFF")
        ledger.watch(self.repo)
        self.world = world
        self.queue.serial_routes._clock = lambda: world.now
        self.queue.serial_routes.switch("mac_image", RoundMac(world, self.repo))
        self.runner.run_callable = world.pc
        self.runner._held_poll_interval = (
            0.005  # it is a whole second, and a lost card is one of the faults
        )
        self.jobs = self.service()
        # The service's own, with a driver that answers what the round says.
        self.gpu = self.jobs.gpu_loss
        self.gpu._probe = lambda: HostGpuEvidence(
            world.card, "asked", int(world.card is HostGpuState.HEALTHY)
        )

    def open_jobs(self) -> int:
        """Cheap: it is asked again and again while both slots work."""
        look = sqlite3.connect(self.path)
        try:
            found = look.execute(
                "SELECT count(*) FROM jobs WHERE status NOT IN ('completed', 'failed', 'cancelled')"
            )
            return int(found.fetchone()[0])
        finally:
            look.close()

    def begin(self) -> None:
        self.jobs._ensure_runner_started()
        self.runner.recheck_serial()

    def end(self) -> None:
        job_service_shutdown.begin_shutdown(self.jobs)
        self.jobs.cancel_current(return_to_queue=True)
        assert self.runner.stop(timeout=DEADLINE)
        self.gpu.close()
        self.repo.close()


class Round:
    def __init__(self, folder: Path, seed: int) -> None:
        self.dice = random.Random(seed)
        self.folder = folder
        self.world = World(self.dice)
        self.ledger = Ledger()
        self.cuts = 0
        self.log: list[str] = []
        self.app = App(folder / "jobs-0.sqlite3", self.world, self.ledger)
        self.app.on()
        names = [f"pc{n}" for n in range(self.dice.randint(2, 3))]
        names += [f"mac{n}" for n in range(self.dice.randint(2, 3))]
        self.dice.shuffle(names)
        self.names = names

    # The events. Each may come at any moment, also when it means nothing: then it must change nothing.

    def some(self, kind: str) -> str:
        """Mostly a job that runs now, sometimes one that waits or has ended."""
        running = [name for name in self.app.running() if name.startswith(kind)]
        if running and self.dice.random() < 0.8:
            return running[0]
        return self.dice.choice([name for name in self.names if name.startswith(kind)])

    def pc_done(self) -> Callable[[], None]:
        name = self.some("pc")
        return lambda: self.world.let(name)

    def mac_step(self) -> Callable[[], None]:
        name = self.some("mac")
        steps = [f"{name}:prepare", f"{name}:send", name][: self.dice.randint(1, 3)]
        return lambda: [self.world.let(step) for step in steps] and None

    def cancel_pc(self) -> Callable[[], None]:
        name = self.some("pc")
        return lambda: self.app.jobs.cancel_current(job_id=name) and None

    def cancel_mac(self) -> Callable[[], None]:
        name = self.some("mac")
        return lambda: self.app.jobs.cancel_current(job_id=name) and None

    def cancel_and_return(self) -> Callable[[], None]:
        name = self.some(self.dice.choice(["pc", "mac"]))
        return lambda: self.app.jobs.cancel_current(job_id=name, return_to_queue=True) and None

    def stop(self) -> Callable[[], None]:
        return lambda: self.app.jobs.cancel_current() and None

    def link(self) -> Callable[[], None]:
        unreachable, silent = self.dice.random() < 0.5, self.dice.random() < 0.5

        def change() -> None:
            self.world.unreachable, self.world.silent = unreachable, silent
            self.world.now += 1000.0

        return change

    def engine_error(self) -> Callable[[], None]:
        name = self.some(self.dice.choice(["pc", "mac"]))

        def fail() -> None:
            self.world.broken.add(name)
            self.world.let(name)

        return fail

    def card_lost(self) -> Callable[[], None]:
        name = self.some("pc")

        def lose() -> None:
            self.world.card = HostGpuState.DEVICE_LOST
            self.world.lost.add(name)
            self.world.let(name)

        return lose

    def switch(self) -> Callable[[], None]:
        on = self.dice.random() < 0.5
        return lambda: switch_two_slots(self.app.jobs, on)

    # The events that end this run of the application. They come alone.

    def restart(self) -> None:
        self.app.end()
        self._open(self.app.path)

    def power_cut(self) -> None:
        """The database as it is at this moment goes on; whatever the old run still writes never happened."""
        self.cuts += 1
        path = self.folder / f"jobs-{self.cuts}.sqlite3"
        kept = sqlite3.connect(path)
        source = sqlite3.connect(self.app.path)
        with self.app.queue._transition_lock:
            states = {name: list(found) for name, found in self.ledger.states.items()}
            sent = Counter(self.world.sent)  # before the copy: the mark comes first, then the send
            source.backup(kept)
        source.close()
        kept.close()
        # The old run ends in the old world, and its ledger with it.
        old, self.world, crowded = self.app, self.world.after_power_cut(sent), self.ledger.crowded
        old.world.ended.set()
        old.runner.stop(timeout=DEADLINE)
        old.gpu.close()
        old.repo.close()
        self.ledger = Ledger()
        self.ledger.crowded = crowded
        self.ledger.states.update(states)
        self._open(path)
        for name in self.names:
            if self.attempt(name) not in (None, AttemptState.PREPARED):
                self.world.sent[name] = 1  # marked before the cut, so it counts as sent

    def _open(self, path: Path) -> None:
        self.app = App(path, self.world, self.ledger)
        self.app.begin()

    # The round ---------------------------------------------------------------------------------------------------

    def run(self) -> None:
        self.app.add(*self.names)
        self.app.begin()
        until(lambda: len(self.app.running()) == 2)
        single = [
            self.pc_done, self.mac_step, self.mac_step, self.cancel_pc, self.cancel_mac, self.cancel_and_return,
            self.stop, self.link, self.engine_error, self.card_lost, self.switch,
        ]  # fmt: skip
        for _ in range(self.dice.randint(2, 5)):
            if self.dice.random() < 0.25:
                ending = self.dice.choice([self.restart, self.power_cut])
                self.log.append(ending.__name__)
                ending()
                continue
            events = self.dice.sample(single, 2)
            self.log.append(" + ".join(event.__name__ for event in events))
            self._together([event() for event in events])
        self.finish()
        self.check()

    @staticmethod
    def _together(calls: list[Callable[[], None]]) -> None:
        start = threading.Barrier(len(calls))
        errors: list[BaseException] = []

        def one(call: Callable[[], None]) -> None:
            start.wait(DEADLINE)
            try:
                call()
            except Exception as error:  # noqa: BLE001 - raised again on the test's thread
                errors.append(error)

        threads = [threading.Thread(target=one, args=(call,)) for call in calls]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(DEADLINE)
        if errors:
            raise errors[0]

    def finish(self) -> None:
        """Everything works again: each job must reach its end by itself, or by the owner's "Check again"."""
        world = self.world
        world.unreachable = world.silent = False
        world.card = HostGpuState.HEALTHY
        world.open.set()
        switch_two_slots(self.app.jobs, True)

        looks = 0

        def over() -> bool:
            nonlocal looks
            looks += 1
            if self.app.queue.is_gpu_quarantined():
                self.app.gpu.release(operator_confirmed=True)
            if looks % 5 == 1:  # at every look the workers would only answer the wake-ups
                world.now += 1000.0
                self.app.begin()
                self.app.queue.wake_worker()
            return self.app.open_jobs() == 0

        try:
            until(over)
        except AssertionError as error:
            left = [name for name in self.names if self.app.status(name) not in FINAL]
            for name in left:
                error.add_note(f"{name}: {self.app.status(name)}, {self.attempt(name)}")
            error.add_note(
                f"holds: {self.app.queue.serial_routes.watch.holds()}, sent: {world.sent}"
            )
            raise

    def attempt(self, name: str) -> AttemptState | None:
        try:
            return read_attempt(self.app.repo, name).state
        except AttemptConflict:
            return None

    def check(self) -> None:
        assert self.ledger.crowded == [], "two running rows for one computer"
        assert self.app.running() == []
        for name in self.names:
            states = self.ledger.states[name]
            ends = [state for state in states if state in FINAL]
            assert len(ends) <= 1 and (not ends or states[-1] is ends[0]), (name, states)
            status = self.app.status(name)
            assert not ends or status is ends[0], (name, status, states)
            # Only a power cut ends a job without a transition: the next start settles its row.
            assert ends or (status is JobStatus.FAILED and self.cuts), (name, status, states)
            assert states.count(JobStatus.COMPLETED) == int(status is JobStatus.COMPLETED)
        assert max(self.world.sent.values(), default=0) <= 1, f"sent twice: {self.world.sent}"
        assert all(worker_named(name) == LOCAL for name in self.world.pc_ran), "a Mac job ran here"

    def close(self) -> None:
        self.world.open.set()
        self.app.close()


__all__ = ["Round"]
