"""FARM-2C-3 (MAC-RECEIPT-LONG-CLIP): a clip that takes the Mac longer than the route's own wait is still collected."""

from __future__ import annotations

import time
from collections.abc import Callable

import pytest

from src.queue import single_node_runner
from src.queue.job_model import JobStatus
from src.queue.job_queue import JobQueue
from tests.queue.test_two_slot_cancel import SentMac
from tests.queue.test_two_slots import (  # noqa: F401 - ``ready`` is a fixture, and ``farm`` asks for it by this name
    QUIET,
    Farm,
    ready,
    until,
)
from tests.queue.test_two_slots import farm as _farm  # noqa: F401 - the fixture


class SlowMac(SentMac):
    """Its own wait is over before the clip is ready."""

    receipt_wait_seconds = 0.03


@pytest.mark.parametrize("on", [True, False])
def test_the_macs_own_thread_keeps_looking_and_this_pcs_does_not(
    _farm: Farm,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    on: bool,
) -> None:
    farm = _farm
    monkeypatch.setattr(single_node_runner, "MAC_LATE_POLL_SECONDS", 0.02)
    mac = SlowMac(farm)
    farm.queue.serial_routes.switch("mac_image", mac)
    farm.queue.set_two_slots(on)
    farm.add("mac1", "pc1")
    farm.pc.go.set()
    farm.runner.start()
    until(lambda: mac.reads > 0)
    time.sleep(QUIET)
    before = mac.reads
    if on:
        until(lambda: mac.reads > before + 3)
        assert farm.done("pc1") and farm.runner._mac.job is not None
        farm.runner.stop_waiting("mac1")
        until(lambda: farm.runner._mac.job is None)
    else:
        time.sleep(QUIET)
        assert mac.reads == before and farm.status("pc1") is JobStatus.QUEUED
    assert mac.ran == ["mac1"] and farm.running() == ["mac1"]
