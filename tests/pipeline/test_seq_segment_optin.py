"""A sequence's later experimental segment runs under the job's recorded experimental opt-in.

Admission (``freeze_sequence_plan``) admits an experimental segment only with the job's own opt-in and records it in
the plan (``SequencePlan.experimental_opt_in``).  The job's stage config, though, is segment 0's: when segment 0 is an
approved workflow its ``video_execution.experimental_opt_in`` is ``False``, so before this fix a later experimental
segment was refused at dispatch, after segment 0 had already run on the GPU.  No GPU, runtime or network is touched.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.pipeline.video_sequence_executor import segment_overrides
from src.video import ComfyWorkflowVideoBackend
from src.video.sequence_plan import SequencePlan, SequencePlanError
from src.video.workflow_registry import build_default_workflow_registry
from tests.pipeline.test_pr_vid_seq_330_runner import FakeComfy, _built, _runner
from tests.video.test_pr_vid_seq_330_executor import _plan

WORKFLOW = "wan22_ti2v_5b_i2v_v1"
APPROVED = "1.3.0"
EXPERIMENTAL = "1.1.0"


class GovernedComfy(FakeComfy):
    """The fake backend, plus the real backend's dispatch check of the workflow and the request's opt-in."""

    def __init__(self) -> None:
        super().__init__()
        self.opt_ins: list[tuple[str, bool]] = []

    def validate_workflow(self, request: Any) -> None:
        self.opt_ins.append((str(request.workflow_version), bool(request.experimental_opt_in)))
        ComfyWorkflowVideoBackend.validate_workflow(
            SimpleNamespace(_workflow_registry=build_default_workflow_registry()), request
        )


def _mixed(tmp_path: Path, *, opt_in: bool = True) -> Any:
    registry = build_default_workflow_registry()
    assert not registry.get_offerable(WORKFLOW, APPROVED).is_experimental
    assert registry.get_offerable(WORKFLOW, EXPERIMENTAL).is_experimental
    _c, _s, built = _built(
        tmp_path,
        {
            "segments": [
                {"frame_count": 17, "seed": 11},
                {"frame_count": 17, "seed": 22, "workflow_version": EXPERIMENTAL},
            ],
            "assembly": {"enabled": False},
        },
        experimental_opt_in=opt_in,
    )
    return built


def test_an_opted_in_job_runs_its_later_experimental_segment(tmp_path: Path) -> None:
    built = _mixed(tmp_path)
    config = built.njr.workload.config["video_workflow"]
    assert config["video_execution"]["experimental_opt_in"] is False  # segment 0 is approved
    assert SequencePlan.from_dict(config["sequence_metadata"]).experimental_opt_in is True
    backend = GovernedComfy()

    result = _runner(tmp_path, backend).run_njr(built.njr, cancel_token=None)

    assert result.success is True, result.error
    assert [r["workflow_version"] for r in backend.requests] == [APPROVED, EXPERIMENTAL]
    assert backend.opt_ins == [(APPROVED, True), (EXPERIMENTAL, True)]


def test_every_segment_carries_the_plans_recorded_opt_in() -> None:
    for opt_in in (True, False):
        plan = _plan(2, experimental_opt_in=opt_in)
        for segment in plan.segments:
            assert (
                segment_overrides(plan, segment)["video_execution"]["experimental_opt_in"] is opt_in
            )


def test_admission_still_refuses_an_experimental_segment_without_the_jobs_opt_in(
    tmp_path: Path,
) -> None:
    with pytest.raises(SequencePlanError, match="experimental and this job has not opted in"):
        _mixed(tmp_path, opt_in=False)
