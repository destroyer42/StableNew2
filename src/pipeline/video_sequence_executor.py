"""Runs the segments of one sequence job (PR-VID-SEQ-330-CORE).

One NJR, one queue row, one ``PipelineRunner.run_njr`` call: the executor is what runs *inside* that call. For each
segment it hands a typed, allow-listed set of overrides to ``run_segment`` (the runner's ``_execute_video_stage`` seam),
establishes the segment's frames and its exact final frame, records the segment in the durable ledger, and only then
dispatches the next. It then assembles the movie from the segments' frames with the ASM-332 engine, inside this same job.

Runtime ownership. Every segment is dispatched with ``hold_runtime=True`` so a StableNew-owned ComfyUI stays warm between
segments. ``release_runtime`` is called exactly once, in ``finally``, on success, failure, cancellation and any
``BaseException``; it goes through the backend's existing ownership interface, which only stops a process StableNew
launched and still owns and never touches an external one. The release never masks the error that ended the sequence.
A segment whose launch (attention profile, required flags) the held process cannot serve is the one exception: the
backend releases that process before dispatching the segment and relaunches with the segment's own flags (VUX-9).

Storyboard takes (policy v2, PR-VID-STORY-380). A take that continues from a parent cut checks the pinned parent
manifest and the handoff PNG before anything is dispatched, at every start. After each committed segment, and before the
ledger that names it is written, it rewrites its own cut manifest, so finished takes can be viewed and continued from
even when a later segment or the assembly does not finish. The assembly puts the lead-in first, each frame re-hashed,
and segment 0's one-frame overlap drops its re-rendered handoff frame, so the handoff frame appears once.

SQLite keeps every job lifecycle fact. The ledger written here is evidence and a resume source, nothing more.
"""

from __future__ import annotations

import inspect
import logging
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final

from src.controller.runtime_state import CancellationError, CancelToken
from src.pipeline.artifact_contract import OUTPUT_ROLE_PRIMARY, OUTPUT_ROLE_RETAINED_SOURCE
from src.video.after_clip import STEP_FAILURES, STEP_WARNINGS_KEY, clip_is_usable, retry_file_in_use
from src.video.container_metadata import write_video_container_metadata
from src.video.cut_sound import SoundSpan, add_cut_sound, clip_spans, span_for
from src.video.join_camera_step import CAMERA_JOIN_FOLDER, carry_camera
from src.video.licence_attestation import ATTESTATION_KEY, recorded_attestation
from src.video.rife_runtime import default_rife_multiplier
from src.video.sequence_admission import (
    verify_plan_identity,
    verify_plan_source,
    verify_provided_anchors,
    verify_segment_drivers,
)
from src.video.sequence_assembly import (
    FrameRateJoin,
    SequenceAssemblyError,
    assemble_sequence_frames,
    blend_seam,
    convert_segment_frame_rate,
)
from src.video.sequence_frames import (
    ClipDecoder,
    SegmentArtifacts,
    SequenceFrameError,
    collect_segment_artifacts,
    decode_clip_to_frames,
    decode_leading_frames,
    match_segment_colors,
    require_png,
    require_still,
    trim_overlap,
)
from src.video.sequence_ledger import (
    ANCHOR_BASES,
    LEDGER_FILE_NAME,
    STATE_CANCELLED,
    STATE_COMPLETED,
    STATE_FAILED,
    STATE_INTERRUPTED,
    FileHasher,
    FileRecord,
    InputAnchor,
    LedgerSegment,
    SequenceLedger,
    SequenceLedgerError,
    read_ledger,
    sha256_of,
    write_ledger,
)
from src.video.sequence_plan import (
    ANCHOR_CARRY,
    ANCHOR_PROVIDED,
    ANCHOR_SOURCE,
    SEQUENCE_POLICY_VERSION_V2,
    STAGE_SVD_NATIVE,
    STAGE_VIDEO_WORKFLOW,
    SegmentSpec,
    SequencePlan,
    SequencePlanError,
    StoryboardLeadIn,
    StoryboardPlanLink,
)
from src.video.sequence_resume import (
    REPLAY_BLOCK_KEYS,
    REPLAY_KEY,
    SequenceResumeError,
    copy_prefix,
    load_pinned_ledger,
    parse_resume_block,
    resume_problems,
)
from src.video.storyboard_cut import (
    CutManifest,
    CutManifestError,
    lead_in_frames,
    read_cut_manifest,
    take_manifest,
    write_cut_manifest,
)
from src.video.video_interpolation import (
    SMOOTH_SCOPE_NEW_SEGMENTS,
    VideoInterpolationRequest,
    interpolate_cut_frames,
)

logger = logging.getLogger(__name__)

#: The only stage-config paths a segment may override, per stage. Anything else is a planning error, never applied.
ALLOWED_OVERRIDES: dict[str, frozenset[str]] = {
    STAGE_VIDEO_WORKFLOW: frozenset(
        {
            "seed",
            "frame_count",
            "prompt",
            "negative_prompt",
            "workflow_id",
            "workflow_version",
            "video_execution.workflow_id",
            "video_execution.workflow_version",
            "video_execution.experimental_opt_in",
            # VUX-9b: only a plan with a driven segment sets these, for every one of its segments.
            "video_execution.controls",
            "pose_video_path",
            "pose_video_sha256",
            "motion_source_preparation",
            "operator_controls",
            # LIM-SEQ: the pinned helper LoRA block a segment of a plan that froze one chains into its graph.
            "helper_loras",
            # Likewise the LTX-2 LoRA.
            "ltx_loras",
            # STORY-MIX: only a driven shot of a storyboard take sets these: it re-reads the storyboard's original picture.
            "source_preparation.prepared_image_path",
            "source_preparation.original_source_path",
        }
    ),
    STAGE_SVD_NATIVE: frozenset({"inference.seed", "inference.num_frames", "output.save_frames"}),
}
#: Overrides replaced whole, never merged key by key: a segment's controls and preparation record are its own.
WHOLE_VALUE_OVERRIDES: Final = frozenset({"motion_source_preparation", "operator_controls"})
#: The control a driven segment requests and a prompt-only one does not (``video_backend_types.CONTROL_POSE_VIDEO``).
_POSE_VIDEO_CONTROL: Final = "pose_video"

#: A storyboard take's cut manifest, beside the ledger in the run directory (policy v2 only).
CUT_MANIFEST_FILE_NAME: Final = "storyboard_cut.json"

REPLAY_NOTE = (
    "a full replay recomputes every segment; GPU generation is not guaranteed to be byte-identical, so a "
    "different final frame is recorded as divergence, not as a failure"
)


@dataclass(frozen=True, slots=True)
class SegmentRun:
    """What the runner's segment seam returns: the backend's variant payload and its output paths."""

    raw_result: Mapping[str, Any]
    output_paths: tuple[str, ...] = ()


#: ``(segment, input_image_path, hold_runtime) -> SegmentRun``
SegmentCallback = Callable[[SegmentSpec, str, bool], SegmentRun]


