"""PR-VID-160C commit-aware adjudication: Windows commit-metric conversion, EX2->EX fallback,
owned-process sampling, near-maximum commit / commit-headroom / physical-RAM-floor use recorded
but never a stop (owner rule 2026-11-28; historical runs used these marks as a two-sample stop
rule), a run at maximum usage completes while a real OOM still fails, exactly-one-additional
-submission, no retry, evidence persistence, and owner-only teardown (no GPU, no real Comfy,
no Windows API calls beyond what ctypes structs decode from synthetic bytes)."""

from __future__ import annotations

import argparse
import ctypes
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tools.qualification.vid110.comfy_client import ComfyRunError
from tools.qualification.vid160c import adjudicate as harness
from tools.qualification.vid160c import win_memory
from tools.qualification.vid160c.telemetry import (
    COMMIT_HEADROOM_MARK_GB,
    COMMIT_PERCENT_MARK,
    CONSECUTIVE_SAMPLES,
    RAM_FLOOR_MARK_GB,
    WARN_RAM_GB,
    CommitAwarePeaks,
    CommitAwareResourceSampler,
)

pytestmark = [
    pytest.mark.skipif(sys.platform != "win32", reason="Windows-only ctypes structures"),
    pytest.mark.tool_nightly,
]


# --- Windows commit-metric conversion -------------------------------------------------------------


def test_read_system_commit_converts_pages_to_gb_and_derives_headroom_and_percent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = 4096
    gb_pages = (1024**3) // page

    def fake_get_performance_info(buf_ptr, cb):
        info = ctypes.cast(buf_ptr, ctypes.POINTER(win_memory._PERFORMANCE_INFORMATION)).contents
        info.CommitTotal = 16 * gb_pages
        info.CommitLimit = 64 * gb_pages
        info.CommitPeak = 20 * gb_pages
        info.PhysicalTotal = 32 * gb_pages
        info.PhysicalAvailable = 8 * gb_pages
        info.PageSize = page
        return 1

    monkeypatch.setattr(
        win_memory.ctypes.windll.psapi, "GetPerformanceInfo", fake_get_performance_info
    )

    commit = win_memory.read_system_commit()

    assert commit.commit_total_gb == pytest.approx(16.0, abs=0.01)
    assert commit.commit_limit_gb == pytest.approx(64.0, abs=0.01)
    assert commit.commit_peak_gb == pytest.approx(20.0, abs=0.01)
    assert commit.commit_headroom_gb == pytest.approx(48.0, abs=0.01)  # limit - total
    assert commit.commit_percent == pytest.approx(25.0, abs=0.1)  # 16/64 * 100
    assert commit.physical_total_gb == pytest.approx(32.0, abs=0.01)
    assert commit.physical_available_gb == pytest.approx(8.0, abs=0.01)


def test_read_system_commit_raises_oserror_on_api_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(win_memory.ctypes.windll.psapi, "GetPerformanceInfo", lambda buf_ptr, cb: 0)
    with pytest.raises(OSError, match="GetPerformanceInfo failed"):
        win_memory.read_system_commit()


# --- EX2 -> EX fallback ---------------------------------------------------------------------------


def test_read_process_memory_uses_ex2_fields_when_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gb = 1024**3
    monkeypatch.setattr(win_memory.ctypes.windll.kernel32, "OpenProcess", lambda *a: 12345)
    monkeypatch.setattr(win_memory.ctypes.windll.kernel32, "CloseHandle", lambda h: 1)

    def fake_get_process_memory_info(handle, buf_ptr, cb):
        if cb == ctypes.sizeof(win_memory._PROCESS_MEMORY_COUNTERS_EX2):
            counters = ctypes.cast(
                buf_ptr, ctypes.POINTER(win_memory._PROCESS_MEMORY_COUNTERS_EX2)
            ).contents
            counters.WorkingSetSize = 2 * gb
            counters.PeakWorkingSetSize = 3 * gb
            counters.PrivateUsage = 4 * gb
            counters.PagefileUsage = 4 * gb
            counters.PeakPagefileUsage = 5 * gb
            counters.PrivateWorkingSetSize = int(1.5 * gb)
            counters.SharedCommitUsage = int(0.5 * gb)
            return 1
        return 0  # EX2 unsupported in this fake -- forces the caller to detect via cb size

    monkeypatch.setattr(
        win_memory.ctypes.windll.psapi, "GetProcessMemoryInfo", fake_get_process_memory_info
    )

    mem = win_memory.read_process_memory(999)

    assert mem is not None
    assert mem.working_set_gb == pytest.approx(2.0, abs=0.01)
    assert mem.private_usage_gb == pytest.approx(4.0, abs=0.01)
    assert mem.private_working_set_gb == pytest.approx(1.5, abs=0.01)
    assert mem.shared_commit_gb == pytest.approx(0.5, abs=0.01)


