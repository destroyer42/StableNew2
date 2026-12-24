"""GPU-PROBE-SILENT-HOLD: a device fault whose health probe gives no answer holds GPU jobs until one healthy probe.

The real stack of ``test_gpu_loss_containment_180`` (executor, runner, queue, SQLite); only HTTP, the probe and the
re-check clock are fakes.
"""

from __future__ import annotations

import contextlib
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.controller.app_controller_services.dispatch_hold_status import describe_dispatch_hold
from src.controller.engine_failure_brake import engine_hold_info
from src.controller.gpu_loss_coordinator import GpuLossCoordinator
from src.controller.gpu_probe_hold import HOLD_OWNER, HOLD_REASON, RECHECK_THREAD_NAME
from src.controller.job_service_shutdown import request_shutdown
from src.queue.gpu_loss_assessment import GpuFailureFacts, assess_gpu_loss
from src.services.queue_idle_report import idle_reason
from src.utils.gpu_device_health import AcceleratorFault, HostGpuEvidence, HostGpuState
from tests.queue.test_gpu_loss_containment_180 import (
    CUDA_500,
    HEALTHY,
    LOST,
    OOM_500,
    PLAIN_500,
    HostGpu,
    incident_factory,  # noqa: F401 - fixture
    offline,  # noqa: F401 - fixture
)
from tests.queue.test_webui_outage_containment_171 import Stack, failed, image

SILENT = (HostGpuState.UNAVAILABLE, "probe_timeout")
NO_TOOL = (HostGpuState.UNAVAILABLE, "nvidia_smi_missing")
DISABLED = (HostGpuState.UNAVAILABLE, "host_probe_disabled")
SILENT_REASONS = (
    "probe_timeout",
    "probe_busy",
    "probe_error",
    "probe_invalid",
    "driver_communication_failed",
    "device_handle_unavailable",
    "device_fields_unreadable",
    "unrecognized_output",
)


class Clock:
    """Collects the scheduled re-checks; ``tick`` runs the newest one on this thread."""

    def __init__(self) -> None:
        self.pending: list = []

    def __call__(self, _delay_s, action):
        self.pending.append(action)
        return SimpleNamespace(cancel=lambda: None)

    def tick(self) -> None:
        self.pending.pop()()


@pytest.fixture
def rig(incident_factory):  # noqa: F811
    def make(**kwargs):
        incident = incident_factory(lose_on_first_post=False, **kwargs)
        incident.clock = Clock()
        incident.gpu._probe_hold._schedule = incident.clock
        return incident

    return make


def _held(queue) -> bool:
    return queue.admission_hold_info(HOLD_OWNER) is not None


# -- the fault and its release --------------------------------------------------------------------------------------


@pytest.mark.parametrize("raised", [False, True], ids=["normalized_failure", "raised_exception"])
def test_a_silent_probe_holds_and_one_healthy_probe_releases(rig, raised):
    incident = rig(host_state=SILENT, raised=raised)
    ids = incident.submit(3)
    incident.drain_until_quiet()
    assert incident.statuses(ids) == ["failed", "queued", "queued"]
    assert len(incident.posts) == 1 and not incident.queue.is_gpu_quarantined()

    incident.clock.tick()  # still no answer
    assert _held(incident.queue) and len(incident.clock.pending) == 1

    incident.host.set(HEALTHY)
    incident.failure_status, incident.failure_body = 422, {"detail": "ordinary"}
    incident.clock.tick()
    assert not _held(incident.queue) and incident.clock.pending == []
    incident.drain_until_quiet()
    assert (
        incident.runs == ids
    )  # each job ran exactly once, in order; the failed one was not replayed


def test_a_confirmed_loss_found_by_the_recheck_becomes_todays_quarantine(rig):
    incident = rig(host_state=SILENT)
    ids = incident.submit(3)
    incident.drain_until_quiet()
    incident.host.set(LOST)
    incident.clock.tick()
    info = incident.queue.gpu_quarantine_info()
    assert info["trigger"]["job_id"] == ids[0] and info["evidence_class"] == "confirmed_device_loss"
    assert not _held(incident.queue) and incident.clock.pending == []
    incident.host.set(HEALTHY)
    incident.drain_until_quiet()
    assert incident.statuses(ids) == ["failed", "queued", "queued"]  # only the operator releases it
    assert incident.gpu.release(operator_confirmed=True).released


# -- decision table -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("failure", "host_state", "held", "quarantined"),
    [
        *[
            pytest.param(
                CUDA_500, (HostGpuState.UNAVAILABLE, reason), True, False, id=f"fault-{reason}"
            )
            for reason in SILENT_REASONS
        ],
        pytest.param(CUDA_500, NO_TOOL, False, False, id="fault-no_tool_on_this_pc"),
        pytest.param(CUDA_500, DISABLED, False, False, id="fault-probe_switched_off"),
        pytest.param(CUDA_500, HEALTHY, False, False, id="fault-healthy"),
        pytest.param(CUDA_500, LOST, False, True, id="fault-lost"),
        pytest.param(PLAIN_500, SILENT, False, False, id="ordinary-silent"),
        pytest.param(OOM_500, SILENT, False, False, id="oom-silent"),
    ],
)
def test_decision_table(rig, failure, host_state, held, quarantined):
    incident = rig(failure=(500, failure), host_state=host_state)
    ids = incident.submit(2)
    incident.drain_until_quiet()
    assert _held(incident.queue) is held
    assert incident.queue.is_gpu_quarantined() is quarantined
    # OOM-FIRST-AID: the second memory error in a row holds Forge itself, not the graphics card.
    waits = held or quarantined or failure is OOM_500
    assert incident.statuses(ids) == ["failed", "queued" if waits else "failed"]


