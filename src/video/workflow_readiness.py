"""Bounded, workflow-specific resource-readiness check (PR-VID-130).

This is deliberately **not** a scheduler, allocator, lease manager or process controller.  It
only *observes* the reachable Comfy runtime and the host before dispatch. Only facts that are not a
number block: no CUDA device or unreadable driver figures. GPU memory and host RAM below the
qualification-derived thresholds are warnings (owner decision 2026-11-28, "warn and run anyway"), and so
is a ``not_qualified`` policy (owner decision 2026-12-07, LIMITS-VIDEO): the job runs, and a real
out-of-memory error is the failure, with the warning added to it.
It never terminates, adopts, restarts or reconfigures any process (A1111, Comfy, or otherwise) and
never retries or replays a job.

A workflow opts in by declaring ``backend_defaults["resource_readiness"]``; workflows without the
declaration are not checked.

Thresholds for ``wan22_ti2v_5b`` come from the PR-VID-110 measurements on the RTX 4070 Ti 12 GB
(12,282 MiB): the operator-media run peaked at 11,690 MiB whole-GPU with 2,120 MiB already used
outside the run, i.e. a 9,570 MiB footprint, and the earlier studio runs peaked at 11.1-11.6 GiB
whole-GPU. Headroom is therefore narrow by measurement, not comfortable.

* **VRAM available to Comfy** = *driver-reported* free VRAM (``nvidia-smi``) + the VRAM Comfy's
  own allocator already holds (``torch_vram_total``). Memory Comfy holds itself (for example a Wan
  model that is already loaded) is reusable by Comfy, so a warm, valid state is not rejected;
  memory held by *other* processes (A1111, desktop apps) is what lowers the number. The floor is
  10,000 MiB (the 9,570 MiB measured footprint plus ~430 MiB margin). The measure is slightly
  conservative: the CUDA context Comfy itself owns is counted as outside use.

  Comfy's own ``/system_stats`` ``vram_free`` is deliberately **not** trusted for the global
  figure: observed live on the target machine it reported 11,056 MiB free while A1111 held
  7,259 MiB and the driver reported 3,298 MiB free, which would have passed an unsafe start. If
  the driver figure cannot be read the check fails closed (blocks) instead of guessing. Below the
  floor the job is warned, not refused.
* **Available host RAM** advisory threshold 16 GB. The three models are 18.1 GB on disk and are memory-mapped
  on a cold load; qualification runs started with 20.8-27 GB available and still dipped to
  0.01-0.05 GB free transiently. Windows counts standby cache as available, so a warm load is not
  penalised. Below the threshold a cold load may thrash the pagefile. This is qualification
  context, never a refusal: the backend attempts allocation and reports any actual failure.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

_MIB = 1024 * 1024


def required_launch_flags(spec: Any) -> tuple[str, ...]:
    """Launch flags a workflow's declared runtime policy requires of the ComfyUI process."""

    policy = (getattr(spec, "backend_defaults", None) or {}).get("runtime_policy")
    if not isinstance(policy, Mapping):
        return ()
    return tuple(str(flag) for flag in policy.get("required_launch_flags") or () if str(flag))


def not_qualified_warning(policy: Any) -> str:
    """The warning for a ``not_qualified`` resource policy, or ``""`` for any other policy.

    Only the declared reason's first sentence is quoted: the pinned Fun Control 1.0.0 reason goes on to say
    qualification is required before queueing, which is no longer true."""

    if not isinstance(policy, Mapping) or policy.get("qualification_status") != "not_qualified":
        return ""
    head = str(policy.get("reason") or "").strip().split(". ", 1)[0].rstrip(".")
    return (
        f"{head or 'This version is NOT QUALIFIED on this hardware'}. It runs anyway; if it fails, "
        "it fails with the real error."
    )


def _host_available_ram_gb() -> float:
    import psutil

    return float(psutil.virtual_memory().available) / 1e9


def _driver_gpu_memory_mib(index: int = 0) -> tuple[float, float] | None:
    """(total, free) MiB as the NVIDIA driver reports them, or None when unreadable."""

    import subprocess

    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "-i",
                str(index),
                "--query-gpu=memory.total,memory.free",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=10,
        )
        total, free = (float(part) for part in out.strip().splitlines()[0].split(","))
        return total, free
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


@dataclass(frozen=True, slots=True)
class ResourceReadinessResult:
    ready: bool
    blocking: tuple[str, ...] = ()
    observations: dict[str, Any] = field(default_factory=dict)
    advisories: tuple[str, ...] = ()
    #: GPU memory below the policy's threshold: a warning, never a refusal (the job runs anyway).
    vram_advisories: tuple[str, ...] = ()
    #: A ``not_qualified`` policy: a warning, never a refusal.
    qualification_advisories: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "ready": bool(self.ready),
            "blocking": list(self.blocking),
            "observations": dict(self.observations),
            "advisories": list(self.advisories),
            "vram_advisories": list(self.vram_advisories),
            "qualification_advisories": list(self.qualification_advisories),
        }

    @property
    def message(self) -> str:
        return "; ".join(self.blocking)

    @property
    def memory_warnings(self) -> tuple[str, ...]:
        """Every warning the job runs anyway with: not qualified, then low GPU memory, then low host RAM."""

        low_ram = self.advisories if self.observations.get("ram_below_floor") else ()
        return (*self.qualification_advisories, *self.vram_advisories, *low_ram)