def test_read_process_memory_falls_back_to_ex_when_ex2_call_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gb = 1024**3
    monkeypatch.setattr(win_memory.ctypes.windll.kernel32, "OpenProcess", lambda *a: 12345)
    monkeypatch.setattr(win_memory.ctypes.windll.kernel32, "CloseHandle", lambda h: 1)

    def fake_get_process_memory_info(handle, buf_ptr, cb):
        if cb == ctypes.sizeof(win_memory._PROCESS_MEMORY_COUNTERS_EX2):
            return 0  # EX2 fails entirely (older OS/Python combination)
        counters = ctypes.cast(
            buf_ptr, ctypes.POINTER(win_memory._PROCESS_MEMORY_COUNTERS_EX)
        ).contents
        counters.WorkingSetSize = 2 * gb
        counters.PeakWorkingSetSize = 3 * gb
        counters.PrivateUsage = 4 * gb
        counters.PagefileUsage = 4 * gb
        counters.PeakPagefileUsage = 5 * gb
        return 1

    monkeypatch.setattr(
        win_memory.ctypes.windll.psapi, "GetProcessMemoryInfo", fake_get_process_memory_info
    )

    mem = win_memory.read_process_memory(999)

    assert mem is not None
    assert mem.working_set_gb == pytest.approx(2.0, abs=0.01)
    assert mem.private_working_set_gb is None  # EX2-only field absent on fallback
    assert mem.shared_commit_gb is None


def test_read_process_memory_returns_none_when_process_cannot_be_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(win_memory.ctypes.windll.kernel32, "OpenProcess", lambda *a: 0)
    assert win_memory.read_process_memory(999999) is None


# --- near-max observations: helper to drive the sampler without threads/real APIs --------------


def _sampler_with_fakes(
    monkeypatch: pytest.MonkeyPatch,
    *,
    ram_series: list[float],
    commit_series: list[tuple[float, float]] | None = None,  # (commit_total_gb, commit_limit_gb)
) -> CommitAwareResourceSampler:
    sampler = CommitAwareResourceSampler.__new__(CommitAwareResourceSampler)
    sampler.interval = 0.5
    sampler.peaks = CommitAwarePeaks(sample_interval_s=0.5)
    sampler._lock = threading.Lock()
    sampler._log = None
    sampler._t0 = 0.0
    sampler._comfy_pid = None

    import tools.qualification.vid160c.telemetry as telemetry_mod

    monkeypatch.setattr(telemetry_mod, "_gpu_sample", lambda: (1000, 50, 100.0, 10))

    ram_iter = iter(ram_series)
    commit_iter = iter(commit_series or [])

    fake_psutil = SimpleNamespace(
        virtual_memory=lambda: SimpleNamespace(available=next(ram_iter) * 1e9),
        swap_memory=lambda: SimpleNamespace(used=0, percent=1.0),
    )
    import sys as _sys

    monkeypatch.setitem(_sys.modules, "psutil", fake_psutil)

    def fake_commit():
        total, limit = next(commit_iter)
        headroom = limit - total
        percent = (total / limit * 100.0) if limit else 0.0
        return SimpleNamespace(
            commit_total_gb=total,
            commit_limit_gb=limit,
            commit_peak_gb=total,
            commit_headroom_gb=headroom,
            commit_percent=percent,
            physical_total_gb=32.0,
            physical_available_gb=0.0,
        )

    if commit_series:
        monkeypatch.setattr(telemetry_mod, "read_system_commit", fake_commit)
    else:
        monkeypatch.setattr(
            telemetry_mod, "read_system_commit", lambda: (_ for _ in ()).throw(OSError())
        )
    return sampler


