"""PR-AI-QUAL-114 privilege boundary: the harness and every child are standard-user.

Process evidence is real (the bounded runner and its job object); elevation/token answers are injected where a test must
simulate the privileged case. Nothing here needs, or can create, a privileged process. Capture start/stop/cleanup is covered
by test_ai114e_capture_control.py.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.ai_assist.host import HostMemory  # noqa: E402
from src.ai_assist.manifests import load_model_registry  # noqa: E402
from tests.ai_assist.ai113_support import CANARY, JournalProvider  # noqa: E402
from tools.qualification.ai111 import d12a, physical, tokens  # noqa: E402
from tools.qualification.ai111 import plan as plan_module  # noqa: E402
from tools.qualification.ai111.ownership import OwnedSessionMonitor, OwnershipPolicy  # noqa: E402

pytestmark = pytest.mark.tool_nightly

windows_only = pytest.mark.skipif(os.name != "nt", reason="job objects and tokens are Windows-only")
PYTHON = getattr(sys, "_base_executable", sys.executable)

#: The AI-113 journal canary, extended to report its own token exactly as the real canary does.
STANDARD_USER_CANARY = CANARY.replace(
    "print(done.stdout.strip())",
    "import ctypes\nprint(done.stdout.strip(), int(bool(ctypes.windll.shell32.IsUserAnAdmin())))",
)


def _monitor(tmp_path: Path, **kwargs) -> OwnedSessionMonitor:
    journal = tmp_path / "journal.jsonl"
    return OwnedSessionMonitor(
        OwnershipPolicy(),
        [JournalProvider("connections", journal), JournalProvider("files", journal)],
        kind="hermetic",
        canary_script=STANDARD_USER_CANARY.format(journal=str(journal), silent=False),
        **kwargs,
    )


# -- the probes ---------------------------------------------------------------------------------------------------------


@windows_only
def test_the_token_probes_read_this_process_and_a_live_child(tmp_path: Path) -> None:
    mine = tokens.current_process_elevated()
    assert mine in (True, False)
    assert tokens.process_token_elevated(os.getpid()) is mine
    assert (
        tokens.process_token_elevated(0x7FFFFFF0) is None
    )  # no such process: unknown, never "not elevated"
    assert isinstance(tokens.in_performance_log_users(), bool)


# -- the harness itself must be unelevated ------------------------------------------------------------------------------


@pytest.mark.parametrize("answer", [True, None])
def test_an_elevated_or_unreadable_harness_token_is_refused(tmp_path: Path, answer) -> None:
    monitor = _monitor(tmp_path, forbid_elevation=True, self_elevated=lambda: answer)
    assert any(p.startswith("privilege:") for p in monitor.provider_problems())


@windows_only
def test_a_session_with_an_elevated_harness_refuses_before_creating_anything(
    tmp_path: Path,
) -> None:
    monitor = _monitor(tmp_path, forbid_elevation=True, self_elevated=lambda: True)
    result = physical.run_session(
        plan={},
        paths=None,
        stage="A",
        arms=[],
        cases=[],
        authorization_text="x",
        monitor=monitor,
    )
    assert result["verdict"] == "NOT TESTED" and any("privilege" in r for r in result["refused"])


def test_an_unelevated_harness_passes_the_privilege_check(tmp_path: Path) -> None:
    monitor = _monitor(tmp_path, forbid_elevation=True, self_elevated=lambda: False)
    assert not [p for p in monitor.provider_problems() if p.startswith("privilege:")]


# -- the canary child and the live child --------------------------------------------------------------------------------


@windows_only
def test_the_canary_proves_a_non_elevated_child_or_the_monitor_is_not_ready(tmp_path: Path) -> None:
    if tokens.current_process_elevated() is not False:
        pytest.skip("needs an unelevated test process")
    monitor = _monitor(tmp_path, forbid_elevation=True, self_elevated=lambda: False)
    report = monitor.run_canary()
    assert report["saw"]["standard_user"] is True and report["passed"], report
    assert monitor.records[-1].child_token_elevated is False
    assert monitor.readiness() == []


@windows_only
def test_a_canary_that_cannot_show_its_token_fails_readiness(tmp_path: Path) -> None:
    journal = tmp_path / "journal.jsonl"
    monitor = OwnedSessionMonitor(
        OwnershipPolicy(),
        [JournalProvider("connections", journal), JournalProvider("files", journal)],
        kind="hermetic",
        canary_script=CANARY.format(journal=str(journal), silent=False),  # prints only a pid
        forbid_elevation=True,
        self_elevated=lambda: False,
    )
    monitor.run_canary()
    assert any("privilege" in p for p in monitor.readiness())


@windows_only
def test_a_child_whose_token_reads_as_elevated_is_stopped_through_the_runner(
    tmp_path: Path,
) -> None:
    monitor = _monitor(
        tmp_path,
        forbid_elevation=True,
        self_elevated=lambda: False,
        token_probe=lambda pid: True,
    )
    outcome = monitor.runner()(
        [PYTHON, "-I", "-c", "import time; time.sleep(60)"],
        timeout_seconds=60.0,
        max_stdout_bytes=1024,
    )
    record = monitor.records[-1]
    assert outcome.cancelled and "child_token_elevated" in record.violations
    assert record.child_token_elevated is True
    assert record.process["complete"] is True and record.process["active_after_teardown"] == 0


@windows_only
def test_a_real_unelevated_child_token_is_read_and_recorded(tmp_path: Path) -> None:
    if tokens.current_process_elevated() is not False:
        pytest.skip("needs an unelevated test process")
    monitor = _monitor(tmp_path, forbid_elevation=True, self_elevated=lambda: False)
    monitor.runner()(
        [PYTHON, "-I", "-c", "import time; time.sleep(1.0)"],
        timeout_seconds=30.0,
        max_stdout_bytes=1024,
    )
    record = monitor.records[-1]
    assert record.child_token_elevated is False and "child_token_elevated" not in record.violations


# -- D12a attestation and the resource gate ----------------------------------------------------------------------------


def test_d12a_refuses_without_an_operator_attestation(tmp_path: Path) -> None:
    from tests.tools import test_ai114_d12a as d12a_tests

    archive, intent = d12a_tests._archive(tmp_path)
    with pytest.raises(d12a.D12aRefused, match="attestation"):
        d12a.run_d12a(
            archive=archive,
            passive_manifest=d12a_tests._manifest(tmp_path, archive),
            evidence_root=tmp_path / "run",
            monitor=d12a_tests.FakeMonitor([]),  # type: ignore[arg-type]
            authorization_text="owner",
            attestation="  ",
            intent=intent,
            passive_manifest_sha256=None,
        )


REGISTRY = load_model_registry(plan_module.REGISTRY_PATH)
Q5 = "qwen3.5-9b-q5_k_m-unsloth"


def _mem(available: float, commit: float):
    return lambda: HostMemory(available_gib=available, commit_headroom_gib=commit)


def test_the_9b_q5_requirement_is_model_size_plus_four_gib_in_both_measures() -> None:
    report, problems = physical.resource_check(_mem(11.0, 11.0), REGISTRY, [Q5])
    assert round(report["per_arm_requirement_gib"][Q5], 2) == 10.13 and problems == []
    assert report["warnings"], "11 GiB is under the preferred 12 GiB"
    # Owner rule 2026-11-28: a host below the requirement is recorded, never refused.
    low_ram, refused_ram = physical.resource_check(_mem(10.0, 30.0), REGISTRY, [Q5])
    low_commit, refused_commit = physical.resource_check(_mem(30.0, 10.0), REGISTRY, [Q5])
    assert refused_ram == [] and refused_commit == []
    assert (
        len(low_ram["below_requirement"]) == 1
        and "available RAM" in low_ram["below_requirement"][0]
    )
    assert (
        len(low_commit["below_requirement"]) == 1
        and "commit headroom" in low_commit["below_requirement"][0]
    )
    assert any("session still starts" in warning for warning in low_ram["warnings"])
    at_maximum, refused = physical.resource_check(_mem(0.1, 0.2), REGISTRY, [Q5])
    assert refused == [] and len(at_maximum["below_requirement"]) == 2


def test_twelve_gib_available_meets_the_preferred_level_without_a_warning() -> None:
    report, problems = physical.resource_check(_mem(12.5, 20.0), REGISTRY, [Q5])
    assert problems == [] and report["warnings"] == []


def _sampler(tmp_path: Path, readings: list) -> physical._Sampler:
    safety = dict(plan_module.SAFETY, sample_seconds=0.0)
    values = iter(readings)

    def probe():
        try:
            return next(values)
        except StopIteration:
            return readings[-1]

    return physical._Sampler(tmp_path, safety, memory_probe=probe)


def test_the_sampler_records_host_memory_at_maximum_and_never_aborts_on_it(tmp_path: Path) -> None:
    # Owner rule 2026-11-28: many consecutive samples far below both old abort levels are observations only.
    low = HostMemory(available_gib=0.05, commit_headroom_gib=0.1)
    sampler = _sampler(tmp_path, [HostMemory(8.0, 8.0), *([low] * 20)])
    for _ in range(21):
        memory = sampler.memory_probe()
        assert memory is not None
        sampler._observe(memory)
    assert sampler.abort_reason == ""
    seen = sampler.observations()
    assert seen["samples"] == 21 and seen["near_maximum_samples"] == 20
    assert seen["min_available_gib"] == 0.05 and seen["min_commit_headroom_gib"] == 0.1
    assert (
        seen["near_maximum_available_gib_marker"]
        == plan_module.SAFETY["physical_available_gib_abort"]
    )


def test_the_sampler_loop_keeps_running_at_maximum_and_reports_how_long(tmp_path: Path) -> None:
    import threading

    low = HostMemory(available_gib=0.05, commit_headroom_gib=0.1)
    count = 0
    enough = threading.Event()

    def probe():
        nonlocal count
        count += 1
        if count >= 12:
            enough.set()
        return low

    safety = dict(plan_module.SAFETY, sample_seconds=0.01)
    sampler = physical._Sampler(tmp_path, safety, memory_probe=probe)
    sampler.start()
    assert enough.wait(10)
    sampler.close()
    assert sampler.abort_reason == ""
    seen = sampler.observations()
    assert seen["near_maximum_samples"] >= 12 and seen["longest_near_maximum_seconds"] >= 0.12
    rows = (tmp_path / "telemetry.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(rows) >= 12 and all('"near_maximum": true' in row for row in rows)


def test_the_sampler_still_aborts_when_memory_telemetry_cannot_be_read(tmp_path: Path) -> None:
    readings = iter([HostMemory(8.0, 8.0), None, HostMemory(8.0, 8.0), None, None])
    safety = dict(plan_module.SAFETY, sample_seconds=0.001)
    sampler = physical._Sampler(tmp_path, safety, memory_probe=lambda: next(readings))
    sampler.start()
    sampler._thread.join(10)
    assert sampler.abort_reason == "host memory telemetry unreadable"
    sampler.close()


def test_gpu_memory_growth_is_recorded_and_only_an_unreadable_gpu_or_busy_gpu_refuses() -> None:
    probe = physical.nvidia_smi_probe()
    answers = iter([(0, "5, 1000\n"), (0, "5, 11000\n"), (0, "90, 11000\n"), (1, "5, 0\n")])
    probe.query = lambda: next(answers)  # type: ignore[method-assign]
    assert probe() == []
    assert probe() == [], "VRAM growth far past the old 2048 MiB stop is an observation"
    assert probe.last_reading is not None
    assert probe.last_reading["memory_growth_mib"] == 10000.0
    assert probe.last_reading["memory_growth_near_maximum"] is True
    assert probe() == ["gpu: utilization 90% (another workload is running)"]
    assert probe() == ["gpu: nvidia-smi failed"]

    def broken():
        raise OSError("no nvidia-smi")

    probe.query = broken  # type: ignore[method-assign]
    assert probe() == ["gpu: nvidia-smi could not be read"]


def test_unreadable_memory_refuses_and_baseline_only_sessions_need_nothing() -> None:
    _, problems = physical.resource_check(lambda: None, REGISTRY, [Q5])
    assert problems == ["memory could not be read"]
    _, none_needed = physical.resource_check(_mem(1.0, 1.0), REGISTRY, ["B0_identity"])
    assert none_needed == []
