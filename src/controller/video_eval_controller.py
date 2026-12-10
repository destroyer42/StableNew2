"""Video eval suites on the Video Workflow controller (PR-VID-EVAL-320).

A mixin so ``VideoWorkflowController`` keeps one surface for the Video Workflow tab while its own module
stays small. It coordinates only: the NJRs come from the existing builders (``VideoWorkflowNjrBuilder`` and
``SVDController.build_admitted_njr``), admission goes through ``JobService.submit_njrs`` once
(``src/video/video_eval_run.py``), and the report is a post-execution consumer
(``src/video/video_eval_report.py``). Every public method is safe to call from a worker thread.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial
from pathlib import Path
from typing import Any

from src.video.motion_alignment_preparation import prepare_aligned_for_form
from src.video.motion_alignment_support import alignment_support
from src.video.motion_source_preparation import prepare_for_form
from src.video.svd_config import SVDConfig
from src.video.svd_preprocess import read_svd_source_size
from src.video.svd_target import select_svd_target_size
from src.video.video_eval_motion import (
    ALIGNMENT_ARM_KEY,
    ALIGNMENT_CASE,
    ALIGNMENT_NONE,
    PREP_WORKFLOW,
    MotionPreparationCache,
    driving_support_error,
    motion_form,
)
from src.video.video_eval_report import EvalReport, build_eval_report
from src.video.video_eval_run import BuiltEvalJob, EvalAdmission, EvalRunPlan, VideoEvalRunService
from src.video.video_eval_suite import (
    ARM_BACKEND_SVD,
    ARM_BACKEND_WORKFLOW,
    EvalArm,
    EvalCase,
    EvalSuite,
    load_eval_suite,
)
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from src.video.workflow_conditioning import takes_motion_prompt


class VideoEvalControllerMixin:
    """Requires ``_app_controller``, ``_njr_builder``, ``_job_service()`` and ``build_default_form_state()``."""

    _app_controller: Any
    _njr_builder: VideoWorkflowNjrBuilder

    def _job_service(self) -> Any:  # provided by the controller
        raise NotImplementedError

    def build_default_form_state(self) -> dict[str, Any]:  # provided by the controller
        raise NotImplementedError

    def list_workflow_specs(self) -> list[dict[str, Any]]:  # provided by the controller
        raise NotImplementedError

    def _eval_service(self, prepared: MotionPreparationCache | None = None) -> VideoEvalRunService:
        workflow = (
            partial(self._build_workflow_eval_job, prepared=prepared)
            if prepared is not None
            else self._build_workflow_eval_job
        )
        return VideoEvalRunService(
            builders={
                ARM_BACKEND_WORKFLOW: workflow,
                ARM_BACKEND_SVD: self._build_svd_eval_job,
            }
        )

    def preview_eval_run(self, suite_path: str | Path) -> EvalRunPlan:
        """Load a suite and build every (case, arm) NJR; queues nothing.

        Driving-motion cases share one verified prepared derivative per identical workflow/version/length contract
        within this preview (``MotionPreparationCache``)."""

        return self.plan_eval_suite(load_eval_suite(suite_path))

    def plan_eval_suite(self, suite: EvalSuite) -> EvalRunPlan:
        """Build every (case, arm) NJR of an already loaded suite; queues nothing (the idle-batch inbox, IG-3)."""

        return self._eval_service(MotionPreparationCache()).plan(suite)

    def submit_eval_run(
        self, plan: EvalRunPlan, *, attestation: Mapping[str, Any] | None = None
    ) -> EvalAdmission:
        """Admit a previewed eval run through ONE ``JobService.submit_njrs`` call."""

        output_dir = getattr(self._app_controller, "output_dir", None) or "output"
        return self._eval_service().admit(
            plan, self._job_service(), output_root=output_dir, attestation=attestation
        )

    def build_eval_report(
        self, run_dir: str | Path, *, cancel: Any = None, show_prompts: bool = True
    ) -> EvalReport:
        """Measure an admitted run's finished clips and write its contact sheet."""

        repository = getattr(self._job_service(), "history_store", None)
        if not callable(getattr(repository, "get_job", None)):
            raise RuntimeError("The job history is not available to build an eval report.")
        return build_eval_report(run_dir, repository, cancel=cancel, show_prompts=show_prompts)

    def _build_workflow_eval_job(
        self,
        case: EvalCase,
        arm: EvalArm,
        seed: int,
        prepared: MotionPreparationCache | None = None,
    ) -> BuiltEvalJob:
        form = self.build_default_form_state()
        overrides = dict(arm.overrides)
        named = str(overrides.get("workflow_id") or "")
        if named and named != form.get("workflow_id") and "workflow_version" not in overrides:
            # The default form's version belongs to the default workflow; an arm that names only another
            # workflow runs the version the picker offers for it, never a version of the wrong workflow.
            form["workflow_version"] = next(
                (
                    str(record.get("workflow_version") or "")
                    for record in self.list_workflow_specs()
                    if record.get("workflow_id") == named
                ),
                "",
            )
        form.update(overrides)
        form.update(prompt=case.prompt, negative_prompt=case.negative_prompt, seed=str(seed))
        if getattr(case, "is_sequence", False):  # a duck-typed single-clip case has no segments
            return self._build_workflow_eval_sequence(case, arm, form, seed)
        binding = getattr(
            case, "motion", None
        )  # a duck-typed ordinary case has no driving reference
        if binding is not None:
            spec = self._njr_builder.spec_for(form)
            problem = driving_support_error(spec)
            if problem:  # the driving reference is never removed to make the arm queueable
                raise ValueError(problem)
            record = None
            wants_alignment = form.pop(ALIGNMENT_ARM_KEY, ALIGNMENT_NONE) == ALIGNMENT_CASE
            if wants_alignment:
                if binding.alignment is None:
                    raise ValueError(
                        f"arm {arm.arm_id} applies the case's alignment but case {case.case_id} declares none"
                    )
                support = alignment_support(spec)
                if not support.supported:  # an alignment is never dropped to make an arm queueable
                    raise ValueError(support.reason)
                record = (prepared or MotionPreparationCache()).prepare_aligned(
                    binding,
                    spec,
                    form,
                    case.image_path,
                    self._njr_builder.output_dir(),
                    getattr(self, "_motion_aligner", prepare_aligned_for_form),
                )
            elif binding.preparation_mode == PREP_WORKFLOW:
                record = (prepared or MotionPreparationCache()).prepare(
                    binding,
                    spec,
                    form,
                    self._njr_builder.output_dir(),
                    getattr(self, "_motion_preparer", prepare_for_form),
                )
            form = motion_form(
                binding,
                form,
                prepared_record=record,
                takes_motion_prompt=takes_motion_prompt(spec.workflow_id, spec.workflow_version),
            )
        frozen = self._njr_builder.freeze_inputs(case.image_path, form)
        built = self._njr_builder.build_job(form, frozen)
        return BuiltEvalJob(njr=built.njr, seed=built.seed, frame_count=built.frame_count)

    def _build_workflow_eval_sequence(
        self, case: EvalCase, arm: EvalArm, form: dict[str, Any], seed: int
    ) -> BuiltEvalJob:
        """One multi-segment job through the sequence admission path (``build_sequence_job``); nothing is queued."""

        build_sequence_job = getattr(self, "build_sequence_job", None)
        if not callable(build_sequence_job):
            raise RuntimeError("this controller cannot build multi-segment sequence jobs")
        seeds = case.segment_seeds(seed)
        intent = {
            "segments": [
                {
                    "prompt": segment.prompt,
                    "seed": segment_seed,
                    "frame_count": segment.frame_count
                    if segment.frame_count is not None
                    else form.get("frame_count"),
                    # v3: the pinned image this segment starts from (CONT-3-HARNESS)
                    **(
                        {"anchor": {"policy": "provided", "path": str(segment.anchor_image)}}
                        if segment.anchor_image is not None
                        else {}
                    ),
                }
                for segment, segment_seed in zip(case.segments, seeds, strict=True)
            ],
            "assembly": {"clip_name": f"{case.case_id}_{arm.arm_id}"},
        }
        built = build_sequence_job(
            source_image_path=str(case.image_path), form_data=form, sequence_intent=intent
        )
        plan = dict(built.njr.config["video_workflow"]["sequence_metadata"])
        frozen_seeds = tuple(int(item["seed"]) for item in plan["segments"])
        if frozen_seeds != seeds:  # admission must freeze exactly the suite's seeds
            raise RuntimeError(f"the sequence froze seeds {frozen_seeds}, not {seeds}")
        total = sum(int(item["frame_count"]) for item in plan["segments"])
        return BuiltEvalJob(njr=built.njr, seed=seeds[0], frame_count=total, segment_seeds=seeds)

    def _build_svd_eval_job(self, case: EvalCase, arm: EvalArm, seed: int) -> BuiltEvalJob:
        from src.controller.svd_controller import SVDController

        svd = SVDController(app_controller=self._app_controller)
        merged = deep_merge(svd.build_default_config().to_dict(), arm.overrides)
        if "target_width" not in dict(arm.overrides.get("preprocess") or {}):
            width, height = select_svd_target_size(*read_svd_source_size(case.image_path))
            merged.setdefault("preprocess", {}).update(target_width=width, target_height=height)
        merged.setdefault("inference", {})["seed"] = seed
        config = SVDConfig.from_dict(merged)
        njr = svd.build_admitted_njr(source_image_path=case.image_path, config=config)
        return BuiltEvalJob(njr=njr, seed=seed, frame_count=config.inference.num_frames)


def deep_merge(base: Mapping[str, Any], overrides: Mapping[str, Any]) -> dict[str, Any]:
    """``base`` with ``overrides`` applied; nested mappings merge, everything else replaces."""

    merged = dict(base)
    for key, value in overrides.items():
        current = merged.get(key)
        if isinstance(current, Mapping) and isinstance(value, Mapping):
            merged[key] = deep_merge(current, value)
        else:
            merged[key] = value
    return merged


__all__ = ["VideoEvalControllerMixin", "deep_merge"]
