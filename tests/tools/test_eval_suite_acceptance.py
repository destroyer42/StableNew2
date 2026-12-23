"""EVAL-HEADLESS: the headless eval-suite runner builds what the GUI's Queue... builds, and refuses what it must.

Deterministic and GPU-free: the PR-VID-190 harness's stack, dispatch and GPU probes are replaced by fakes, so only this
wrapper's own selection, refusal, stop and telemetry logic runs on top of the real controller/NJR path.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.controller.video_workflow_controller import VideoWorkflowController
from src.video.video_eval_suite import SUITE_SCHEMA
from tools.acceptance import eval_suite_acceptance as headless

pytestmark = pytest.mark.tool_nightly

TI2V_ID = "wan22_ti2v_5b_i2v_v1"
CLEAN_RESOURCE_ERROR = "Workflow 'x' is not resource-ready: only 15.5 GB of system RAM is available"
DEVICE_LOSS_ERROR = "CUDA error: device lost during sampling"


class _JobService:
    def __init__(self) -> None:
        self.calls: list[list[Any]] = []
        self.history_store = SimpleNamespace(get_job=lambda _job_id: None)
        self.runner = SimpleNamespace(stop=lambda: None)

    def submit_njrs(self, njrs, policy):
        self.calls.append(list(njrs))
        return [njr.job_id for njr in njrs]


def _suite(tmp_path: Path, *, cases: int = 2, arms: list[dict[str, Any]] | None = None) -> Path:
    images = tmp_path / "suite" / "images"
    images.mkdir(parents=True, exist_ok=True)
    rows = []
    for number in range(cases):
        Image.new("RGB", (64 + 8 * number, 96), (120, 40, 90)).save(images / f"c{number}.png")
        rows.append(
            {"case_id": f"c{number}", "image": f"images/c{number}.png", "prompt": f"move {number}"}
        )
    arms = arms or [
        {
            "arm_id": "ti2v",
            "backend": "video_workflow",
            "form": {
                "workflow_id": TI2V_ID,
                "workflow_version": "1.1.0",
                "frame_count": 33,
                "experimental_opt_in": True,
            },
        }
    ]
    path = tmp_path / "suite" / "pilot.suite.json"
    path.write_text(
        json.dumps(
            {"schema": SUITE_SCHEMA, "suite_id": "pilot", "seed": 430, "cases": rows, "arms": arms}
        ),
        encoding="utf-8",
    )
    return path


def _stable(njr: Any) -> dict[str, Any]:
    """The compiled record without its per-compile identity (the job id)."""

    text = json.dumps(njr.config, sort_keys=True, default=str)
    return {
        "config": json.loads(text),
        "seed": getattr(njr, "seed", None),
        "stage_chain": [stage.to_dict() for stage in njr.stage_chain],
    }


class _Dispatch:
    """Scripted per-label outcomes in place of the harness's real GPU dispatch."""

    def __init__(
        self, monkeypatch, tmp_path: Path, outcomes: dict[str, tuple[str, str]] | None = None
    ) -> None:
        self.outcomes = outcomes or {}
        self.service = _JobService()
        self.dispatched: list[str] = []
        monkeypatch.setattr(headless.harness, "REPORTS", tmp_path / "reports")
        monkeypatch.setattr(headless.harness, "_build_stack", self._build_stack)
        monkeypatch.setattr(headless.harness, "_run_one", self._run_one)
        monkeypatch.setattr(headless.harness, "_driver_gpu", lambda: {})
        monkeypatch.setattr(headless, "_pcie_query", lambda: (16, 4))

    def _build_stack(self, stack, workspace) -> None:
        stack.service = self.service
        stack.repository = SimpleNamespace(close=lambda: None)

    def _run_one(self, stack, job_id, label, frames, comfy_url) -> dict[str, Any]:
        self.dispatched.append(label)
        status, error = self.outcomes.get(label, ("completed", ""))
        return {
            "label": label,
            "job_id": job_id,
            "frame_count": frames,
            "status": status,
            "error": error,
            "wall_seconds": 12.5,
            "before": {"running": len(self.dispatched) > 1},
            "after": {"gpu": {"vram_used_mib": 1}},
            "peaks": {
                "vram_peak_mib": 9000,
                "vram_delta_peak_mib": 7000,
                "ram_available_min_gb": 20.5,
                "temp_peak_c": 71.0,
            },
        }


