"""FARM-2B-3: the PC's check box for one job on each computer."""

from __future__ import annotations

import pytest

from src.controller.job_service import JobService
from src.gui.two_slots_row import TwoSlotsRow
from src.queue import two_slots
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.stub_runner import StubRunner


@pytest.fixture
def service(tmp_path):
    repository = JobRepository(tmp_path / "jobs.sqlite3")
    queue = JobQueue(repository=repository)
    yield JobService(queue, runner=StubRunner(queue))
    repository.close()


@pytest.mark.gui
def test_the_box_is_off_and_disabled_with_the_reason_beside_it(
    tk_root, service, monkeypatch
) -> None:
    monkeypatch.setattr(two_slots, "NOT_READY", "It cannot be turned on yet.")
    row = TwoSlotsRow(tk_root, service)
    assert row.value.get() is False and row.check.instate(["disabled"])
    assert row.reason.get() == two_slots.NOT_READY
    row.value.set(True)
    row._switch()  # even a press that got through changes nothing
    assert row.value.get() is False and not service.job_queue.two_slots_on
    row.destroy()


@pytest.mark.gui
def test_the_box_is_off_and_switches_the_queue(tk_root, service) -> None:
    row = TwoSlotsRow(tk_root, service)
    assert row.check.instate(["!disabled"]) and row.reason.get() == ""
    assert row.value.get() is False and not service.job_queue.two_slots_on
    row.check.invoke()
    assert service.job_queue.two_slots_on and row.value.get() is True
    row.check.invoke()
    assert not service.job_queue.two_slots_on
    row.destroy()