@dataclass(slots=True)
class SequenceOutcome:
    ledger: SequenceLedger
    ledger_path: Path
    ledger_sha256: str
    assembled_path: str | None = None
    assembly_manifest_path: str | None = None
    segment_outputs: list[str] = field(default_factory=list)

    @property
    def output_paths(self) -> list[str]:
        head = [self.assembled_path] if self.assembled_path else []
        return [*head, *self.segment_outputs]


def segment_overrides(
    plan: SequencePlan, segment: SegmentSpec, *, base_controls: Sequence[str] | None = None
) -> dict[str, Any]:
    """The nested stage-config overrides for ``segment`` (every path is in ``ALLOWED_OVERRIDES``).

    VUX-9b: in a plan with a driven segment every segment states its driver, or ``None`` for a prompt-only one, so a
    segment never inherits the job's (segment 0's) driver.  ``base_controls`` are the job's requested controls; each
    segment then requests the driving video only when it follows one, under the plan's recorded experimental opt-in.
    A plan without drivers is unchanged."""

    if plan.stage == STAGE_SVD_NATIVE:
        return {
            "inference": {"seed": segment.seed, "num_frames": segment.frame_count},
            # The sequence assembles from frames, so a segment must save them.
            "output": {"save_frames": True},
        }
    overrides: dict[str, Any] = {
        "seed": segment.seed,
        "frame_count": segment.frame_count,
        "prompt": segment.prompt,
        "negative_prompt": segment.negative_prompt,
        "workflow_id": segment.workflow_id,
        "workflow_version": segment.workflow_version,
        "video_execution": {
            "workflow_id": segment.workflow_id,
            "workflow_version": segment.workflow_version,
            # The job's one recorded opt-in, which admission checked for every segment.  The stage config is segment
            # 0's, so an approved segment 0 would otherwise hand a later experimental segment its ``False``.
            "experimental_opt_in": plan.experimental_opt_in,
        },
    }
    if segment.helper_loras is not None:
        # LIM-SEQ: the segment's own frozen record (the same block on every segment of the plan).  A plan stored
        # before this field has none, and its segments keep inheriting the job's record unchanged.
        overrides["helper_loras"] = _deep_copy(segment.helper_loras)
    elif any(item.helper_loras is not None for item in plan.segments):
        # STORY-MIX: a driven shot among helper shots states none, so it never inherits the job's record.
        overrides["helper_loras"] = None
    if segment.ltx_loras is not None:
        overrides["ltx_loras"] = _deep_copy(segment.ltx_loras)
    elif any(item.ltx_loras is not None for item in plan.segments):
        overrides["ltx_loras"] = None
    if plan.identity is not None and segment.driver is not None:
        overrides["source_preparation"] = {
            "prepared_image_path": str(plan.identity["path"]),
            "original_source_path": str(plan.identity["original_path"]),
        }
    if not plan.has_drivers:
        return overrides
    driver = segment.driver
    overrides.update(
        pose_video_path=None if driver is None else driver.pose_path,
        pose_video_sha256=None if driver is None else driver.pose_sha256,
        motion_source_preparation=None
        if driver is None or driver.prepared_motion_source is None
        else _deep_copy(driver.prepared_motion_source),
        operator_controls=None
        if driver is None or driver.controls is None
        else _deep_copy(driver.controls),
    )
    if base_controls is not None:
        controls = {str(item) for item in base_controls} - {_POSE_VIDEO_CONTROL}
        if driver is not None:
            controls.add(_POSE_VIDEO_CONTROL)
        overrides["video_execution"]["controls"] = sorted(controls)
    return overrides


