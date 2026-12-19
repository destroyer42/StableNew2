"""Offline physical-target evidence for video. No probing, graph checks or dispatch.

The caller supplies an independently selected identity and current, identity-bound
decisions from outside telemetry. This module issues neither grants nor qualification.
A passing observation says nothing about workflow fit, launch flags, holds or routing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class TargetIdentity:
    host_id: str
    device_id: str
    runtime_id: str
    platform: str
    accelerator: str


@dataclass(frozen=True, slots=True)
class CudaMemory:
    """Target-local driver and allocator readings, all in bytes."""

    dedicated_total: int
    driver_free: int
    comfy_held: int
    host_available: int


@dataclass(frozen=True, slots=True)
class UnifiedMemory:
    """One shared pool in bytes. Never add host and device figures."""

    total: int
    available: int


@dataclass(frozen=True, slots=True)
class TargetEvidence:
    target: TargetIdentity
    observed_at_s: int
    source: Literal["target_probe", "loopback_stats"]
    memory: CudaMemory | UnifiedMemory | None


@dataclass(frozen=True, slots=True)
class TargetAssessment:
    blockers: tuple[str, ...]

    @property
    def evidence_accepted(self) -> bool:
        return not self.blockers

    @property
    def automatic_routing_allowed(self) -> bool:
        return False


def _identified(target: TargetIdentity | None) -> bool:
    return isinstance(target, TargetIdentity) and all(
        isinstance(value, str) and value.strip() and value == value.strip()
        for value in (
            target.host_id,
            target.device_id,
            target.runtime_id,
            target.platform,
            target.accelerator,
        )
    )


def _count(value: int) -> bool:
    return type(value) is int and value >= 0


def _valid_memory(evidence: TargetEvidence) -> bool:
    memory = evidence.memory
    if evidence.target.accelerator == "cuda":
        return (
            isinstance(memory, CudaMemory)
            and all(
                _count(n)
                for n in (
                    memory.dedicated_total,
                    memory.driver_free,
                    memory.comfy_held,
                    memory.host_available,
                )
            )
            and memory.dedicated_total > 0
            and memory.driver_free + memory.comfy_held <= memory.dedicated_total
        )
    return (
        isinstance(memory, UnifiedMemory)
        and _count(memory.total)
        and _count(memory.available)
        and memory.total > 0
        and memory.available <= memory.total
    )


def assess_target_evidence(
    evidence: TargetEvidence | None,
    *,
    expected: TargetIdentity | None,
    now_s: int,
    max_age_s: int,
    authorized: TargetIdentity | None = None,
    qualified: TargetIdentity | None = None,
) -> TargetAssessment:
    """Compare a snapshot with independent inputs. Times are integer Unix seconds.

    Pass None for missing or expired decisions. Qualification must already apply
    to the intended workload. Numeric capacity thresholds stay with workflow policy.
    """
    if not _identified(expected):
        return TargetAssessment(("unknown_target",))
    if not isinstance(evidence, TargetEvidence) or not _identified(evidence.target):
        return TargetAssessment(("incomplete_evidence",))
    target = evidence.target
    if target != expected:
        return TargetAssessment(("target_mismatch",))

    blockers = []
    if (target.platform, target.accelerator) == ("macos", "mps"):
        blockers.append("mac_disabled")
    elif (target.platform, target.accelerator) != ("windows", "cuda"):
        return TargetAssessment(("unsupported_target",))

    if evidence.source != "target_probe":
        blockers.append("unverified_source")
    if not all(_count(n) for n in (now_s, max_age_s, evidence.observed_at_s)) or max_age_s == 0:
        blockers.append("invalid_time")
    elif evidence.observed_at_s > now_s:
        blockers.append("future_evidence")
    elif now_s - evidence.observed_at_s > max_age_s:
        blockers.append("stale_evidence")
    if not _valid_memory(evidence):
        blockers.append("invalid_memory")
    if authorized != target:
        blockers.append("unauthorized_target")
    if qualified != target:
        blockers.append("unqualified_target")
    return TargetAssessment(tuple(blockers))
