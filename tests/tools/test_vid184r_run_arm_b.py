"""PR-VID-184R Arm B monitor: commit / headroom / physical-RAM marks are recorded, never a stop
(owner rule 2026-11-28; the historical run used them as a commit-aware safety stop). A run at
maximum usage keeps going and completes; an execution error (OOM), the owned process exiting,
device loss and the wall-clock timeout still end it (no GPU, no Comfy, no Windows APIs)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tools.qualification.vid184r import run_arm_b as rab

pytestmark = pytest.mark.tool_nightly

MAX_USAGE = {
    "commit_percent": 99.5,
    "commit_total_gb": 63.7,
    "commit_limit_gb": 64.0,
    "commit_headroom_gb": 0.3,
    "physical_available_gb": 0.1,
    "physical_total_gb": 32.0,
}


def _wire(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    history: Iterator[dict[str, Any] | None],
    gpu: dict[str, Any] | None = None,
) -> None:
    graph = tmp_path / "graph.json"
    graph.write_text(json.dumps({"1": {"class_type": "X", "inputs": {}}}), encoding="utf-8")
    monkeypatch.setattr(rab, "EVID", tmp_path)
    monkeypatch.setattr(rab, "GRAPH", graph)
    monkeypatch.setattr(rab, "commit_snapshot", lambda: dict(MAX_USAGE))
    monkeypatch.setattr(rab, "read_process_memory", lambda _pid: None)
    monkeypatch.setattr(rab, "latest_step", lambda _log: None)
    monkeypatch.setattr(rab.time, "sleep", lambda _s: None)
    gpu_reading = (
        gpu if gpu is not None else {"vram_used_mib": 12200.0, "temp_c": 80.0, "power_w": 285.0}
    )
    monkeypatch.setattr(rab, "gpu_query", lambda: gpu_reading if gpu_reading else None)

    def http_json(path: str, data: bytes | None = None) -> Any:
        if path == "/prompt":
            return {"prompt_id": "p1", "node_errors": {}}
        entry = next(history)
        return {"p1": entry} if entry is not None else {}

    monkeypatch.setattr(rab, "http_json", http_json)


def _proc(exit_code: int | None = None) -> Any:
    return SimpleNamespace(pid=4321, poll=lambda: exit_code)


def test_run_at_maximum_commit_and_ram_keeps_going_and_completes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    done = {"status": {"completed": True, "status_str": "success"}}
    _wire(monkeypatch, tmp_path, history=iter([None, None, None, done]))

    result = rab.run_and_monitor(_proc(), tmp_path / "server.log")

    assert result["outcome"] == "COMPLETED"
    assert "safety_stop" not in result
    near_max = result["near_max"]
    for key in ("commit_percent_near_max", "commit_headroom_near_max", "ram_below_floor"):
        assert near_max[f"{key}_samples"] == 4
        assert near_max[f"{key}_longest_streak_samples"] == 4
        assert near_max[f"{key}_seconds"] >= 0.0
    assert "not a stop" in near_max["first_seen"]
    assert result["peaks"]["commit_peak_percent"] == 99.5
    assert result["peaks"]["physical_min_available_gb"] == 0.1
    rows = (tmp_path / "telemetry.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(rows) == 4


def test_a_real_oom_execution_error_still_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    oom = {"status": {"completed": False, "status_str": "error", "messages": ["CUDA OOM"]}}
    _wire(monkeypatch, tmp_path, history=iter([None, oom]))
    result = rab.run_and_monitor(_proc(), tmp_path / "server.log")
    assert result["outcome"] == "EXECUTION_ERROR"
    assert result["history_status"]["messages"] == ["CUDA OOM"]


def test_the_owned_process_exiting_still_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _wire(monkeypatch, tmp_path, history=iter([]))
    result = rab.run_and_monitor(_proc(exit_code=1), tmp_path / "server.log")
    assert result["outcome"] == "PROCESS_EXITED"
    assert result["near_max"]["ram_below_floor_samples"] == 1


def test_the_wall_clock_timeout_still_fails_and_device_loss_is_flagged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(rab, "RUN_TIMEOUT_SECONDS", 0.05)
    _wire(monkeypatch, tmp_path, history=iter(lambda: None, object()), gpu={})
    result = rab.run_and_monitor(_proc(), tmp_path / "server.log")
    assert result["outcome"] == "TIMEOUT"
    assert result["gpu_query_failed"] is True


def test_observe_near_max_reports_the_historical_condition_without_stopping() -> None:
    near_max = rab.new_near_max()
    healthy = {"commit_percent": 40.0, "commit_headroom_gb": 30.0, "physical_available_gb": 12.0}
    assert rab.observe_near_max(near_max, healthy, 2.0) is False
    assert rab.observe_near_max(near_max, MAX_USAGE, 2.0) is False  # one sample: no streak yet
    assert rab.observe_near_max(near_max, MAX_USAGE, 2.0) is True
    assert near_max["commit_percent_near_max"].seconds == pytest.approx(4.0)
    assert rab.observe_near_max(near_max, healthy, 2.0) is False
    assert near_max["ram_below_floor"].longest_streak == 2