def _args(tmp_path: Path, suite: Path, **extra: Any) -> Any:
    values = {
        "suite": str(suite),
        "dry_run": False,
        "reports_dir": str(tmp_path / "reports"),
        "max_minutes": 0.0,
        "job_timeout_minutes": 0.0,
        "vram_ceiling_mib": None,
    }
    values.update(extra)
    return SimpleNamespace(**values)


STATE = {
    "comfy_base_url": "http://127.0.0.1:8188",
    "comfy_endpoint_state": "free",
    "a1111_endpoint_state": "free",
}


# ------------------------------------------------------------------ the records are the GUI's


def test_the_records_submitted_equal_what_the_queue_path_builds(tmp_path, monkeypatch) -> None:
    suite = _suite(tmp_path)
    harness = _Dispatch(monkeypatch, tmp_path)

    code = headless.run(_args(tmp_path, suite), STATE)

    assert code == headless.EXIT_OK
    assert len(harness.service.calls) == 1  # one submit for the whole run
    gui_service = _JobService()
    gui = VideoWorkflowController(
        app_controller=SimpleNamespace(
            job_service=gui_service, output_dir=str(tmp_path / "reports" / "workspace" / "output")
        )
    )
    gui.submit_eval_run(
        gui.preview_eval_run(suite)
    )  # what Queue... does after the operator confirms
    ours, theirs = harness.service.calls[0], gui_service.calls[0]
    assert len(ours) == len(theirs) == 2
    assert [_stable(njr) for njr in ours] == [_stable(njr) for njr in theirs]
    assert [item.config["video_workflow"]["seed"] for item in ours] == [430, 430]
    assert harness.dispatched == ["c0__ti2v", "c1__ti2v"]


def test_a_run_builds_the_report_and_the_telemetry_table(tmp_path, monkeypatch) -> None:
    suite = _suite(tmp_path)
    _Dispatch(monkeypatch, tmp_path)

    assert headless.run(_args(tmp_path, suite), STATE) == headless.EXIT_OK

    evidence = json.loads((tmp_path / "reports" / "acceptance.json").read_text(encoding="utf-8"))
    assert Path(evidence["report"]["path"]).is_file()  # the same build_eval_report the GUI calls
    assert Path(evidence["report"]["path"]).is_relative_to(tmp_path / "reports")
    table = (tmp_path / "reports" / "telemetry_table.csv").read_text(encoding="utf-8").splitlines()
    assert table[0].split(",")[:4] == ["label", "case_id", "arm_id", "job_id"]
    first, second = (line.split(",") for line in table[1:])
    columns = table[0].split(",")
    assert (
        first[columns.index("cold_warm")] == "cold" and second[columns.index("cold_warm")] == "warm"
    )
    assert first[columns.index("vram_peak_mib")] == "9000"
    assert (
        first[columns.index("pcie_width_min")] == "16"
        and first[columns.index("pcie_gen_max")] == "4"
    )


# ------------------------------------------------------------------ dry run


