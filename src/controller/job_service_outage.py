"""WebUI outage and GPU device-loss containment owned at the JobService boundary (PR-QUEUE-WEBUI-171, PR-QUEUE-GPU-180).

``JobService`` already owns continuous-dispatch policy and the shutdown fence; this is the counterpart for backend
outages. It binds the transient :class:`WebUIOutageCoordinator` and the :class:`GpuLossCoordinator` to the service's one
runner. It adds no queue, runner or lifecycle authority: the queue's eligibility flags decide claims, the single worker
executes, and the process managers remain the only process owners.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from src.controller.gpu_loss_coordinator import GpuLossCoordinator
from src.controller.video_backend_hold import NOT_HELD
from src.controller.webui_outage_coordinator import WebUIOutageCoordinator
from src.utils.stray_engine_process import GONE, StrayEngine

if TYPE_CHECKING:
    from src.controller.job_service import JobService


def bind_webui_outage_containment(
    service: JobService,
    *,
    coordinator: WebUIOutageCoordinator | None = None,
    gpu_loss: GpuLossCoordinator | None = None,
) -> WebUIOutageCoordinator:
    """Create (or adopt) the coordinators and hand each to the runner as its observer."""

    bound = coordinator or WebUIOutageCoordinator(service.job_queue)
    service.webui_outage = bound
    configure = getattr(service.runner, "set_outage_observer", None)
    if callable(configure):
        configure(bound)
    gpu = gpu_loss or getattr(service, "gpu_loss", None) or GpuLossCoordinator(service.job_queue)
    service.gpu_loss = gpu
    configure_gpu = getattr(service.runner, "set_gpu_loss_observer", None)
    if callable(configure_gpu):
        configure_gpu(gpu)
    return bound


def arm_runtime_handoff(service: JobService) -> bool:
    """Arm the queue-driven runtime handoff on the service's one coordinator (production wiring only).

    Injected and test services never call this, so they stay inert. Returns whether a coordinator was armed.
    """

    coordinator = getattr(service, "webui_outage", None)
    arm = getattr(coordinator, "enable_runtime_handoff", None)
    if not callable(arm):
        return False
    arm()
    return True


def snapshot(service: JobService) -> dict[str, Any]:
    coordinator = getattr(service, "webui_outage", None)
    return coordinator.snapshot() if coordinator is not None else {}


def try_video_backend_again(service: JobService) -> str:
    """The one "Try again" on the held video backend, called by the PC's Queue panel and the phone's queue op alike.

    Returns ``video_backend_hold.TRIED`` once the hold is released, else why it was not (``NOT_HELD``,
    ``GPU_QUARANTINED``). Releasing launches nothing: the next waiting ComfyUI job starts it, and a start that fails
    again places the hold back."""

    coordinator = getattr(service, "webui_outage", None)
    again = getattr(coordinator, "try_video_backend_again", None)
    return again() if callable(again) else NOT_HELD


def stray_engine(service: JobService) -> StrayEngine | None:
    """The leftover engine to offer beside a memory hold, for the PC's hold row and the phone alike. Reads memory only."""

    first_aid = getattr(getattr(service, "webui_outage", None), "first_aid", None)
    return first_aid.stray() if first_aid is not None else None


def stop_stray_engine(service: JobService, stray: StrayEngine) -> str:
    """Stop the leftover engine the operator confirmed; it is proven again first. Blocks, so not on the GUI thread.

    Returns ``stray_engine_process.STOPPED``, ``GONE`` or ``FAILED``."""

    first_aid = getattr(getattr(service, "webui_outage", None), "first_aid", None)
    return first_aid.stop_stray(stray.pid, stray.created) if first_aid is not None else GONE


def gpu_snapshot(service: JobService) -> dict[str, Any]:
    coordinator = getattr(service, "gpu_loss", None)
    return coordinator.snapshot() if coordinator is not None else {}


def diagnostics(service: JobService) -> dict[str, Any]:
    """Both containment projections under their stable diagnostics keys."""

    return {"webui_outage": snapshot(service), "gpu_device_loss": gpu_snapshot(service)}
