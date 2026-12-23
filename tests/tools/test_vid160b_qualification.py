"""PR-VID-160B qualification harness: graph freeze, exactly-one-submit, external-runtime refusal,
no retry, near-maximum resource use recorded but never a stop (owner rule 2026-11-28), real
failures (OOM / timeout) still fail, evidence persistence on abort, owned-runtime cleanup (no GPU,
no real Comfy, no queue)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tools.qualification.vid110.comfy_client import ComfyRunError
from tools.qualification.vid160b import graph as graph_mod
from tools.qualification.vid160b import run as harness
from tools.qualification.vid160b.telemetry import (
    HIGH_SWAP_MARK_PERCENT,
    LOW_RAM_MARK_CONSECUTIVE,
    LOW_RAM_MARK_GB,
    ProbePeaks,
    ProbeResourceSampler,
)

pytestmark = pytest.mark.tool_nightly

# --- graph freeze -----------------------------------------------------------------------------


def test_frozen_graph_uses_only_the_required_node_classes() -> None:
    spec = graph_mod.ProbeSpec(reference_image="ref.png")
    wf = graph_mod.build_probe_graph(spec)
    assert graph_mod.validate_graph(wf) == []
    classes = {node["class_type"] for node in wf.values()}
    assert classes == graph_mod.REQUIRED_NODE_CLASSES
    assert "UnetLoaderGGUF" in classes and "WanAnimateToVideo" in classes


def test_frozen_graph_omits_pose_face_background_character_mask_inputs() -> None:
    spec = graph_mod.ProbeSpec(reference_image="ref.png")
    wf = graph_mod.build_probe_graph(spec)
    animate_inputs = next(
        n["inputs"] for n in wf.values() if n["class_type"] == "WanAnimateToVideo"
    )
    for excluded in ("pose_video", "face_video", "background_video", "character_mask"):
        assert excluded not in animate_inputs


def test_graph_rejects_dimensions_not_divisible_by_16() -> None:
    with pytest.raises(ValueError, match="divisible by 16"):
        graph_mod.build_probe_graph(graph_mod.ProbeSpec(reference_image="ref.png", width=257))


def test_graph_rejects_an_invalid_length() -> None:
    with pytest.raises(ValueError, match="length must be"):
        graph_mod.build_probe_graph(graph_mod.ProbeSpec(reference_image="ref.png", length=10))


def test_validate_graph_flags_a_dangling_link() -> None:
    wf = graph_mod.build_probe_graph(graph_mod.ProbeSpec(reference_image="ref.png"))
    wf["11"]["inputs"]["model"] = ["999", 0]
    problems = graph_mod.validate_graph(wf)
    assert any("missing node 999" in p for p in problems)


def test_validate_graph_flags_a_non_frozen_node_class() -> None:
    wf = graph_mod.build_probe_graph(graph_mod.ProbeSpec(reference_image="ref.png"))
    wf["16"] = {"class_type": "DWPreprocessor", "inputs": {}}
    problems = graph_mod.validate_graph(wf)
    assert any("non-frozen class DWPreprocessor" in p for p in problems)


# --- external-runtime refusal -------------------------------------------------------------------


def test_main_stops_before_building_anything_when_an_external_comfy_is_serving(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    built: list[str] = []
    monkeypatch.setattr(harness, "preflight", lambda: {"endpoint_state": "healthy"})
    monkeypatch.setattr(harness, "run_probe", lambda *_a: built.append("ran") or 0)
    assert harness.main(["ref.png"]) == 3
    assert built == []
    assert "never adopts or restarts" in capsys.readouterr().out


def test_dry_run_never_calls_run_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[str] = []
    monkeypatch.setattr(harness, "preflight", lambda: {"endpoint_state": "free"})
    monkeypatch.setattr(harness, "run_probe", lambda *_a: built.append("ran") or 0)
    assert harness.main(["ref.png", "--dry"]) == 0
    assert built == []


# --- exactly-one-submit / no retry --------------------------------------------------------------


def test_run_probe_calls_the_stack_exactly_once_and_never_retries_a_failure(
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

    monkeypatch.setattr(harness, "_run_probe", failing_run)
    assert harness.run_probe(argparse.Namespace(reference_image="ref.png")) == 1
    assert calls == ["attempt"]  # exactly one attempt; no loop, no automatic retry

    data = json.loads((tmp_path / "reports" / "evidence.json").read_text(encoding="utf-8"))
    assert data["status"] == "dependency_blocked"


# --- evidence persistence on abort / owned-runtime cleanup ---------------------------------------


def test_run_probe_writes_partial_evidence_and_still_tears_down_on_exception(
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

    monkeypatch.setattr(harness, "_run_probe", aborting_run)
    with pytest.raises(RuntimeError, match="GPU lost"):
        harness.run_probe(argparse.Namespace(reference_image="ref.png"))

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


def test_teardown_never_stops_an_unowned_or_external_process() -> None:
    for manager in (SimpleNamespace(owns_process=False, stop=Mock()), None):
        stack = harness._Stack(manager=manager)
        owned, errors = harness._teardown(stack)
        assert owned is False and errors == []
        if manager is not None:
            manager.stop.assert_not_called()


def test_teardown_records_a_failing_stop_without_raising() -> None:
    manager = SimpleNamespace(owns_process=True, stop=Mock(side_effect=RuntimeError("stuck")))
    stack = harness._Stack(manager=manager)
    owned, errors = harness._teardown(stack)
    assert owned is False
    assert any("stop_owned_comfy" in e and "stuck" in e for e in errors)


# --- near-maximum resource use is recorded, never a stop (owner rule 2026-11-28) ---------------


def _max_usage_sampler(monkeypatch: pytest.MonkeyPatch, samples: int = 3) -> ProbeResourceSampler:
    """A real sampler driven (no thread) through ``samples`` readings at maximum host use."""

    import sys
    import threading

    from tools.qualification.vid160b import telemetry as telemetry_mod

    sampler = ProbeResourceSampler.__new__(ProbeResourceSampler)  # bypass __init__ (no threads)
    sampler.interval = 0.5
    sampler.peaks = ProbePeaks(sample_interval_s=0.5)
    sampler._lock = threading.Lock()
    sampler._log = None
    sampler._t0 = 0.0

    fake_psutil = SimpleNamespace(
        virtual_memory=lambda: SimpleNamespace(available=0.5e9),  # 0.5 GB, below the mark
        swap_memory=lambda: SimpleNamespace(used=20e9, percent=95.0),  # swap near full
    )
    monkeypatch.setitem(sys.modules, "psutil", fake_psutil)
    monkeypatch.setattr(telemetry_mod, "_gpu_sample", lambda: (12000, 80, 280.0, 100))
    for _ in range(samples):
        sampler._sample()
    return sampler


def test_low_ram_and_high_swap_are_recorded_and_never_set_an_abort_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sampler = _max_usage_sampler(monkeypatch, samples=3)

    assert sampler.abort_reason() == ""  # well past the historical stop rule, still no abort
    peaks = sampler.peaks.as_dict()
    assert peaks["ram_near_max_samples"] == 3
    assert peaks["ram_near_max_seconds"] == pytest.approx(1.5)
    assert peaks["ram_near_max_longest_streak_samples"] == 3
    assert peaks["swap_near_max_samples"] == 3
    assert peaks["ram_available_min_gb"] == pytest.approx(0.5)
    assert peaks["vram_peak_mib"] == 12000
    assert f"< {LOW_RAM_MARK_GB} GB" in str(peaks["near_max_first_seen"])
    assert "stop_reason" not in peaks


def test_near_max_marks_keep_the_historical_values_as_observation_markers() -> None:
    assert HIGH_SWAP_MARK_PERCENT == 90.0
    assert LOW_RAM_MARK_GB == 1.0
    assert LOW_RAM_MARK_CONSECUTIVE == 2


def test_comfy_client_wait_still_honours_a_non_resource_abort_hook() -> None:
    from tools.qualification.vid110.comfy_client import ComfyClient

    client = ComfyClient.__new__(ComfyClient)
    client.base = "http://x"
    client.timeout = 5.0
    client.client_id = "test"
    client.running_prompt_ids = Mock(return_value=["p1"])  # our prompt is running
    client.interrupt_own = Mock(wraps=lambda pid: True)

    with pytest.raises(ComfyRunError, match="safety guard"):
        client.wait("p1", timeout=30, poll=0.01, abort_reason=lambda: "external failure signal")
    client.interrupt_own.assert_called_once_with("p1")


def test_comfy_client_wait_completes_at_maximum_usage_and_fails_on_oom_or_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tools.qualification.vid110.comfy_client import ComfyClient

    sampler = _max_usage_sampler(monkeypatch)
    client = ComfyClient.__new__(ComfyClient)
    client.interrupt_own = Mock(return_value=True)

    client.history = Mock(return_value={"status": {"status_str": "success", "completed": True}})
    entry = client.wait("p1", timeout=30, poll=0.01, abort_reason=sampler.abort_reason)
    assert entry["status"]["completed"] is True
    client.interrupt_own.assert_not_called()

    oom = {
        "status": {"status_str": "error", "completed": False, "messages": ["CUDA out of memory"]}
    }
    client.history = Mock(return_value=oom)
    with pytest.raises(ComfyRunError, match="out of memory"):
        client.wait("p1", timeout=30, poll=0.01, abort_reason=sampler.abort_reason)

    client.history = Mock(return_value=None)  # never finishes
    with pytest.raises(ComfyRunError, match="timed out"):
        client.wait("p1", timeout=0.05, poll=0.01, abort_reason=sampler.abort_reason)
    client.interrupt_own.assert_called_once_with("p1")


class _FakeClient:
    def __init__(self, wait_result: object) -> None:
        self._wait_result = wait_result

    def upload_image(self, path: Path) -> str:
        return path.name

    def queue(self, graph: object) -> str:
        return "p1"

    def wait(self, prompt_id: str, **kwargs: object) -> dict:
        if isinstance(self._wait_result, Exception):
            raise self._wait_result
        assert kwargs["abort_reason"]() == ""  # max usage never produces an abort
        return {"outputs": {"9": {"videos": [{"filename": "out.mp4"}]}}}

    def output_files(self, entry: dict) -> list:
        return [f for n in entry["outputs"].values() for f in n["videos"]]

    def download(self, descriptor: dict, target: Path) -> Path:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"mp4")
        return target


def _wire_probe(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wait_result: object) -> None:
    import contextlib

    from src.video import comfy_process_manager as cpm

    config = SimpleNamespace(base_url="http://x", command=["comfy"])
    manager = SimpleNamespace(ensure_running=Mock(), pid=4321, owns_process=True)
    monkeypatch.setattr(cpm, "build_default_comfy_process_config", lambda: config)
    monkeypatch.setattr(cpm, "ComfyProcessManager", lambda _cfg: manager)
    monkeypatch.setattr(harness, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(harness, "verify_dependencies", lambda _url: [])
    monkeypatch.setattr(harness, "ComfyClient", lambda _url: _FakeClient(wait_result))
    sampler = _max_usage_sampler(monkeypatch)
    monkeypatch.setattr(
        harness,
        "ProbeResourceSampler",
        lambda **_kw: contextlib.nullcontext(sampler),
    )


def test_run_at_maximum_host_usage_completes_and_records_the_near_max_observation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _wire_probe(monkeypatch, tmp_path, wait_result=None)
    evidence: dict = {}
    code = harness._run_probe(
        harness._Stack(), argparse.Namespace(reference_image="ref.png"), evidence
    )
    assert code == 0 and evidence["status"] == "completed"
    assert evidence["peaks"]["ram_near_max_samples"] == 3
    assert evidence["peaks"]["near_max_first_seen"]


def test_a_real_oom_still_fails_the_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _wire_probe(monkeypatch, tmp_path, wait_result=ComfyRunError("CUDA out of memory"))
    evidence: dict = {}
    code = harness._run_probe(
        harness._Stack(), argparse.Namespace(reference_image="ref.png"), evidence
    )
    assert code == 1 and evidence["status"] == "comfy_run_error"
    assert "out of memory" in evidence["error"]
    assert evidence["peaks"]["ram_near_max_samples"] == 3  # telemetry still recorded