@pytest.mark.parametrize("fault", [None, *AcceleratorFault])
@pytest.mark.parametrize("gpu_dependent", [False, True])
@pytest.mark.parametrize("state", [None, SILENT, NO_TOOL, HEALTHY, LOST])
def test_only_a_device_fault_on_gpu_work_with_a_silent_probe_holds(fault, gpu_dependent, state):
    facts = GpuFailureFacts(
        gpu_dependent=gpu_dependent, fault=fault, suspects_outage=True, backend_failed=True
    )
    host = HostGpuEvidence(*state, device_count=int(state is HEALTHY)) if state else None
    expected = gpu_dependent and fault is AcceleratorFault.DEVICE_FAULT and state is SILENT
    assert assess_gpu_loss(facts, host).unanswered_fault is expected


# -- beside the other holds, and what the operator reads -------------------------------------------------------------


def test_the_hold_stands_beside_the_runtime_and_comfy_holds(rig):
    incident = rig(host_state=SILENT)
    incident.submit(2)
    incident.drain_until_quiet()
    queue = incident.queue
    queue.hold_admission_dispatch(reason="runtime", webui_only=True)
    queue.hold_admission_dispatch(
        reason="comfy", until_restart=True, owner="video_backend", comfy_only=True
    )
    assert queue.release_admission_dispatch() and queue.release_admission_dispatch("video_backend")
    assert not queue.release_admission_dispatch()  # nobody but its owner releases it
    assert _held(queue) and queue.dispatch_summary()["eligible"] == 0


def test_the_operator_reads_a_plain_reason(rig):
    incident = rig(host_state=SILENT)
    incident.submit(3)
    incident.drain_until_quiet()
    text = describe_dispatch_hold(incident.queue)
    assert text.startswith(f"Dispatch is held: 2 held because {HOLD_REASON}")
    assert "image runtime" not in text and "quarantine" not in text
    assert idle_reason(incident.service) == f"held because {HOLD_REASON}"
    assert incident.gpu.snapshot()["message"].startswith("GPU jobs wait")
    assert (
        engine_hold_info(incident.queue) is None
    )  # "Try again" is for a failing engine, not for this


# -- threads --------------------------------------------------------------------------------------------------------


def _fault(stack, coordinator) -> None:
    job = image("fault")
    stack.queue.submit(job)
    coordinator.assess_failure(
        job, result=failed(accelerator_fault="device_fault", http_status=500)
    )


def test_the_real_recheck_runs_on_its_own_thread_and_survives_a_raising_probe(tmp_path):
    stack = Stack(tmp_path)
    threads: list[str] = []

    def probe() -> HostGpuEvidence:
        threads.append(threading.current_thread().name)
        if len(threads) < 3:
            raise RuntimeError("probe exploded")
        return HostGpuEvidence(HostGpuState.HEALTHY, "gpu_enumerated", device_count=1)

    coordinator = GpuLossCoordinator(stack.queue, probe=probe, recheck_s=0.01)
    try:
        _fault(stack, coordinator)
        deadline = time.monotonic() + 10
        while _held(stack.queue) and time.monotonic() < deadline:
            time.sleep(0.005)
        assert not _held(stack.queue)
        assert threads[1:] == [RECHECK_THREAD_NAME] * 2
    finally:
        coordinator.close()
        stack.close()


def test_app_close_ends_the_recheck_and_keeps_the_hold(tmp_path):
    stack = Stack(tmp_path)
    host = HostGpu(SILENT)
    coordinator = GpuLossCoordinator(stack.queue, probe=host.probe, recheck_s=60.0)
    _fault(stack, coordinator)
    timer = coordinator._probe_hold._pending
    request_shutdown(SimpleNamespace(job_queue=stack.queue, runner=None, gpu_loss=coordinator))
    timer.join(5)
    assert not timer.is_alive() and _held(stack.queue) and host.probes == 1
    stack.close()


def test_a_recheck_that_fails_for_any_reason_is_tried_again(rig, monkeypatch):
    incident = rig(host_state=SILENT)
    incident.submit(2)
    incident.drain_until_quiet()
    hold = incident.gpu._probe_hold
    for error in (RuntimeError("known"), KeyError("unknown")):
        with monkeypatch.context() as patch:
            patch.setattr(hold, "_probe", Mock(side_effect=error))
            with contextlib.suppress(KeyError):
                incident.clock.tick()
        assert _held(incident.queue) and len(incident.clock.pending) == 1
    incident.host.set(HEALTHY)
    incident.clock.tick()
    assert not _held(incident.queue)