class WorkflowResourceReadiness:
    def __init__(
        self,
        *,
        ram_probe: Callable[[], float] | None = None,
        gpu_probe: Callable[[int], tuple[float, float] | None] | None = None,
    ) -> None:
        self._ram_probe = ram_probe or _host_available_ram_gb
        self._gpu_probe = gpu_probe or _driver_gpu_memory_mib

    @staticmethod
    def policy_for(spec: Any) -> Mapping[str, Any] | None:
        policy = (getattr(spec, "backend_defaults", None) or {}).get("resource_readiness")
        return policy if isinstance(policy, Mapping) and policy else None

    def evaluate(
        self,
        spec: Any,
        *,
        system_stats: Mapping[str, Any],
        warm_sequence: bool = False,
        owned_warm_reuse: bool = False,
    ) -> ResourceReadinessResult:
        """Observe-only readiness.

        ``warm_sequence`` provides context for the RAM advisory when the same owned runtime is warm.
        ``owned_warm_reuse`` skips the GPU check only when the backend verifies it is reusing the same
        StableNew-owned process for the same workflow and version (a standalone job or a sequence segment)."""

        policy = self.policy_for(spec)
        if policy is None:
            return ResourceReadinessResult(ready=True, observations={"policy": None})
        unqualified = not_qualified_warning(policy)
        blocking: list[str] = []
        advisories: list[str] = []
        vram_advisories: list[str] = []
        observations: dict[str, Any] = {"policy": policy.get("policy")}
        if unqualified:
            observations["qualification_status"] = "not_qualified"

        vram_floor = float(policy.get("min_available_to_comfy_vram_mib") or 0)
        if vram_floor and owned_warm_reuse:
            observations.update(
                vram_floor_mib=round(vram_floor),
                vram_check="skipped_owned_warm_reuse",
            )
        elif vram_floor or unqualified:  # an unqualified policy still needs a readable CUDA device
            devices = [
                device
                for device in (system_stats.get("devices") or [])
                if isinstance(device, Mapping) and str(device.get("type") or "").lower() == "cuda"
            ]
            if not devices:
                blocking.append(
                    "ComfyUI reports no CUDA device, so GPU memory readiness cannot be verified"
                )
            else:
                device = devices[0]
                held_by_comfy = float(device.get("torch_vram_total") or 0) / _MIB
                comfy_reported_free = float(device.get("vram_free") or 0) / _MIB
                driver = self._gpu_probe(int(device.get("index") or 0))
                if driver is None:
                    blocking.append(
                        "the NVIDIA driver's GPU memory figures could not be read, so GPU "
                        "readiness cannot be verified (ComfyUI's own free-memory figure is not "
                        "trusted)"
                    )
                    total = free = available = 0.0
                else:
                    total, free = driver
                    available = free + held_by_comfy
                observations.update(
                    vram_total_mib=round(total),
                    vram_free_mib=round(free),
                    vram_held_by_comfy_mib=round(held_by_comfy),
                    vram_available_to_comfy_mib=round(available),
                    comfy_reported_free_mib=round(comfy_reported_free),
                )
                if vram_floor:
                    observations["vram_floor_mib"] = round(vram_floor)
                if driver is not None and available < vram_floor:
                    # Warn, don't block (owner, 2026-11-28): the floor is a qualification figure, not a
                    # measurement of this job, so the job runs and a real out-of-memory error is the failure.
                    observations["vram_below_floor"] = True
                    vram_advisories.append(
                        f"Low GPU memory: only {available:.0f} MiB is available to ComfyUI, below the "
                        f"old {vram_floor:.0f} MiB readiness threshold ({total - available:.0f} MiB of "
                        f"{total:.0f} MiB is in use, perhaps partly by a job that just finished). "
                        "The job runs anyway; if it runs out of memory, close other GPU applications (for "
                        "example A1111). StableNew will not stop them for you."
                    )

        ram_floor = float(policy.get("min_available_ram_gb") or 0)
        if ram_floor:
            observations.update(ram_floor_gb=round(ram_floor, 1), warm_sequence=warm_sequence)
            try:
                available_ram = float(self._ram_probe())
            except (OSError, RuntimeError, TypeError, ValueError) as exc:
                advisories.append(
                    f"System RAM could not be measured: {exc}. Allocation will be attempted at execution."
                )
            else:
                observations["ram_available_gb"] = round(available_ram, 1)
                if available_ram < ram_floor:
                    observations["ram_below_floor"] = True
                    advisories.append(
                        f"Only {available_ram:.1f} GB of system RAM is available; the qualification-derived "
                        f"cold-load advisory is {ram_floor:.1f} GB. Loading may be slow or fail to allocate"
                        + ("; the owned runtime is already warm." if warm_sequence else ".")
                    )
        return ResourceReadinessResult(
            ready=not blocking,
            blocking=tuple(blocking),
            observations=observations,
            advisories=tuple(advisories),
            vram_advisories=tuple(vram_advisories),
            qualification_advisories=(unqualified,) if unqualified else (),
        )


__all__ = [
    "ResourceReadinessResult",
    "WorkflowResourceReadiness",
    "not_qualified_warning",
    "required_launch_flags",
]