def test_dry_run_prints_the_confirmation_and_plan_without_a_stack(
    tmp_path, monkeypatch, capsys
) -> None:
    suite = _suite(tmp_path)

    def forbidden(*_a, **_k):
        raise AssertionError("a dry run must not build a stack, preflight or probe the GPU")

    monkeypatch.setattr(headless.harness, "_build_stack", forbidden)
    monkeypatch.setattr(headless.harness, "preflight", forbidden)
    monkeypatch.setattr(headless.harness, "_driver_gpu", forbidden)

    code = headless.main(
        ["--suite", str(suite), "--dry-run", "--reports-dir", str(tmp_path / "dry")]
    )

    out = capsys.readouterr().out
    assert code == headless.EXIT_OK
    assert "2 cases x 1 arms = 2 jobs, seed 430" in out
    assert "Queue all 2 jobs now?" in out
    assert "The suite opts in to experimental workflows for arms: ti2v" in out
    assert f"2 jobs | engines: {TI2V_ID} 1.1.0 | frames: 33 | seed: 430 | alignment: n/a" in out
    assert " 1. c0 x ti2v | " in out and " 2. c1 x ti2v | " in out


def test_dry_run_of_an_unqueueable_suite_exits_4(tmp_path, capsys) -> None:
    arms = [
        {
            "arm_id": "ti2v",
            "backend": "video_workflow",
            "form": {
                "workflow_id": TI2V_ID,
                "workflow_version": "1.1.0",
            },  # experimental without an opt-in
        }
    ]
    code = headless.main(
        [
            "--suite",
            str(_suite(tmp_path, arms=arms)),
            "--dry-run",
            "--reports-dir",
            str(tmp_path / "dry"),
        ]
    )

    assert code == headless.EXIT_SUITE
    assert "STOP" in capsys.readouterr().out


def test_an_unreadable_suite_exits_4(tmp_path, capsys) -> None:
    assert (
        headless.main(["--suite", str(tmp_path / "missing.json"), "--dry-run"])
        == headless.EXIT_SUITE
    )
    assert "did not validate" in capsys.readouterr().out


# ------------------------------------------------------------------ refusals


def test_refusals_name_the_running_app_and_a_live_endpoint() -> None:
    assert headless.refusals(STATE, gui_running=False) == []
    assert "StableNew app is running" in headless.refusals(STATE, gui_running=True)[0]
    assert (
        "ComfyUI"
        in headless.refusals({**STATE, "comfy_endpoint_state": "up"}, gui_running=False)[0]
    )
    assert (
        "A1111" in headless.refusals({**STATE, "a1111_endpoint_state": "up"}, gui_running=False)[0]
    )
    assert (
        headless.refusals({**STATE, "a1111_endpoint_state": "unconfigured"}, gui_running=False)
        == []
    )


@pytest.mark.parametrize(
    ("state", "gui"),
    [(STATE, True), ({**STATE, "comfy_endpoint_state": "up"}, False)],
)
def test_main_refuses_before_any_stack_is_built(tmp_path, monkeypatch, capsys, state, gui) -> None:
    suite = _suite(tmp_path)
    monkeypatch.setattr(headless.harness, "preflight", lambda: dict(state))
    monkeypatch.setattr(headless, "gui_is_running", lambda: gui)

    def forbidden(*_a, **_k):
        raise AssertionError("a refused run must not build a stack")

    monkeypatch.setattr(headless.harness, "_build_stack", forbidden)

    code = headless.main(["--suite", str(suite), "--reports-dir", str(tmp_path / "r")])

    assert code == headless.EXIT_REFUSED
    assert "STOP" in capsys.readouterr().out


def test_jobs_needing_a_licence_confirmation_are_refused_unsubmitted(tmp_path, monkeypatch) -> None:
    suite = _suite(tmp_path)
    harness = _Dispatch(monkeypatch, tmp_path)
    monkeypatch.setattr(headless, "licence_confirmations_needed", lambda plan: 2)

    assert headless.run(_args(tmp_path, suite), STATE) == headless.EXIT_SUITE
    assert harness.service.calls == [] and harness.dispatched == []


# ------------------------------------------------------------------ stop rules


def _three_case_suite(tmp_path: Path) -> Path:
    return _suite(tmp_path, cases=4)


