"""HELPER-SCREEN: an eval-suite arm carries its own helper LoRA slots through the canonical path.

The arm's ``form.helper_loras`` goes through the same ``resolve_helper_loras`` admission and freeze as a GUI job (the
Video Workflow NJR builder), so there is no second runner: the frozen record lands in the NJR, and the executor's
compiled graph carries one stock loader per used half per helper.  Hermetic: no GPU, no ComfyUI, no app.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.pipeline.njr_core_v26 import thaw_json
from src.video import VideoExecutionResult
from src.video.wan_helper_loras import HELPER_LORAS_KEY, helper_by_id
from src.video.workflow_catalog_wan_a14b import (
    WAN_A14B_FULL_PICTURE_CK_VERSION,
    WAN_A14B_FULL_PICTURE_ID,
    WAN_A14B_HIGH_LORA,
    WAN_A14B_LOW_LORA,
)
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_registry import build_default_workflow_registry
from tests.pipeline.test_pr_vid_seq_330_runner import FakeComfy, _runner
from tools.acceptance import eval_suite_acceptance as headless

GENERAL = "general-nsfw-v008a"
DR = "dr34ml4y-i2v-v2"
K3NK = "k3nk-4llinone-v1"
REGISTRY = build_default_workflow_registry()
SEED = 20261205
WORKFLOW = {
    "workflow_id": WAN_A14B_FULL_PICTURE_ID,
    "workflow_version": WAN_A14B_FULL_PICTURE_CK_VERSION,
    "frame_count": 81,
}


def _slot(helper: str, strength: float) -> dict[str, Any]:
    return {"helper": helper, "high": strength, "low": strength}


def _arm(arm_id: str, *slots: dict[str, Any]) -> dict[str, Any]:
    form: dict[str, Any] = dict(WORKFLOW)
    if slots:
        form[HELPER_LORAS_KEY] = list(slots)
    return {"arm_id": arm_id, "label": arm_id, "backend": "video_workflow", "form": form}


ARMS = [
    _arm("base"),
    _arm("gen-65", _slot(GENERAL, 0.65)),
    _arm("gen90-k3nk60", _slot(GENERAL, 0.9), _slot(K3NK, 0.6)),
    _arm("gen60-k3nk90", _slot(GENERAL, 0.6), _slot(K3NK, 0.9)),
]


class _JobService:
    def __init__(self) -> None:
        self.history_store = SimpleNamespace(get_job=lambda _job_id: None)

    def submit_njrs(self, njrs: Any, policy: Any) -> list[str]:
        return [njr.job_id for njr in njrs]


def _suite(tmp_path: Path, arms: list[dict[str, Any]]) -> Path:
    folder = tmp_path / "suite"
    folder.mkdir(parents=True, exist_ok=True)
    cases = []
    for name, size in (("tall", (480, 832)), ("wide", (832, 480))):
        Image.new("RGB", size, (90, 60, 40)).save(folder / f"{name}.png")
        cases.append({"case_id": name, "image": f"{name}.png", "prompt": f"{name} moves"})
    path = folder / "screen.suite.json"
    path.write_text(
        json.dumps(
            {
                "schema": "stablenew.video-eval-suite.v1",
                "suite_id": "screen",
                "seed": SEED,
                "baseline_arm": "base",
                "cases": cases,
                "arms": arms,
            }
        ),
        encoding="utf-8",
    )
    return path


def _plan(tmp_path: Path, arms: list[dict[str, Any]] | None = None) -> Any:
    path = _suite(tmp_path, ARMS if arms is None else arms)
    suite = headless.validate_suite(path)
    controller = headless.make_controller(_JobService(), tmp_path / "output")
    return controller.preview_eval_run(suite.path)


def _stage(njr: Any) -> dict[str, Any]:
    return thaw_json(next(s for s in njr.stage_chain if s.stage_type == "video_workflow").extra)


def _loaders(graph: dict[str, Any]) -> list[tuple[str, float]]:
    return sorted(
        (node["inputs"]["lora_name"], node["inputs"]["strength_model"])
        for node in graph.values()
        if node.get("class_type") == "LoraLoaderModelOnly"
    )


def _file(helper_id: str, half: str) -> str:
    helper = helper_by_id(helper_id)
    assert helper is not None
    return str(getattr(helper, half).name)


def test_each_arm_freezes_its_own_slots_and_every_arm_of_a_case_shares_the_seed(tmp_path) -> None:
    plan = _plan(tmp_path)

    assert plan.eligible, plan.summary()
    assert len(plan.jobs) == 8
    by_arm = {(job.case_id, job.arm_id): job for job in plan.jobs}
    for case in ("tall", "wide"):
        assert {by_arm[(case, arm["arm_id"])].seed for arm in ARMS} == {SEED}
        assert HELPER_LORAS_KEY not in _stage(by_arm[(case, "base")].njr)
        (single,) = _stage(by_arm[(case, "gen-65")].njr)[HELPER_LORAS_KEY]
        assert (single["helper"], single["high"], single["low"]) == (GENERAL, 0.65, 0.65)
        pair = _stage(by_arm[(case, "gen90-k3nk60")].njr)[HELPER_LORAS_KEY]
        assert [(s["helper"], s["high"], s["low"]) for s in pair] == [
            (GENERAL, 0.9, 0.9),
            (K3NK, 0.6, 0.6),
        ]
        swapped = _stage(by_arm[(case, "gen60-k3nk90")].njr)[HELPER_LORAS_KEY]
        assert [(s["helper"], s["high"]) for s in swapped] == [(GENERAL, 0.6), (K3NK, 0.9)]
    # Each case keeps its own picture's size (the picture decides, not the arm).
    sizes = {
        job.case_id: _stage(job.njr)["source_preparation"]["target_dimensions"] for job in plan.jobs
    }
    assert sizes["tall"]["height"] > sizes["tall"]["width"]
    assert sizes["wide"]["width"] > sizes["wide"]["height"]


def test_the_dry_run_names_each_jobs_helpers_and_size(tmp_path) -> None:
    plan = _plan(tmp_path)

    text = headless.dry_run_text(plan)
    rows = {(row["case_id"], row["arm_id"]): row for row in headless.job_rows(plan)}

    assert rows[("tall", "base")]["helpers"] == "none"
    assert rows[("tall", "gen90-k3nk60")]["helpers"] == f"{GENERAL} 0.9/0.9 + {K3NK} 0.6/0.6"
    assert rows[("wide", "gen-65")]["helpers"] == f"{GENERAL} 0.65/0.65"
    assert (
        rows[("tall", "base")]["size"]
        and rows[("tall", "base")]["size"] != rows[("wide", "base")]["size"]
    )
    base_line = next(line for line in text.splitlines() if " tall x base " in line)
    assert "helpers" not in base_line
    pair_line = next(line for line in text.splitlines() if " tall x gen60-k3nk90 " in line)
    assert f"helpers {GENERAL} 0.6/0.6 + {K3NK} 0.9/0.9" in pair_line


def test_a_pair_above_the_combined_cap_is_not_queueable_and_names_the_limit(tmp_path) -> None:
    over = _arm("gen90-k3nk65", _slot(GENERAL, 0.9), _slot(K3NK, 0.65))

    path = _suite(tmp_path, [ARMS[0], over])
    with pytest.raises(headless.SuiteRefused) as refused:
        headless.validate_suite(path)

    assert "add to 1.55" in " ".join(refused.value.problems)
    assert "limit is 1.5" in " ".join(refused.value.problems)


class _CompilingComfy(FakeComfy):
    """The fake backend, plus what the real one does before dispatch: compile the request to the payload."""

    def __init__(self) -> None:
        super().__init__()
        self.payloads: list[dict[str, Any]] = []

    def execute(self, pipeline: Any, request: Any) -> VideoExecutionResult:
        spec = REGISTRY.get(request.workflow_id, request.workflow_version, allow_experimental=True)
        self.payloads.append(WorkflowCompiler().compile(spec, request).backend_payload["prompt"])
        return super().execute(pipeline, request)


def test_the_runner_sends_both_helper_loaders_with_the_arms_strengths_per_half(tmp_path) -> None:
    plan = _plan(tmp_path)
    jobs = {(job.case_id, job.arm_id): job for job in plan.jobs}
    backend = _CompilingComfy()
    runner = _runner(tmp_path, backend)

    for arm in ("gen90-k3nk60", "gen60-k3nk90", "base"):
        result = runner.run_njr(jobs[("tall", arm)].njr, cancel_token=None)
        assert result.success is True, result.error

    paired, swapped, plain = backend.payloads
    assert _loaders(paired) == sorted(
        [
            (WAN_A14B_HIGH_LORA, 1.0),
            (WAN_A14B_LOW_LORA, 1.0),
            (_file(GENERAL, "high"), 0.9),
            (_file(GENERAL, "low"), 0.9),
            (_file(K3NK, "high"), 0.6),
            (_file(K3NK, "low"), 0.6),
        ]
    )
    swapped_loaders = _loaders(swapped)
    assert (_file(GENERAL, "high"), 0.6) in swapped_loaders
    assert (_file(K3NK, "low"), 0.9) in swapped_loaders
    assert len(swapped_loaders) == 6
    # The baseline arm is the unchanged graph: only the speed LoRA pair, no helper loader.
    assert _loaders(plain) == sorted([(WAN_A14B_HIGH_LORA, 1.0), (WAN_A14B_LOW_LORA, 1.0)])
