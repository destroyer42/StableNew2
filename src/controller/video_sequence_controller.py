"""Admit, resume and replay multi-segment video jobs on the Video Workflow controller (PR-VID-SEQ-330-CORE).

A mixin so ``VideoWorkflowController`` keeps one surface while its own module stays small. Every call ends in exactly one
``JobService.submit_njrs`` on the canonical path; the mechanics live in ``src/video/sequence_*``:

* ``submit_sequence_job`` freezes the job's first-segment inputs with the existing builder, freezes the typed
  ``SequencePlan`` (refusing anything illegal before an NJR exists) and builds ONE NJR that carries it.
* ``resume_sequence`` builds a NEW NJR with parent lineage from a failed, cancelled or interrupted sequence's ledger, after
  re-verifying the checkpoint; it never touches the parent job.
* ``submit_two_shot_job`` builds the two-shot driven clip of a VUX-9a plan through ``two_shot_clip`` (VUX-9f).
* ``submit_whole_driver_job`` queues "follow the whole driving video" (ANIM-LONG) through ``whole_driver_clip``.
* ``replay_sequence`` builds a NEW NJR that recomputes every segment (a full replay, nothing reused).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from functools import partial
from typing import Any

from src.controller.submission_policy_v26 import SubmissionPolicy
from src.controller.two_shot_clip import build_two_shot_njr
from src.controller.whole_driver_clip import (
    build_whole_driver_njr,
    plan_for_driver,
    prepare_driver_windows_lined_up,
)
from src.video.licence_attestation import ATTESTATION_KEY, with_attestation
from src.video.sequence_history import read_ledger_progress
from src.video.sequence_job_build import build_sequence_njr
from src.video.sequence_locator import locate_ledger
from src.video.sequence_plan import SequencePlan
from src.video.sequence_resume import (
    SequenceResumeError,
    build_replay_njr,
    build_resume_njr,
    find_ledger_path,
    sequence_stage_name,
)
from src.video.sequence_shots import build_sequence_intent
from src.video.storyboard import StoryboardDraft, StoryboardError
from src.video.storyboard_readiness import verify_images
from src.video.two_shot_plan import (
    SHOT_DRIVEN,
    OfferedPairing,
    ShotEngine,
    TwoShotPlan,
    shot_engine,
)
from src.video.video_workflow_njr_builder import (
    MOTION_SOURCE_BLOCKED_FIELD,
    PREPARED_MOTION_SOURCE_FIELD,
    FrozenVideoInputs,
    VideoWorkflowBuild,
    VideoWorkflowNjrBuilder,
)
from src.video.whole_driver_plan import WholeDriverPlan


def _verify_draft_source(draft: StoryboardDraft, frozen: FrozenVideoInputs) -> None:
    if frozen.source_sha256 != draft.source_sha256:
        raise StoryboardError("Source changed during admission; nothing queued.")


def _verify_draft_plan(draft: StoryboardDraft, plan: SequencePlan) -> None:
    verify_images(draft)
    for shot, segment in zip(draft.shots, plan.segments, strict=True):
        if shot.keyframe_path and shot.keyframe_sha256 != segment.anchor_sha256:
            raise StoryboardError("Authored anchor changed during admission; nothing queued.")


class VideoSequenceControllerMixin:
    """Requires ``_njr_builder``, ``_workflow_registry`` and ``_job_service()`` from the controller."""

    _njr_builder: VideoWorkflowNjrBuilder
    _workflow_registry: Any

    def _job_service(self) -> Any:  # provided by the controller
        raise NotImplementedError

    def build_sequence_job(
        self,
        *,
        source_image_path: str,
        form_data: Mapping[str, Any],
        sequence_intent: Mapping[str, Any],
        continuity: Mapping[str, Any] | None = None,
        plan_origin: Mapping[str, Any] | None = None,
        storyboard: StoryboardDraft | None = None,
    ) -> VideoWorkflowBuild:
        """Freeze the first segment's inputs and the typed plan, and build the one NJR; nothing is queued.

        The shared body is ``build_sequence_njr``; a displayed ``StoryboardDraft`` adds its agreement checks around
        it (before it starts, once segment 0 is frozen, and once the plan is frozen)."""

        check_frozen: Callable[[FrozenVideoInputs], None] | None = None
        check_plan: Callable[[SequencePlan], None] | None = None
        if storyboard is not None:
            if (
                storyboard.backend != "comfy"
                or source_image_path != storyboard.source_path
                or {k: v for k, v in sequence_intent.items() if k != "sequence_id"}
                != build_sequence_intent(storyboard.shots, clip_name=storyboard.clip_name)
                or (form_data.get("workflow_id"), form_data.get("workflow_version"))
                != (storyboard.workflow_id, storyboard.workflow_version)
            ):
                raise StoryboardError(
                    "Displayed Storyboard and admission inputs disagree; refresh before queueing."
                )
            verify_images(storyboard)
            check_frozen = partial(_verify_draft_source, storyboard)
            check_plan = partial(_verify_draft_plan, storyboard)
        return build_sequence_njr(
            njr_builder=self._njr_builder,
            registry=self._workflow_registry,
            source_image_path=source_image_path,
            form_data=form_data,
            sequence_intent=sequence_intent,
            continuity=continuity,
            plan_origin=plan_origin,
            check_frozen=check_frozen,
            check_plan=check_plan,
        )

    def submit_sequence_job(
        self,
        *,
        source_image_path: str,
        form_data: Mapping[str, Any],
        sequence_intent: Mapping[str, Any],
        continuity: Mapping[str, Any] | None = None,
        plan_origin: Mapping[str, Any] | None = None,
        storyboard: StoryboardDraft | None = None,
    ) -> str:
        built = self.build_sequence_job(
            source_image_path=source_image_path,
            form_data=form_data,
            sequence_intent=sequence_intent,
            continuity=continuity,
            plan_origin=plan_origin,
            storyboard=storyboard,
        )
        njr = with_attestation(built.njr, form_data.get(ATTESTATION_KEY))
        job_ids = self._job_service().submit_njrs([njr], SubmissionPolicy())
        if not job_ids:
            raise RuntimeError("Failed to enqueue the video sequence job")
        return str(job_ids[0])

    def two_shot_engines(self, pairing: OfferedPairing) -> tuple[ShotEngine, ShotEngine]:
        """The driven and prompt engines of an offered pairing, as the VUX-9a planner takes them."""

        def engine(workflow_id: str, version: str) -> ShotEngine:
            spec = self._workflow_registry.get(workflow_id, version)
            # A catalog target for the planner's same-size rule; admission freezes the size from the source picture.
            size = spec.backend_defaults["source_preparation"]["portrait_target"]
            return shot_engine(spec, (size["width"], size["height"]))

        driven = engine(pairing.driven_id, pairing.driven_version)
        cap = pairing.driven_max_frames
        if cap is not None and cap < driven.policy.maximum:
            driven = replace(driven, policy=replace(driven.policy, maximum=cap))
        return (driven, engine(pairing.prompt_engine_id, pairing.prompt_version))

    def submit_two_shot_job(
        self,
        *,
        source_image_path: str,
        form_data: Mapping[str, Any],
        plan: TwoShotPlan,
        prompt_shot_prompt: str | None = None,
    ) -> str:
        """Queue the two-shot clip ``plan`` as ONE sequence job (VUX-9f).

        ``form_data`` is the Make Video form of the driven shot: the driver and its current preparation record, which
        is that shot's clip (a plan with more than one driven shot is refused here)."""

        # The two-shot form is rebuilt per shot, which would drop a preparation's blocker: refuse it first.
        blocked = str(form_data.get(MOTION_SOURCE_BLOCKED_FIELD) or "").strip()
        if blocked:
            raise ValueError(blocked)
        driver = str(form_data.get("pose_video_path") or "").strip()
        if not driver:
            raise ValueError("Choose a driving video first.")
        driven = [shot.index for shot in plan.shots if shot.kind == SHOT_DRIVEN]
        if len(driven) != 1:
            raise ValueError("A two-shot clip from the form has exactly one driven shot.")
        built = build_two_shot_njr(
            njr_builder=self._njr_builder,
            registry=self._workflow_registry,
            plan=plan,
            source_image_path=source_image_path,
            form_data=form_data,
            driver_path=driver,
            prepared={driven[0]: form_data.get(PREPARED_MOTION_SOURCE_FIELD)},
            prompt_shot_prompt=prompt_shot_prompt,
        )
        njr = with_attestation(built.njr, form_data.get(ATTESTATION_KEY))
        job_ids = self._job_service().submit_njrs([njr], SubmissionPolicy())
        if not job_ids:
            raise RuntimeError("Failed to enqueue the two-shot clip job")
        return str(job_ids[0])

    def whole_driver_plan(
        self,
        driver_frames: int,
        *,
        join_blend_frames: int = 0,
        use_cache: bool = False,
        max_part_frames: int | None = None,
        engine: tuple[str, str] | None = None,
    ) -> WholeDriverPlan:
        """The plan of a driver that supplies ``driver_frames`` frames at the clip's rate (refusals are ``ValueError``)."""

        return plan_for_driver(
            self._workflow_registry,
            driver_frames,
            join_blend_frames=join_blend_frames,
            use_cache=use_cache,
            max_part_frames=max_part_frames,
            engine=engine,
        )

    def submit_whole_driver_job(
        self,
        *,
        source_image_path: str,
        form_data: Mapping[str, Any],
        plan: WholeDriverPlan,
        start: float = 0.0,
        convert: bool = False,
        cover: tuple[int, int] | None = None,
        cancel: Any = None,
        lineup_report: dict[str, Any] | None = None,
    ) -> str:
        """Queue the whole-driver clip ``plan`` as ONE sequence job (ANIM-LONG).

        Prepares each segment's driver window (FFmpeg; call off the UI thread), builds the one NJR with the plan frozen
        at admission and submits it once.  ``start`` is the window start (seconds when ``convert``, else the driver's
        frames).  Nothing is queued when any step refuses, except the line-up (ALIGN-DEFAULT): parts that cannot be
        lined up queue as they are, and ``lineup_report`` is filled with the form fields saying why."""

        blocked = str(form_data.get(MOTION_SOURCE_BLOCKED_FIELD) or "").strip()
        if blocked:
            raise ValueError(blocked)
        driver = str(form_data.get("pose_video_path") or "").strip()
        if not driver:
            raise ValueError("Choose a driving video first.")

        prepared, fallback = prepare_driver_windows_lined_up(
            plan,
            video=self,
            registry=self._workflow_registry,
            form_data=form_data,
            source_image_path=source_image_path,
            base_request={} if cover is None else {"cover": cover},
            output_root=str(self._njr_builder.output_dir()),
            start=start,
            convert=convert,
            cancel=cancel,
        )
        form_data = {**form_data, **fallback}
        if lineup_report is not None:
            lineup_report.update(fallback)
        built = build_whole_driver_njr(
            njr_builder=self._njr_builder,
            registry=self._workflow_registry,
            plan=plan,
            source_image_path=source_image_path,
            form_data=form_data,
            driver_path=driver,
            prepared=prepared,
        )
        njr = with_attestation(built.njr, form_data.get(ATTESTATION_KEY))
        job_ids = self._job_service().submit_njrs([njr], SubmissionPolicy())
        if not job_ids:
            raise RuntimeError("Failed to enqueue the whole-driver clip job")
        return str(job_ids[0])

    def _sequence_parent(
        self, parent_job_id: str, ledger_path: str | None
    ) -> tuple[Any, str, str | None]:
        job = self._job_service().queue.get_job(parent_job_id)
        njr = getattr(job, "_normalized_record", None)
        if job is None or njr is None:
            raise SequenceResumeError(f"job {parent_job_id} is not a known sequence job")
        found = (
            ledger_path
            or find_ledger_path(getattr(job, "result", None))
            # A cancelled job records no result; its run folder, named after the job, still holds the checkpoint.
            or locate_ledger(parent_job_id, [getattr(njr, "path_output_dir", None) or "output"])
        )
        return njr, sequence_stage_name(njr), found

    def sequence_job_progress(
        self, parent_job_id: str, *, ledger_path: str | None = None
    ) -> tuple[int, int, str] | None:
        """``(segments done, segments planned, ledger state)`` for a sequence job, or ``None`` when no checkpoint is found.

        Read-only evidence from the ledger file; the repository still owns the job's lifecycle."""

        try:
            _njr, _stage, found = self._sequence_parent(parent_job_id, ledger_path)
        except SequenceResumeError:
            return None
        return read_ledger_progress(found) if found else None

    def resume_sequence(
        self, parent_job_id: str, from_segment: int | None = None, *, ledger_path: str | None = None
    ) -> str:
        """Queue a NEW job that resumes ``parent_job_id`` from ``from_segment`` (default: its first unfinished segment).

        Returns the new job id. Refuses, before creating or queueing anything, a checkpoint that is missing, tampered
        with, made for another plan or job, outside its own run folder, or whose authored anchors changed. A job that
        recorded no result (a cancelled one) can be resumed from its ``sequence_state.json`` via ``ledger_path``."""

        njr, stage_name, found = self._sequence_parent(parent_job_id, ledger_path)
        if not found:
            raise SequenceResumeError(
                f"job {parent_job_id} recorded no sequence ledger to resume from; pass its sequence_state.json path"
            )
        child = build_resume_njr(
            njr, stage_name=stage_name, ledger_path=found, from_segment=from_segment
        )
        job_ids = self._job_service().submit_njrs([child], SubmissionPolicy())
        if not job_ids:
            raise RuntimeError("Failed to enqueue the resumed sequence job")
        return str(job_ids[0])

    def replay_sequence(self, parent_job_id: str, *, ledger_path: str | None = None) -> str:
        """Queue a NEW job that recomputes every segment of ``parent_job_id`` (a full replay, nothing reused)."""

        njr, stage_name, found = self._sequence_parent(parent_job_id, ledger_path)
        child = build_replay_njr(njr, stage_name=stage_name, ledger_path=found)
        job_ids = self._job_service().submit_njrs([child], SubmissionPolicy())
        if not job_ids:
            raise RuntimeError("Failed to enqueue the replayed sequence job")
        return str(job_ids[0])


__all__ = ["VideoSequenceControllerMixin"]