def test_device_loss_stops_dispatch_with_exit_2(tmp_path, monkeypatch) -> None:
    harness = _Dispatch(monkeypatch, tmp_path, {"c1__ti2v": ("failed", DEVICE_LOSS_ERROR)})

    code = headless.run(_args(tmp_path, _three_case_suite(tmp_path)), STATE)

    assert code == headless.EXIT_DEVICE_LOSS
    assert harness.dispatched == ["c0__ti2v", "c1__ti2v"]
    rows = (tmp_path / "reports" / "telemetry_table.csv").read_text(encoding="utf-8")
    assert rows.count("not_dispatched") == 2


def test_a_resource_refusal_stops_dispatch(tmp_path, monkeypatch) -> None:
    harness = _Dispatch(monkeypatch, tmp_path, {"c0__ti2v": ("failed", CLEAN_RESOURCE_ERROR)})

    assert (
        headless.run(_args(tmp_path, _three_case_suite(tmp_path)), STATE) == headless.EXIT_STOPPED
    )
    assert harness.dispatched == ["c0__ti2v"]


def test_two_consecutive_failures_stop_but_one_failure_does_not(tmp_path, monkeypatch) -> None:
    harness = _Dispatch(
        monkeypatch, tmp_path, {"c0__ti2v": ("failed", "boom"), "c1__ti2v": ("failed", "boom")}
    )
    assert (
        headless.run(_args(tmp_path, _three_case_suite(tmp_path)), STATE) == headless.EXIT_STOPPED
    )
    assert harness.dispatched == ["c0__ti2v", "c1__ti2v"]

    single = _Dispatch(monkeypatch, tmp_path, {"c1__ti2v": ("failed", "boom")})
    assert (
        headless.run(_args(tmp_path, _three_case_suite(tmp_path)), STATE)
        == headless.EXIT_JOB_FAILED
    )
    assert single.dispatched == ["c0__ti2v", "c1__ti2v", "c2__ti2v", "c3__ti2v"]


def test_the_vram_ceiling_and_job_timeout_are_opt_in() -> None:
    record = {
        "label": "j",
        "status": "completed",
        "wall_seconds": 100,
        "peaks": {"vram_peak_mib": 30000},
    }
    assert headless.StopRules().check(record) is None  # recorded, never a stop by default
    assert headless.StopRules(vram_ceiling_mib=24000).check(record)[1] == headless.EXIT_STOPPED
    assert headless.StopRules(job_timeout_seconds=60).check(record)[1] == headless.EXIT_STOPPED


def test_the_run_limit_stops_dispatch(tmp_path, monkeypatch) -> None:
    harness = _Dispatch(monkeypatch, tmp_path)
    ticks = iter([0.0, 1.0, 10_000.0, 10_001.0, 10_002.0, 10_003.0])

    code = headless.run(
        _args(tmp_path, _three_case_suite(tmp_path), max_minutes=1.0),
        STATE,
        clock=lambda: next(ticks),
    )

    assert code == headless.EXIT_STOPPED
    assert harness.dispatched == ["c0__ti2v"]


# ------------------------------------------------------------------ telemetry pieces


def test_pcie_watch_records_the_narrowest_width_and_highest_generation() -> None:
    readings = iter(
        [(16, 1), (8, 4)]
    )  # the entry sample and the exit sample (the poll interval never elapses)
    with headless.PcieWatch(query=lambda: next(readings), interval=3600.0) as watch:
        pass
    assert watch.as_dict() == {
        "samples": 2,
        "errors": 0,
        "width_min": 8,
        "width_max": 16,
        "gen_max": 4,
    }


def test_pcie_watch_counts_unreadable_samples() -> None:
    def broken() -> tuple[int, int]:
        raise OSError("no nvidia-smi")

    with headless.PcieWatch(query=broken, interval=3600.0) as watch:
        pass
    assert watch.samples == 0 and watch.errors >= 1 and watch.width_min is None
