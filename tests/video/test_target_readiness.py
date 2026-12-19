"""Synthetic physical observations only. No target discovery or live probes."""

from dataclasses import replace

import pytest

from src.video.target_readiness import (
    CudaMemory,
    TargetEvidence,
    TargetIdentity,
    UnifiedMemory,
    assess_target_evidence,
)

GIB = 2**30
PC = TargetIdentity("pc", "gpu-a", "runtime-1", "windows", "cuda")
MAC = TargetIdentity("mac", "soc-a", "runtime-2", "macos", "mps")
CUDA = CudaMemory(12 * GIB, 3 * GIB, 7 * GIB, 20 * GIB)
MPS = UnifiedMemory(64 * GIB, 40 * GIB)
OBS = TargetEvidence(PC, 100, "target_probe", CUDA)


def _assess(evidence=OBS, **changes):
    inputs = {"expected": PC, "authorized": PC, "qualified": PC, "now_s": 110, "max_age_s": 10}
    return assess_target_evidence(evidence, **(inputs | changes))


def test_complete_cuda_at_age_limit_never_routes():
    result = _assess()
    assert result.evidence_accepted
    assert not result.automatic_routing_allowed
    # A measured low value is distinct from missing telemetry.
    assert _assess(replace(OBS, memory=CudaMemory(12 * GIB, 0, 0, 0))).evidence_accepted


def test_loopback_is_neither_permission_nor_qualification():
    local = replace(OBS, source="loopback_stats")
    result = assess_target_evidence(local, expected=PC, now_s=100, max_age_s=10)
    assert result.blockers == ("unverified_source", "unauthorized_target", "unqualified_target")
    assert _assess(local).blockers == ("unverified_source",)
    assert not _assess(replace(OBS, source="unknown")).evidence_accepted


@pytest.mark.parametrize("field", ["host_id", "device_id", "runtime_id"])
def test_every_decision_is_bound_to_the_physical_runtime(field):
    other = replace(PC, **{field: "different"})
    assert _assess(replace(OBS, target=other)).blockers == ("target_mismatch",)
    assert _assess(authorized=other).blockers == ("unauthorized_target",)
    assert _assess(qualified=other).blockers == ("unqualified_target",)
    assert _assess(replace(OBS, target=replace(PC, **{field: " "}))).blockers == (
        "incomplete_evidence",
    )


def test_missing_inputs_fail_closed():
    assert _assess(None).blockers == ("incomplete_evidence",)
    assert _assess(expected=None).blockers == ("unknown_target",)
    assert _assess(qualified=None).blockers == ("unqualified_target",)
    assert _assess(authorized=None).blockers == ("unauthorized_target",)


@pytest.mark.parametrize(
    "target",
    [
        replace(PC, platform="linux"),
        replace(PC, accelerator="mps"),
        replace(MAC, accelerator="cuda"),
        replace(PC, accelerator="cpu"),
    ],
)
def test_unsupported_pairs_even_with_matching_decisions(target):
    result = _assess(
        replace(OBS, target=target), expected=target, authorized=target, qualified=target
    )
    assert result.blockers == ("unsupported_target",)


@pytest.mark.parametrize(
    "changes,reason",
    [
        ({"now_s": 111}, "stale_evidence"),
        ({"now_s": 99}, "future_evidence"),
        ({"max_age_s": 0}, "invalid_time"),
        ({"now_s": float("nan")}, "invalid_time"),
    ],
)
def test_freshness(changes, reason):
    assert _assess(**changes).blockers == (reason,)
    assert _assess(replace(OBS, observed_at_s=None)).blockers == ("invalid_time",)


@pytest.mark.parametrize(
    "memory",
    [
        None,
        MPS,
        replace(CUDA, driver_free=None),
        replace(CUDA, comfy_held=-1),
        replace(CUDA, driver_free=6 * GIB),
        replace(CUDA, host_available=True),
        replace(CUDA, dedicated_total=float("inf")),
    ],
)
def test_missing_impossible_or_shared_cuda_readings(memory):
    assert _assess(replace(OBS, memory=memory)).blockers == ("invalid_memory",)


def test_mps_has_one_pool_and_is_ineligible_even_with_matching_decisions():
    snapshot = TargetEvidence(MAC, 100, "target_probe", MPS)
    decisions = {"expected": MAC, "authorized": MAC, "qualified": MAC}
    result = _assess(snapshot, **decisions)
    assert result.blockers == ("mac_disabled",)
    assert not result.evidence_accepted
    assert not result.automatic_routing_allowed
    for invalid in (CUDA, None, UnifiedMemory(64 * GIB, 65 * GIB)):
        assert "invalid_memory" in _assess(replace(snapshot, memory=invalid), **decisions).blockers