def test_low_physical_ram_with_healthy_commit_is_a_warning_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The exact PR-VID-160C first-run reading: 0.77 GB available physical RAM, ~48 GB commit
    headroom -- recorded as a warning, no abort, no historical stop condition noted."""

    sampler = _sampler_with_fakes(
        monkeypatch,
        ram_series=[0.98, 0.77, 0.77],
        commit_series=[(16.0, 64.0), (16.5, 64.0), (16.5, 64.0)],  # ~48 GB headroom throughout
    )
    for _ in range(3):
        sampler._sample()
    assert sampler.abort_reason() == ""
    assert sampler.peaks.warn_ram_low_seen is True  # still recorded as a warning
    assert sampler.peaks.ram_available_min_gb == pytest.approx(0.77, abs=0.01)
    peaks = sampler.peaks.as_dict()
    assert peaks["ram_below_warn_samples"] == 3
    assert peaks["near_max_first_seen"] == ""


def test_commit_at_maximum_is_recorded_with_time_near_max_and_never_aborts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sampler = _sampler_with_fakes(
        monkeypatch,
        ram_series=[10.0, 10.0, 10.0, 10.0],
        commit_series=[(62.5, 64.0), (63.0, 64.0), (63.5, 64.0), (63.9, 64.0)],  # 97.7%..99.8%
    )
    for _ in range(4):
        sampler._sample()
    assert sampler.abort_reason() == ""
    peaks = sampler.peaks.as_dict()
    assert peaks["commit_percent_peak"] == pytest.approx(99.84, abs=0.01)
    assert peaks["commit_percent_near_max_samples"] == 4
    assert peaks["commit_percent_near_max_seconds"] == pytest.approx(2.0)
    assert peaks["commit_percent_near_max_longest_streak_samples"] == 4
    assert peaks["commit_headroom_near_max_samples"] == 2  # 0.5 and 0.1 GB headroom
    assert peaks["commit_headroom_min_gb"] == pytest.approx(0.1, abs=0.01)
    first = str(peaks["near_max_first_seen"])
    assert "system commit" in first and "not a stop" in first
    assert "stop_reason" not in peaks


def test_commit_headroom_below_the_mark_is_recorded_without_an_abort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A small synthetic limit isolates the headroom mark from the percent mark (they are coupled
    # for limits >= ~33 GB).
    sampler = _sampler_with_fakes(
        monkeypatch,
        ram_series=[10.0, 10.0],
        commit_series=[(19.2, 20.0), (19.25, 20.0)],  # 0.8, 0.75 GB headroom; 96.0%, 96.25%
    )
    sampler._sample()
    sampler._sample()
    assert sampler.abort_reason() == ""
    assert sampler.peaks.commit_headroom_near_max.longest_streak == 2
    assert sampler.peaks.commit_percent_near_max.samples == 0
    assert "commit headroom" in sampler.peaks.near_max_first_seen


def test_former_emergency_ram_floor_is_record_only(monkeypatch: pytest.MonkeyPatch) -> None:
    sampler = _sampler_with_fakes(
        monkeypatch,
        ram_series=[0.2, 0.1, 0.4],  # below the former emergency floor for two samples
        commit_series=[(5.0, 64.0), (5.0, 64.0), (5.0, 64.0)],  # huge healthy commit headroom
    )
    for _ in range(3):
        sampler._sample()
    assert sampler.abort_reason() == ""
    peaks = sampler.peaks.as_dict()
    assert peaks["ram_below_floor_samples"] == 2
    assert peaks["ram_below_floor_seconds"] == pytest.approx(1.0)
    assert peaks["ram_available_min_gb"] == pytest.approx(0.1, abs=0.01)
    assert "former emergency floor" in str(peaks["near_max_first_seen"])


def test_near_max_marks_keep_the_historical_values() -> None:
    assert WARN_RAM_GB == 1.0
    assert RAM_FLOOR_MARK_GB == 0.25
    assert COMMIT_PERCENT_MARK == 97.0
    assert COMMIT_HEADROOM_MARK_GB == 1.0
    assert CONSECUTIVE_SAMPLES == 2


# --- a run at maximum usage completes; a real OOM still fails ------------------------------------


class _FakeClient:
    def __init__(self, wait_error: Exception | None) -> None:
        self._wait_error = wait_error

    def upload_image(self, path: Path) -> str:
        return path.name

    def queue(self, graph: object) -> str:
        return "p1"

    def wait(self, prompt_id: str, **kwargs: object) -> dict:
        if self._wait_error is not None:
            raise self._wait_error
        abort_reason = kwargs["abort_reason"]
        assert callable(abort_reason) and abort_reason() == ""
        return {"outputs": {"9": {"videos": [{"filename": "out.mp4"}]}}}

    def output_files(self, entry: dict) -> list:
        return [f for n in entry["outputs"].values() for f in n["videos"]]

    def download(self, descriptor: dict, target: Path) -> Path:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"mp4")
        return target


def _wire_adjudication(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wait_error: Exception | None
) -> None:
    import contextlib

    from src.video import comfy_process_manager as cpm

    sampler = _sampler_with_fakes(
        monkeypatch,
        ram_series=[0.1, 0.1, 0.1],
        commit_series=[(63.5, 64.0)] * 3,  # ~99% commit, 0.5 GB headroom throughout
    )
    snapshot = SimpleNamespace(
        commit_total_gb=63.5,
        commit_limit_gb=64.0,
        commit_headroom_gb=0.5,
        commit_percent=99.2,
        physical_available_gb=0.1,
    )
    monkeypatch.setattr(win_memory, "read_system_commit", lambda: snapshot)  # baseline read
    for _ in range(3):
        sampler._sample()

    config = SimpleNamespace(base_url="http://x", command=["comfy", "--base-directory", "b"])
    manager = SimpleNamespace(ensure_running=Mock(), pid=4321, owns_process=True)
    monkeypatch.setattr(cpm, "build_default_comfy_process_config", lambda: config)
    monkeypatch.setattr(cpm, "ComfyProcessManager", lambda _cfg: manager)
    monkeypatch.setattr(harness, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(harness, "verify_dependencies", lambda _url: [])
    monkeypatch.setattr(harness, "stage_pose_video", lambda _cmd, src: src.name)
    monkeypatch.setattr(harness, "ComfyClient", lambda _url: _FakeClient(wait_error))
    monkeypatch.setattr(
        harness, "CommitAwareResourceSampler", lambda **_kw: contextlib.nullcontext(sampler)
    )


def test_adjudication_at_maximum_commit_and_ram_completes_and_records_near_max(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _wire_adjudication(monkeypatch, tmp_path, wait_error=None)
    evidence: dict = {}
    args = argparse.Namespace(reference_image="ref.png", pose_video="pose.mp4")
    assert harness._run_adjudication(harness._Stack(), args, evidence) == 0
    assert evidence["status"] == "completed"
    peaks = evidence["peaks"]
    assert peaks["commit_percent_near_max_samples"] == 3
    assert peaks["ram_below_floor_samples"] == 3
    assert peaks["near_max_first_seen"]


def test_adjudication_still_fails_on_a_real_oom(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _wire_adjudication(monkeypatch, tmp_path, wait_error=ComfyRunError("CUDA out of memory"))
    evidence: dict = {}
    args = argparse.Namespace(reference_image="ref.png", pose_video="pose.mp4")
    assert harness._run_adjudication(harness._Stack(), args, evidence) == 1
    assert evidence["status"] == "comfy_run_error"
    assert "out of memory" in evidence["error"]
    assert evidence["peaks"]["commit_percent_near_max_samples"] == 3


# --- exactly-one-additional-submission / no retry / evidence / teardown --------------------------


def test_main_stops_before_building_anything_when_an_external_comfy_is_serving(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    built: list[str] = []
    monkeypatch.setattr(harness, "preflight", lambda: {"endpoint_state": "healthy"})
    monkeypatch.setattr(harness, "run_adjudication", lambda *_a: built.append("ran") or 0)
    assert harness.main(["ref.png", "pose.mp4"]) == 3
    assert built == []
    assert "never adopts or restarts" in capsys.readouterr().out


def test_dry_run_never_calls_run_adjudication(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[str] = []
    monkeypatch.setattr(harness, "preflight", lambda: {"endpoint_state": "free"})
    monkeypatch.setattr(harness, "run_adjudication", lambda *_a: built.append("ran") or 0)
    assert harness.main(["ref.png", "pose.mp4", "--dry"]) == 0
    assert built == []


def test_run_adjudication_calls_the_stack_exactly_once_and_never_retries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(harness, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(harness, "preflight", lambda: {"endpoint_state": "free"})
    monkeypatch.setattr(harness, "_teardown", lambda _stack: (False, []))
    calls: list[str] = []

    def failing_run(stack, args, evidence):
        calls.append("attempt")
        evidence["status"] = "dependency_blocked"
        return 1

    monkeypatch.setattr(harness, "_run_adjudication", failing_run)
    assert (
        harness.run_adjudication(argparse.Namespace(reference_image="ref.png", pose_video="p.mp4"))
        == 1
    )
    assert calls == ["attempt"]
    data = json.loads((tmp_path / "reports" / "evidence.json").read_text(encoding="utf-8"))
    assert data["status"] == "dependency_blocked"


def test_run_adjudication_writes_partial_evidence_and_tears_down_on_exception(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(harness, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(harness, "preflight", lambda: {"endpoint_state": "free"})
    teardown_calls: list[int] = []

    def teardown(_stack):
        teardown_calls.append(1)
        return False, []

    monkeypatch.setattr(harness, "_teardown", teardown)

    def aborting_run(stack, args, evidence):
        evidence["prompt_id"] = "in-flight"
        raise RuntimeError("GPU lost")

    monkeypatch.setattr(harness, "_run_adjudication", aborting_run)
    with pytest.raises(RuntimeError, match="GPU lost"):
        harness.run_adjudication(argparse.Namespace(reference_image="ref.png", pose_video="p.mp4"))
    assert teardown_calls == [1]
    data = json.loads((tmp_path / "reports" / "evidence.json").read_text(encoding="utf-8"))
    assert data["prompt_id"] == "in-flight"
    assert "GPU lost" in data["aborted"]


def test_teardown_stops_only_a_process_this_run_owns() -> None:
    owned_manager = SimpleNamespace(owns_process=True, stop=Mock())
    stack = harness._Stack(manager=owned_manager)
    owned, errors = harness._teardown(stack)
    assert owned is True and errors == []
    owned_manager.stop.assert_called_once()