def _flatten(value: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, item in value.items():
        path = f"{prefix}{key}"
        if isinstance(item, Mapping) and path not in WHOLE_VALUE_OVERRIDES:
            flat.update(_flatten(item, f"{path}."))
        else:
            flat[path] = item
    return flat


def apply_stage_overrides(
    config: Mapping[str, Any], overrides: Mapping[str, Any], *, stage: str
) -> dict[str, Any]:
    """A copy of ``config`` with ``overrides`` merged in; an override outside the allow-list is refused.

    The frozen NJR is never touched: the runner passes a copy of its stage config through here once per segment."""

    allowed = ALLOWED_OVERRIDES.get(stage)
    if allowed is None:
        raise SequencePlanError(f"stage {stage!r} cannot run as a sequence")
    flat = _flatten(overrides)
    refused = sorted(set(flat) - allowed)
    if refused:
        raise SequencePlanError(
            f"segment override(s) {', '.join(refused)} are not allowed for a {stage} sequence"
        )
    merged: dict[str, Any] = _deep_copy(config)
    for path, value in flat.items():
        cursor = merged
        *parents, leaf = path.split(".")
        for part in parents:
            nxt = cursor.get(part)
            if not isinstance(nxt, dict):
                nxt = {}
                cursor[part] = nxt
            cursor = nxt
        cursor[leaf] = _deep_copy(value)
    return merged


def _deep_copy(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _deep_copy(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_deep_copy(item) for item in value]
    return value


class VideoSequenceExecutor:
    def __init__(
        self,
        *,
        plan: SequencePlan,
        job_id: str,
        run_dir: Path,
        run_segment: SegmentCallback,
        release_runtime: Callable[[], Mapping[str, Any] | None] | None = None,
        cancel_token: CancelToken | None = None,
        hash_file: FileHasher = sha256_of,
        decode_clip: ClipDecoder | None = None,
        assemble: Callable[..., Any] | None = None,
        on_persist: Callable[[Path, str, SequenceLedger], None] | None = None,
        replay_reference: Mapping[str, Any] | None = None,
        smoothing: Mapping[str, Any] | None = None,
        interpolate: Callable[..., Any] | None = None,
        assembly_stem: str = "",
        licence_attestation: Mapping[str, Any] | None = None,
        convert_rate: Callable[..., Any] | None = None,
        decode_smoothed: Callable[..., list[Path]] | None = None,
    ) -> None:
        self._plan = plan
        #: CONT-SMOOTH: decodes the first N frames of the parent take's smoothed movie (``decode_leading_frames``).
        self._decode_smoothed = decode_smoothed or decode_leading_frames
        #: NAME-INFO: the assembled movie's file stem when the plan keeps the default name.
        self._assembly_stem = assembly_stem
        #: VID-FRAME: the job's frozen ``cut_interpolation`` block; only the assembled cut is smoothed.
        self._smoothing = smoothing
        self._interpolate = interpolate or interpolate_cut_frames
        #: VUX-9c: raises a segment made at a lower rate to the plan's (``convert_segment_frame_rate``).
        self._convert_rate = convert_rate or convert_segment_frame_rate
        self._job_id = job_id
        self._run_dir = Path(
            run_dir
        ).resolve()  # absolute: every path handed to a backend or recorded derives from it
        self._run_segment = run_segment
        self._release_runtime = release_runtime
        self._cancel_token = cancel_token
        self._hash_file = hash_file
        self._decode_clip = decode_clip or decode_clip_to_frames
        self._assemble = assemble or assemble_sequence_frames
        self._on_persist = on_persist
        self._ledger_path = self._run_dir / LEDGER_FILE_NAME
        self._ledger = SequenceLedger(
            sequence_id=plan.sequence_id,
            job_id=job_id,
            plan_sha256=plan.plan_sha256(),
            total_segments=len(plan.segments),
            policy_version=plan.policy_version,
            # The job's licence confirmation, the record each segment's clip manifest copies (None when it has none).
            licence_attestation=recorded_attestation({ATTESTATION_KEY: licence_attestation}),
        )
        self._ledger_sha = ""
        self._outputs: dict[int, list[str]] = {}
        self._replay_reference = replay_reference
        self._reference_ledger: SequenceLedger | None = None
        #: A take's lead-in: the pinned parent manifest cut to its first K frames (set by ``_begin``).
        self._lead_in_cut: CutManifest | None = None
        self._first_frame_size: tuple[int, int] | None = None
        #: The segments already brought to the plan's rate, so a take's cut manifest and its movie share one conversion.
        self._joins: dict[int, FrameRateJoin] = {}

    # ------------------------------------------------------------------ public

    def execute(
        self, *, source_image_path: str, resume: Mapping[str, Any] | None = None
    ) -> SequenceOutcome:
        outcome: SequenceOutcome | None = None
        try:
            start = self._begin(source_image_path, resume)
            self._write_cut_manifest()  # a resumed take's verified prefix; nothing is committed yet on a fresh start
            self._persist()
            outcome = self._run_all(source_image_path, start)
        except BaseException as exc:
            self._ledger.state = _terminal_state(exc)
            self._ledger.error = f"{type(exc).__name__}: {exc}"[:1000]
            self._persist_quietly()
            raise
        finally:
            self._release_once()
        assert outcome is not None
        outcome.ledger_sha256 = (
            self._ledger_sha
        )  # the release record was written after the segments
        return outcome

    # ------------------------------------------------------------------ steps

    def _begin(self, source_image_path: str, resume: Mapping[str, Any] | None) -> int:
        block = parse_resume_block(resume) if resume is not None else None
        start = 0 if block is None else int(block["from_segment"])
        # What was queued must still be what is on disk, before anything is dispatched: the frozen source image
        # (when segment 0 has to run) and the authored anchors of the segments that still have to run.
        if start == 0:
            verify_plan_source(self._plan, source_image_path, hash_file=self._hash_file)
        verify_provided_anchors(self._plan, hash_file=self._hash_file, from_segment=start)
        verify_segment_drivers(self._plan, hash_file=self._hash_file, from_segment=start)
        verify_plan_identity(self._plan, hash_file=self._hash_file)
        # A take's lead-in is referenced, never copied, so it is checked at every start: fresh, resume or replay.
        self._verify_lead_in()
        self._load_replay_reference()
        if block is None:
            return 0
        if block["plan_sha256"] != self._plan.plan_sha256():
            raise SequenceResumeError("the resume was made for a different sequence plan")
        parent_path = Path(block["parent_ledger_path"])
        parent = load_pinned_ledger(parent_path, block["parent_ledger_sha256"])
        problems = resume_problems(
            self._plan,
            parent,
            start,
            parent_job_id=str(block["parent_job_id"]),
            ledger_root=parent_path.parent,
            hash_file=self._hash_file,
        )
        if problems:
            raise SequenceResumeError("; ".join(problems))
        self._ledger.segments = copy_prefix(parent, start, self._run_dir, hash_file=self._hash_file)
        if self._ledger.licence_attestation is None and parent.licence_attestation is not None:
            # The reused segments ran under the parent job's confirmation.
            self._ledger.licence_attestation = dict(parent.licence_attestation)
        self._ledger.parent = {
            "job_id": block["parent_job_id"],
            "ledger_sha256": block["parent_ledger_sha256"],
            "resumed_from_segment": start,
            "reused_segments": list(range(start)),
        }
        return start

    def _storyboard(self) -> StoryboardPlanLink | None:
        """The storyboard link of a v2 take (``None`` for every v1 plan)."""

        if self._plan.policy_version != SEQUENCE_POLICY_VERSION_V2:
            return None
        return self._plan.storyboard

    def _lead_in(self) -> StoryboardLeadIn | None:
        link = self._storyboard()
        return None if link is None else link.lead_in

    def _verify_lead_in(self) -> None:
        """The parent cut is still the one the take was queued with: the pinned manifest and the handoff PNG.

        Two hashes, on purpose: every lead-in frame is re-hashed right before assembly (``lead_in_frames``)."""

        lead_in = self._lead_in()
        if lead_in is None:
            return
        parent = read_cut_manifest(lead_in.manifest_path, expected_sha256=lead_in.manifest_sha256)
        prefix = parent.prefix(lead_in.frame_count)
        handoff = Path(lead_in.handoff_path)
        if not prefix.frames or prefix.frames[-1].sha256 != lead_in.handoff_sha256:
            raise CutManifestError(
                f"the handoff frame is not frame K ({lead_in.frame_count}) of the parent cut: {handoff}"
            )
        if not handoff.is_file():
            raise CutManifestError(f"the handoff frame is missing: {handoff}")
        try:
            actual = self._hash_file(handoff)
        except OSError as exc:
            raise CutManifestError(f"the handoff frame cannot be read: {handoff}: {exc}") from exc
        if actual != lead_in.handoff_sha256:
            raise CutManifestError(f"the handoff frame changed since it was recorded: {handoff}")
        self._lead_in_cut = prefix

    def _load_replay_reference(self) -> None:
        """Open the original run's ledger for comparison; an unavailable reference is recorded, never fatal."""

        reference = self._replay_reference
        if reference is None:
            return
        base: dict[str, Any] = {
            "note": REPLAY_NOTE,
            "reference_job_id": reference.get("parent_job_id"),
            "reference_ledger_sha256": reference.get("parent_ledger_sha256"),
            "compared_segments": [],
            "diverged_segments": [],
        }
        try:
            ledger = read_ledger(
                Path(str(reference.get("parent_ledger_path"))),
                expected_sha256=str(reference.get("parent_ledger_sha256")),
            )
        except SequenceLedgerError as exc:
            self._ledger.replay = {**base, "status": "reference_unavailable", "reason": str(exc)}
            return
        if ledger.plan_sha256 != self._ledger.plan_sha256:
            self._ledger.replay = {
                **base,
                "status": "not_comparable",
                "reason": "the original run was made for a different sequence plan",
            }
            return
        self._reference_ledger = ledger
        self._ledger.replay = {**base, "status": "comparing"}

    def _run_all(self, source_image_path: str, start: int) -> SequenceOutcome:
        for segment in self._plan.segments[start:]:
            self._check_cancel()
            input_path, anchor = self._input_for(segment, source_image_path)
            try:
                # hold_runtime keeps a StableNew-owned Comfy warm; the one release is in ``execute``'s finally.
                run = self._run_segment(segment, input_path, True)
                # A segment that finished is committed whatever happens next (a cancel arriving now must not
                # lose it): the cancel check is the next iteration's, after the ledger holds this segment.
                artifacts = collect_segment_artifacts(
                    run.raw_result,
                    segment_index=segment.index,
                    expected_frame_count=segment.frame_count,
                    run_dir=self._run_dir,
                    decode_clip=self._decode_clip,
                    cancel_token=self._cancel_token,
                )
                if segment.camera_join:
                    artifacts = self._carry_camera(segment, artifacts)
                self._outputs[segment.index] = [str(item) for item in run.output_paths]
                self._ledger.segments.append(self._record(segment, artifacts, anchor))
                self._compare_with_reference(self._ledger.segments[-1])
                self._write_cut_manifest()  # before the ledger that names it, so that file always exists
                self._persist()  # the segment is durable before the next one dispatches
            except BaseException:
                self._discard_uncommitted(segment)
                raise
        assembled_path = manifest_path = None
        if self._plan.assembly.enabled:
            self._check_cancel()
            assembled_path, manifest_path = self._assemble_movie()
        self._ledger.state = STATE_COMPLETED
        self._persist()
        return SequenceOutcome(
            ledger=self._ledger,
            ledger_path=self._ledger_path,
            ledger_sha256=self._ledger_sha,
            assembled_path=assembled_path,
            assembly_manifest_path=manifest_path,
            segment_outputs=self._segment_outputs(),
        )

    def _carry_camera(self, segment: SegmentSpec, artifacts: SegmentArtifacts) -> SegmentArtifacts:
        """JOIN-CAM-2: the segment with the camera of the cut before it carried on, at the segment's own rate.

        The cut before it is the segment before it at that one's own rate, else the lead-in."""

        if segment.index:
            previous = self._ledger.segments[segment.index - 1]
            kept = trim_overlap(previous.frames, previous.overlap_frames)
            before = [Path(record.path) for record in kept]
            rate = self._plan.segment_fps(self._plan.segments[previous.index])
        else:
            assert self._lead_in_cut is not None  # the plan admits no other first segment
            before = [Path(frame.path) for frame in self._lead_in_cut.frames]
            rate = self._lead_in_cut.fps
        return carry_camera(
            artifacts,
            cut_frames=before,
            cut_fps=rate,
            fps=self._plan.segment_fps(segment),
            overlap_frames=segment.overlap_frames,
            segment_index=segment.index,
            run_dir=self._run_dir,
        )

    def _input_for(self, segment: SegmentSpec, source_image_path: str) -> tuple[str, InputAnchor]:
        """The image this segment is conditioned on (verified again here) and how it is recorded."""

        if segment.index == 0:
            source = Path(source_image_path).resolve()
            return str(source), InputAnchor(
                policy=ANCHOR_SOURCE,
                basis="source",
                file=FileRecord.of(source, hash_file=self._hash_file),
            )
        if segment.anchor_policy == ANCHOR_PROVIDED:
            assert segment.anchor_path is not None
            anchor = Path(segment.anchor_path)
            if not anchor.is_file() or self._hash_file(anchor) != segment.anchor_sha256:
                raise SequencePlanError(
                    f"segment {segment.index} anchor changed since it was queued: {segment.anchor_path}"
                )
            try:
                require_still(anchor, label=f"segment {segment.index} anchor")
            except SequenceFrameError as exc:
                raise SequencePlanError(str(exc)) from exc
            return str(anchor), InputAnchor(
                policy=ANCHOR_PROVIDED,
                basis="provided",
                file=FileRecord.of(anchor, hash_file=self._hash_file),
            )
        if segment.anchor_policy != ANCHOR_CARRY:
            raise SequencePlanError(f"segment {segment.index} has an unusable anchor policy")
        previous = self._ledger.segments[segment.index - 1]
        record = previous.final_frame.file
        carried = Path(record.path)
        if not carried.is_file() or self._hash_file(carried) != record.sha256:
            raise SequencePlanError(
                f"the carried frame of segment {previous.index} is missing or changed; "
                "the next segment is not dispatched"
            )
        try:
            require_png(carried, label=f"the carried frame of segment {previous.index}")
        except SequenceFrameError as exc:
            raise SequencePlanError(f"{exc}; the next segment is not dispatched") from exc
        basis = previous.final_frame.basis
        assert basis in ANCHOR_BASES
        return str(carried), InputAnchor(
            policy=ANCHOR_CARRY, basis=basis, file=record, from_segment=previous.index
        )

    def _write_cut_manifest(self) -> None:
        """Rewrite a take's cut manifest from its committed segments and record it in the ledger (v2 only).

        The lead-in comes first, then each segment's frames after its overlap, labelled with that segment's take id.
        STORY-MIX: a segment made at another rate is listed at the cut's rate, so the next take can start from any frame.
        It is converted here, right after its commit, and a cancel waits for it: the segment is finished work."""

        link = self._storyboard()
        committed = self._ledger.segments
        if link is None or not committed:
            return
        width, height = self._take_size()
        manifest = take_manifest(
            clips=[segment.clip for segment in committed],
            lead_in=self._lead_in_cut,
            segments=[
                (
                    link.take_ids[segment.index],
                    self._cut_frames(segment),
                    self._plan.segments[segment.index].overlap_frames,
                    segment.final_frame.basis,
                )
                for segment in committed
            ],
            fps=self._plan.fps,
            width=width,
            height=height,
            job_id=self._job_id,
        )
        written = write_cut_manifest(self._run_dir / CUT_MANIFEST_FILE_NAME, manifest)
        self._ledger.cut_manifest = {"path": written.path, "sha256": written.sha256}

    def _cut_frames(self, segment: LedgerSegment) -> tuple[FileRecord, ...]:
        """``segment``'s frames at the plan's rate: its own records, or those of its frame-rate join."""

        join = self._join_frame_rate(
            self._plan.segments[segment.index],
            [Path(record.path) for record in segment.frames],
            cancel_token=None,
        )
        if join is None:
            return tuple(segment.frames)
        return tuple(FileRecord.of(frame, hash_file=self._hash_file) for frame in join.frames)

    def _take_size(self) -> tuple[int, int]:
        """The cut's pixel size: the lead-in's, else the plan's frozen target size, else the first committed frame's."""

        if self._lead_in_cut is not None:
            return self._lead_in_cut.width, self._lead_in_cut.height
        width, height = self._plan.target_width, self._plan.target_height
        if width and height:
            return width, height
        if self._first_frame_size is None:
            first = Path(self._ledger.segments[0].frames[0].path)
            self._first_frame_size = require_still(first, label="the take's first frame")
        return self._first_frame_size

    def _record(
        self, segment: SegmentSpec, artifacts: SegmentArtifacts, anchor: InputAnchor
    ) -> LedgerSegment:
        frames = tuple(
            FileRecord.of(frame, hash_file=self._hash_file) for frame in artifacts.frames
        )
        return LedgerSegment(
            index=segment.index,
            seed=segment.seed,
            expected_frame_count=segment.frame_count,
            frame_count=len(frames),
            workflow_id=segment.workflow_id,
            workflow_version=segment.workflow_version,
            input_anchor=anchor,
            overlap_frames=segment.overlap_frames,
            clip=None
            if artifacts.clip is None
            else FileRecord.of(artifacts.clip, hash_file=self._hash_file),
            manifest=None
            if artifacts.manifest is None
            else FileRecord.of(artifacts.manifest, hash_file=self._hash_file),
            final_frame=artifacts.final_frame,
            frames=frames,
            processing={
                **dict(artifacts.processing),
                # The rate this segment's frames were made at (VUX-9c: its own, when it is not the plan's).
                "fps": self._plan.segment_fps(segment),
                # Native SVD may export more frames than it generated (RIFE), so compare with what was expected.
                "frame_count_matches_plan": len(frames)
                == int(artifacts.processing.get("expected_exported_frames", segment.frame_count)),
            },
        )

    def _compare_with_reference(self, committed: LedgerSegment) -> None:
        """A full replay's recomputed final frame against the original run's (recorded, never a failure)."""

        reference = self._reference_ledger
        replay = self._ledger.replay
        if reference is None or replay is None or committed.index >= len(reference.segments):
            return
        original = reference.segments[committed.index].final_frame.file.sha256
        recomputed = committed.final_frame.file.sha256
        compared = [*replay["compared_segments"], committed.index]
        diverged = list(replay["diverged_segments"])
        if original != recomputed:
            diverged.append(committed.index)
        self._ledger.replay = {
            **replay,
            "compared_segments": compared,
            "diverged_segments": diverged,
            "segment_final_frames": {
                **dict(replay.get("segment_final_frames") or {}),
                str(committed.index): {
                    "original_sha256": original,
                    "replayed_sha256": recomputed,
                    "identical": original == recomputed,
                },
            },
        }

    def _discard_uncommitted(self, segment: SegmentSpec) -> None:
        """Remove the staging files of a segment that did not commit (nothing a ledger entry refers to)."""

        if any(item.index == segment.index for item in self._ledger.segments):
            return
        name = f"seg_{segment.index:02d}"
        base = self._run_dir / "sequence"
        for folder in (
            base / "decoded" / name,
            base / CAMERA_JOIN_FOLDER / name,
            base / "color_matched" / name,
            base / "converted" / name,
            base / "blended" / name,
        ):
            shutil.rmtree(folder, ignore_errors=True)
        for leftover in (base / "anchors" / f"{name}_last.png",):
            leftover.unlink(missing_ok=True)
        for leftover in (base / "native").glob(f"{name}_*") if (base / "native").is_dir() else ():
            leftover.unlink(missing_ok=True)

    def _assemble_movie(self) -> tuple[str, str]:
        """Encode the assembly frames (overlap dropped, optionally colour-matched) with the ASM-332 engine.

        A take's lead-in goes first, each frame re-hashed against the pinned parent manifest; segment 0's overlap then
        drops its re-rendered handoff frame."""

        frames: list[Path] = []
        used: list[dict[str, Any]] = []
        sound: list[SoundSpan] = []
        lead_in = self._lead_in()
        if lead_in is not None:
            frames.extend(lead_in_frames(lead_in, hash_file=self._hash_file))
            if self._lead_in_cut is not None:
                sound.extend(clip_spans(self._lead_in_cut.sound, len(frames)))
            used.append({"segment": "lead_in", "frames_used": lead_in.frame_count})
        reference = Path(self._ledger.segments[0].frames[0].path)
        reference_sha = self._hash_file(reference)
        matching = self._plan.color_match.enabled
        for position, ledger_segment in enumerate(self._ledger.segments):
            spec = self._plan.segments[ledger_segment.index]
            originals = [Path(record.path) for record in ledger_segment.frames]
            join = self._join_frame_rate(spec, originals, cancel_token=self._cancel_token)
            if join is not None:
                originals = list(join.frames)
            kept = trim_overlap(originals, spec.overlap_frames)
            transformed = matching and ledger_segment.index > 0
            if transformed:
                records = match_segment_colors(
                    kept,
                    reference,
                    self._run_dir
                    / "sequence"
                    / "color_matched"
                    / f"seg_{ledger_segment.index:02d}",
                    hash_file=self._hash_file,
                    cancel_token=self._cancel_token,
                )
                kept = [Path(record.path) for record in records]
            else:
                records = []
            self._ledger.segments[position] = replace(
                ledger_segment,
                color_matched=tuple(records),
                color_match=None
                if not matching
                else {
                    "algorithm": self._plan.color_match.algorithm,
                    "reference": self._plan.color_match.reference,
                    "reference_sha256": reference_sha,
                    "transformed": transformed,
                },
            )
            if spec.seam_blend_frames and frames:
                kept = blend_seam(
                    frames[-1],
                    kept,
                    spec.seam_blend_frames,
                    out_dir=self._run_dir
                    / "sequence"
                    / "blended"
                    / f"seg_{ledger_segment.index:02d}",
                )
            if ledger_segment.clip is not None:
                span = span_for(
                    ledger_segment.clip.path,
                    ledger_segment.clip.sha256,
                    start=len(frames),
                    count=len(kept),
                    offset=spec.overlap_frames,
                )
                sound.extend([] if span is None else [span])
            frames.extend(kept)
            entry: dict[str, Any] = {
                "segment": ledger_segment.index,
                "origin": ledger_segment.origin,
                "frames_used": len(kept),
                "frames_dropped": len(originals) - len(kept),
                "color_matched": transformed,
            }
            # VUX-9c: only a joined or blended segment has these records, so older ledgers read as before.
            if join is not None:
                entry["fps_conversion"] = join.to_record()
            if spec.seam_blend_frames:
                entry["seam_blend_frames"] = spec.seam_blend_frames
            used.append(entry)
        if self._plan.has_frame_rate_join or self._plan.has_seam_blend:
            expected = self._plan.assembled_frames + (0 if lead_in is None else lead_in.frame_count)
            if len(frames) != expected:
                raise SequenceAssemblyError(
                    f"the joined segments hold {len(frames)} frames, but the plan assembles {expected}"
                )
        named: dict[str, Any] = {"file_stem": self._assembly_stem} if self._assembly_stem else {}
        if self._ledger.licence_attestation is not None:
            named["manifest_extra"] = {ATTESTATION_KEY: dict(self._ledger.licence_attestation)}
        if sound:
            named["sound"] = tuple(sound)
        outcome = self._assemble(
            frames,
            self._plan,
            run_dir=self._run_dir,
            job_id=self._job_id,
            cancel_token=self._cancel_token,
            **named,
        )
        self._ledger.assembly = {
            "output_path": str(outcome.output_path),
            "output_sha256": outcome.output_sha256,
            "manifest_path": str(outcome.manifest_path),
            "total_frames": outcome.timeline.total_frames,
            "fps": outcome.timeline.fps,
            "segments": used,
            "color_match_reference": str(reference) if matching else None,
        }
        if sound:
            self._ledger.assembly["sound"] = [span.to_dict() for span in sound]
        if self._smoothing and self._smoothing.get("enabled"):
            # CONT-SMOOTH: a take smooths only what it made when the job froze ``scope`` (older jobs smooth the cut).
            new_only = (
                lead_in is not None and self._smoothing.get("scope") == SMOOTH_SCOPE_NEW_SEGMENTS
            )
            self._smooth_movie(frames, lead_in=lead_in if new_only else None, sound=sound)
        return str(self._ledger.assembly["output_path"]), str(outcome.manifest_path)

    def _join_frame_rate(
        self, spec: SegmentSpec, originals: Sequence[Path], *, cancel_token: CancelToken | None
    ) -> FrameRateJoin | None:
        """VUX-9c: ``spec``'s frames brought to the plan's rate, or ``None`` when it is made at the plan's rate.

        RIFE is the job's own (the cut smoothing block's executable and models, else the default search)."""

        native = self._plan.segment_fps(spec)
        if native == self._plan.fps:
            return None
        if spec.index in self._joins:
            return self._joins[spec.index]
        settings = self._smoothing or {}
        join: FrameRateJoin = self._convert_rate(
            originals,
            native_fps=native,
            output_fps=self._plan.fps,
            out_dir=self._run_dir / "sequence" / "converted" / f"seg_{spec.index:02d}",
            request=VideoInterpolationRequest(
                executable_path=settings.get("executable_path") or None,
                model_dir=settings.get("model_dir") or None,
            ),
            cancel_token=cancel_token,
        )
        if len(join.frames) != self._plan.output_frame_count(spec):
            raise SequenceAssemblyError(
                f"segment {spec.index} was joined to {len(join.frames)} frames at {self._plan.fps} fps, "
                f"but the plan expects {self._plan.output_frame_count(spec)}"
            )
        if join.warning:
            logger.warning("Segment %s frame-rate join: %s", spec.index, join.warning)
        self._joins[spec.index] = join
        return join

    def _reusable_parent_smoothing(self, lead_in: StoryboardLeadIn) -> list[Path] | str:
        """CONT-SMOOTH: the parent take's already-smoothed frames for the lead-in, or why they cannot be used.

        The first ``K - 1`` lead-in frames (K = ``lead_in.frame_count``; the K-th is the hand-off, which RIFE reads again
        as context) were smoothed by the parent at ``multiplier`` frames each. They are reused when the parent was smoothed
        at this job's multiplier and rate, its movie is present and its SHA-256 is the recorded one. Returns the decoded
        PNG paths (``(K - 1) * multiplier`` of them) or a one-line reason; the caller then smooths the whole cut."""

        assert self._smoothing is not None
        recorded = self._smoothing.get("lead_in_smoothed")
        if not isinstance(recorded, Mapping):
            return "the parent take's smoothed movie was not recorded"
        count = lead_in.frame_count
        if count < 2:
            return "the hand-off is the first frame, so no earlier frames exist"
        multiplier = int(
            self._smoothing.get("multiplier") or default_rife_multiplier(self._plan.fps)
        )
        try:
            matches = (
                int(recorded["multiplier"]) == multiplier
                and int(recorded["native_fps"]) == self._plan.fps
                and int(recorded["output_frames"]) == int(recorded["frames"]) * multiplier
                and int(recorded["frames"]) >= count
            )
            movie = Path(str(recorded["path"]))
            expected = str(recorded["sha256"]).lower()
        except (KeyError, TypeError, ValueError):
            return "the parent take's smoothed movie record is incomplete"
        if not matches:
            return f"the parent take was not smoothed at x{multiplier} and {self._plan.fps} fps"
        if not movie.is_file():
            return "the parent take's smoothed movie is missing"
        try:
            if self._hash_file(movie).lower() != expected:
                return "the parent take's smoothed movie changed since it was recorded"
            return self._decode_smoothed(
                movie,
                self._run_dir / "sequence" / "lead_in_smoothed",
                (count - 1) * multiplier,
                self._cancel_token,
            )
        except (SequenceFrameError, OSError) as exc:
            return f"the parent take's smoothed frames could not be read ({type(exc).__name__})"

    def _smooth_movie(
        self,
        frames: Sequence[Path],
        *,
        lead_in: StoryboardLeadIn | None = None,
        sound: Sequence[SoundSpan] = (),
    ) -> None:
        """VID-FRAME: the smoothed cut becomes the movie; the native-rate one stays on disk as retained.

        CONT-SMOOTH: with a ``lead_in`` (a Continue take that froze ``scope``), RIFE runs only on the take's new frames,
        reading the hand-off frame as context. The lead-in's frames come from the parent take's own smoothed movie when
        that is usable (``_reusable_parent_smoothing``): same multiplier and rate, file present, recorded hash. When it
        is not, the whole cut is smoothed as before; never a lead-in of repeated native frames. ``assembly.smoothing_scope``
        records which path ran and why."""

        assert self._ledger.assembly is not None and self._smoothing is not None
        native = Path(str(self._ledger.assembly["output_path"]))
        call: dict[str, Any] = {"frame_paths": frames}
        scope: dict[str, Any] | None = None
        if lead_in is not None:
            reused = self._reusable_parent_smoothing(lead_in)
            if isinstance(reused, str):
                logger.warning("Continue smooths the whole cut: %s", reused)
                scope = {"scope": SMOOTH_SCOPE_NEW_SEGMENTS, "path": "whole_cut", "reason": reused}
            else:
                count = lead_in.frame_count
                call = {
                    "frame_paths": frames[count:],
                    "context_frame_path": frames[count - 1],
                    "earlier_output_paths": reused,
                }
                recorded = dict(self._smoothing["lead_in_smoothed"])
                scope = {
                    "scope": SMOOTH_SCOPE_NEW_SEGMENTS,
                    "path": "parent_smoothed",
                    "reused_frames": len(reused),
                    "new_source_frames": len(frames) - count,
                    "source": {key: recorded.get(key) for key in ("job_id", "path", "sha256")},
                }
        try:
            request = VideoInterpolationRequest(
                multiplier=self._smoothing.get("multiplier"),
                executable_path=self._smoothing.get("executable_path"),
                model_dir=self._smoothing.get("model_dir"),
            )
            result = retry_file_in_use(
                lambda: self._interpolate(
                    output_path=native.with_name(f"{native.stem}_smooth.mp4"),
                    source_fps=self._plan.fps,
                    request=request,
                    cancel_token=self._cancel_token,
                    **call,
                ),
                self._cancel_token,
            )
        except CancellationError:
            raise
        except STEP_FAILURES as exc:
            # Every segment is already generated: keep the native-rate movie and say why it is not smoothed.
            self._check_cancel()
            if not clip_is_usable(native):
                raise
            logger.warning("The assembled movie was not smoothed: %s", exc)
            self._ledger.assembly = {
                **self._ledger.assembly,
                "interpolation_error": f"{type(exc).__name__}: {exc}"[:500],
                STEP_WARNINGS_KEY: ["The assembled movie was not smoothed."],
            }
            return
        finally:
            shutil.rmtree(self._run_dir / "sequence" / "lead_in_smoothed", ignore_errors=True)
        smoothed = Path(result.video_path)
        add_cut_sound(  # before the tags: writing the sound drops StableNew's own
            smoothed,
            sound,
            fps=self._plan.fps,
            hash_file=self._hash_file,
            cancel_token=self._cancel_token,
        )
        for path, role in ((native, OUTPUT_ROLE_RETAINED_SOURCE), (smoothed, OUTPUT_ROLE_PRIMARY)):
            write_video_container_metadata(
                path, {"job_id": self._job_id, "stage": self._plan.stage, "output_role": role}
            )
        assembly = dict(self._ledger.assembly)
        assembly["native"] = {
            "output_path": str(native),
            "output_sha256": self._hash_file(native),
            "total_frames": assembly["total_frames"],
            "fps": assembly["fps"],
        }
        assembly.update(
            output_path=str(smoothed),
            output_sha256=self._hash_file(smoothed),
            total_frames=result.output_frame_count,
            fps=result.output_fps,
            interpolation=result.to_dict(),
        )
        if scope is not None:
            assembly["smoothing_scope"] = scope
        self._ledger.assembly = assembly

    def _segment_outputs(self) -> list[str]:
        ordered: list[str] = []
        for index in sorted(self._outputs):
            ordered.extend(self._outputs[index])
        for ledger_segment in self._ledger.segments:
            if ledger_segment.index not in self._outputs and ledger_segment.clip is not None:
                ordered.append(ledger_segment.clip.path)  # a resumed prefix's copied clip
        return ordered

    # ------------------------------------------------------------------ plumbing

    def _check_cancel(self) -> None:
        if self._cancel_token is not None and self._cancel_token.is_cancelled():
            raise CancellationError("the video sequence was cancelled")

    def _persist(self) -> None:
        self._ledger_sha = write_ledger(self._ledger_path, self._ledger)
        if self._on_persist is not None:
            self._on_persist(self._ledger_path, self._ledger_sha, self._ledger)

    def _persist_quietly(self) -> None:
        try:
            self._persist()
        except Exception:  # noqa: BLE001 - never mask the error that ended the sequence
            logger.exception("could not write the final sequence ledger")

    def _release_once(self) -> None:
        if self._release_runtime is None:
            return
        try:
            release = _call_release(self._release_runtime, self._ledger.state == STATE_COMPLETED)
        except Exception as exc:  # noqa: BLE001 - one attempt; a failed release is recorded, never raised
            logger.exception("sequence-end runtime release failed")
            release = {
                "released": False,
                "error": f"release raised {type(exc).__name__}: {exc}"[:500],
            }
        if release is not None:
            self._ledger.runtime_release = dict(release)
            self._persist_quietly()


def _call_release(
    release: Callable[..., Mapping[str, Any] | None], completed: bool
) -> Mapping[str, Any] | None:
    """VIDEO-SEQ-WARM: tell a release callable that accepts it whether the sequence completed (it may keep warm)."""

    try:
        accepts = "completed" in inspect.signature(release).parameters
    except (TypeError, ValueError):
        accepts = False
    return release(completed=completed) if accepts else release()


def _terminal_state(exc: BaseException) -> str:
    if isinstance(exc, CancellationError):
        return STATE_CANCELLED
    if isinstance(exc, (KeyboardInterrupt, SystemExit, GeneratorExit)):
        return STATE_INTERRUPTED
    return STATE_FAILED


def sequence_artifact_payload(outcome: SequenceOutcome, plan: SequencePlan) -> dict[str, Any]:
    """The run-metadata record of a finished sequence (the shape history and the legacy readers already know)."""

    segments = outcome.ledger.segments
    payload: dict[str, Any] = {
        "sequence_id": plan.sequence_id,
        "job_id": outcome.ledger.job_id,
        "plan_sha256": outcome.ledger.plan_sha256,
        "total_segments": len(plan.segments),
        "completed_segments": len(segments),
        "is_complete": len(segments) == len(plan.segments),
        "sequence_manifest_path": str(outcome.ledger_path),
        "ledger_path": str(outcome.ledger_path),
        "ledger_sha256": outcome.ledger_sha256,
        "ledger_state": outcome.ledger.state,
        "segment_provenance": [
            {
                "segment_index": segment.index,
                "seed": segment.seed,
                "frame_count": segment.frame_count,
                "origin": segment.origin,
                "primary_output_path": None if segment.clip is None else segment.clip.path,
                "manifest_path": None if segment.manifest is None else segment.manifest.path,
                "final_frame": segment.final_frame.to_dict(),
                "carry_forward_policy": plan.segments[segment.index].anchor_policy,
            }
            for segment in segments
        ],
        "all_output_paths": outcome.output_paths,
        "assembled_video": dict(outcome.ledger.assembly or {}) or None,
        "runtime_release": dict(outcome.ledger.runtime_release or {}) or None,
        "replay": dict(outcome.ledger.replay or {}) or None,
    }
    # Only a storyboard take records its cut manifest; v1 records keep exactly their historical keys.
    if plan.policy_version == SEQUENCE_POLICY_VERSION_V2:
        cut = outcome.ledger.cut_manifest
        payload["cut_manifest"] = None if cut is None else dict(cut)
    if outcome.ledger.licence_attestation is not None:
        payload[ATTESTATION_KEY] = dict(outcome.ledger.licence_attestation)
    return payload


def parse_sequence_plan(sequence_config: Mapping[str, Any], *, stage_name: str) -> SequencePlan:
    """The frozen plan of a stage config's ``sequence_metadata``, validated again at run time.

    A block in the retired pre-SEQ-330 shape (``total_segments``) was never produced by any admission path and cannot
    be executed; it is refused with a readable message, and the record itself stays readable."""

    if "segments" not in sequence_config:
        raise SequencePlanError(
            "this job carries a sequence block from before PR-VID-SEQ-330 (total_segments), which can no longer be "
            "executed; re-admit the sequence so it is frozen as a typed plan"
        )
    plan = SequencePlan.from_dict(sequence_config)
    errors = plan.validate()
    if errors:
        raise SequencePlanError("; ".join(errors))
    if plan.stage != stage_name:
        raise SequencePlanError(
            f"the sequence plan is for {plan.stage} but the job's stage is {stage_name}"
        )
    return plan


def parse_replay_block(raw: Any) -> dict[str, Any] | None:
    """The ``sequence_replay_of`` block of a stage config (``None`` when absent); a malformed one is refused."""

    if raw is None:
        return None
    if not isinstance(raw, Mapping) or set(raw) != REPLAY_BLOCK_KEYS:
        raise SequencePlanError(
            f"{REPLAY_KEY} must name exactly {', '.join(sorted(REPLAY_BLOCK_KEYS))}"
        )
    return {key: raw[key] for key in REPLAY_BLOCK_KEYS}


def run_sequence_stage(
    *,
    runner: Any,
    stage_name: str,
    njr: Any,
    current_stage_paths: list[str],
    sequence_config: Mapping[str, Any],
    run_dir: Path,
    cancel_token: CancelToken | None,
    variants: list[dict[str, Any]],
    metadata: dict[str, Any],
    survivor_telemetry: Any = None,
    hash_file: FileHasher = sha256_of,
) -> list[str]:
    """What ``PipelineRunner._execute_sequence`` does: run the plan's segments inside the one job and return its outputs."""

    from src.video.video_artifact_helpers import build_video_artifact_bundle

    run_dir = Path(run_dir).resolve()
    plan = parse_sequence_plan(sequence_config, stage_name=stage_name)
    config_dict = runner._stage_config_dict_for_video(njr, stage_name)
    # Continuity and plan-origin provenance: the NJR's own, else what the plan froze at admission.
    continuity_link = runner._resolve_continuity_link(
        njr, metadata=metadata, sequence_config=sequence_config
    )
    plan_origin = runner._resolve_plan_origin(
        njr, metadata=metadata, sequence_config=sequence_config
    )
    if continuity_link:
        metadata["continuity"] = dict(continuity_link)
    if plan_origin:
        metadata["plan_origin"] = dict(plan_origin)
    resume = config_dict.get("sequence_resume")
    replay = parse_replay_block(config_dict.get(REPLAY_KEY))
    if resume is not None and replay is not None:
        raise SequencePlanError("a job is either a resume or a full replay, never both")
    if not current_stage_paths:
        raise SequencePlanError("a sequence needs the job's source image")

    def run_segment(segment: SegmentSpec, input_path: str, hold: bool) -> SegmentRun:
        sink: list[Any] = []
        capture = (
            {
                "sequence_capture": {
                    "native_final_frame_path": str(
                        run_dir / "sequence" / "native" / f"seg_{segment.index:02d}_native_last.png"
                    )
                }
            }
            if plan.stage == STAGE_SVD_NATIVE
            else None
        )
        paths = runner._execute_video_stage(
            stage_name=stage_name,
            njr=njr,
            current_stage_paths=[input_path],
            # Exactly the frozen segment values - an explicitly empty prompt is dispatched empty, never replaced by
            # the job's. Native SVD takes no prompts, so it keeps the job's (unused) ones.
            prompt=segment.prompt
            if plan.stage == STAGE_VIDEO_WORKFLOW
            else str(getattr(njr, "positive_prompt", "") or ""),
            negative_prompt=segment.negative_prompt
            if plan.stage == STAGE_VIDEO_WORKFLOW
            else str(getattr(njr, "negative_prompt", "") or ""),
            run_dir=run_dir,
            cancel_token=cancel_token,
            variants=variants,
            metadata=metadata,
            survivor_telemetry=survivor_telemetry,
            stage_config_overrides=segment_overrides(
                plan,
                segment,
                base_controls=(config_dict.get("video_execution") or {}).get("controls"),
            ),
            request_job_id=f"{njr.job_id}_seg{segment.index:02d}",
            hold_runtime=hold,
            context_extra=capture,
            result_sink=sink,
        )
        if not sink:
            raise RuntimeError(f"segment {segment.index} produced no result")
        return SegmentRun(raw_result=sink[-1].to_variant_payload(), output_paths=tuple(paths))

    def release_runtime(completed: bool = False) -> Mapping[str, Any] | None:
        intent = runner._video_resolver.build_intent(stage_name, config_dict, has_source_image=True)
        backend = runner._video_resolver.resolve(stage_name, intent)
        release = getattr(backend, "release_for_sequence", None)
        if release is None:
            return None
        workflows = [
            (item.workflow_id, item.workflow_version) for item in plan.segments if item.workflow_id
        ]
        try:
            accepts = "completed" in inspect.signature(release).parameters
        except (TypeError, ValueError):
            accepts = False
        released: Mapping[str, Any] = (
            release(workflows, completed=completed) if accepts else release(workflows)
        )
        return released

    stem_of = getattr(runner, "_video_output_stem", None)
    assembly_stem = (
        stem_of(njr, stage_name, config_dict, current_stage_paths[0], run_dir=run_dir)
        if callable(stem_of)
        else ""
    )
    executor = VideoSequenceExecutor(
        assembly_stem=assembly_stem if isinstance(assembly_stem, str) else "",
        # The same provenance record every segment's request carries (``context_metadata["provenance"]``).
        licence_attestation=recorded_attestation(getattr(njr, "extra_metadata", None)),
        plan=plan,
        job_id=str(njr.job_id),
        run_dir=run_dir,
        run_segment=run_segment,
        release_runtime=release_runtime,
        cancel_token=cancel_token,
        hash_file=hash_file,
        replay_reference=replay,
        smoothing=config_dict.get("cut_interpolation"),
        on_persist=lambda path, sha, ledger: metadata.__setitem__(
            "sequence_artifact",
            {
                "sequence_id": plan.sequence_id,
                "plan_sha256": ledger.plan_sha256,
                "ledger_path": str(path),
                "ledger_sha256": sha,
                "ledger_state": ledger.state,
                "completed_segments": ledger.completed_prefix,
                "next_segment": ledger.next_segment,
                "total_segments": len(plan.segments),
            },
        ),
    )
    outcome = executor.execute(source_image_path=current_stage_paths[0], resume=resume)
    artifact = sequence_artifact_payload(outcome, plan)
    if continuity_link:
        artifact["continuity_link"] = dict(continuity_link)
    if plan_origin:
        artifact["plan_origin"] = dict(plan_origin)
    metadata["sequence_artifact"] = artifact
    if outcome.assembled_path:
        bundle = build_video_artifact_bundle(
            stage=stage_name,
            backend_id=str(metadata.get("video_primary_backend_id") or stage_name),
            primary_path=outcome.assembled_path,
            output_paths=[outcome.assembled_path],
            video_paths=[outcome.assembled_path],
            gif_paths=[],
            frame_paths=[],
            manifest_path=outcome.assembly_manifest_path,
            manifest_paths=[
                path for path in (outcome.assembly_manifest_path, str(outcome.ledger_path)) if path
            ],
            thumbnail_path=None,
            source_image_path=current_stage_paths[0],
        )
        metadata["assembled_video_artifact"] = dict(bundle)
        metadata.setdefault("video_artifacts", {})["assembled_video"] = dict(bundle)
        primary = dict(metadata.get("video_primary_artifact") or {})
        # The bundle a consumer plays or hands to Movie Clips is the assembled movie and nothing else: the runner's
        # aggregate carried the last segment's frames, and every segment clip stays listed in ``sequence_artifact``.
        primary.update(
            primary_path=outcome.assembled_path,
            output_paths=[outcome.assembled_path],
            video_paths=[outcome.assembled_path],
            frame_paths=[],
        )
        metadata["video_primary_artifact"] = primary
    return outcome.output_paths


__all__ = [
    "ALLOWED_OVERRIDES",
    "CUT_MANIFEST_FILE_NAME",
    "REPLAY_KEY",
    "SegmentCallback",
    "SegmentRun",
    "SequenceOutcome",
    "VideoSequenceExecutor",
    "WHOLE_VALUE_OVERRIDES",
    "apply_stage_overrides",
    "parse_replay_block",
    "parse_sequence_plan",
    "run_sequence_stage",
    "segment_overrides",
    "sequence_artifact_payload",
]
