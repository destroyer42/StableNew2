"""A ``video_workflow`` intent that continues a finished clip (``fields.continue_from``).

The meaning is the Video Workflow's Continue mode (``src/controller/continue_clip.py``): the clip keeps its engine,
starts from the same hand-off frame and joins the clip's Storyboard. Planning only reads: it refuses fail-closed and
builds a throwaway preview job, for the warnings and the time estimate. The job that is queued is built by
``continue_clip`` itself at admission, so nothing is written to a Storyboard for a batch that waits or is refused.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.app.batch_inbox.reasons import BatchRejected, RejectReason
from src.app.batch_inbox.schema import CONTINUE_FIELD, VideoWorkflowIntent
from src.controller.continue_clip import (
    ClipContinuation,
    ContinueRefused,
    choose_handoff,
    continuation_frames,
    continue_clip,
    inspect_continuation,
)
from src.controller.storyboard_submission_service import StoryboardSubmissionService
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.video.handoff_frame import DEFAULT_PICK, Handoff
from src.video.motion_intent import compose_prompt
from src.video.storyboard_import import resolve_published_clip
from src.video.storyboard_root import clip_last_frame
from src.video.wan_helper_loras import HELPER_LORAS_KEY

_NO_JOB = {
    "unreadable": "the job history could not be read",
    "unfinished": "the job that made the clip has not completed",
    "unknown_job": "the clip is named after a job that is not in the job history",
    "not_generated": "no StableNew job made this file",
}


class ClipContinuer:
    """Reads, checks and builds continuations for the batch inbox."""

    def __init__(
        self,
        service: Callable[[], StoryboardSubmissionService],
        *,
        output_root: str | Path,
    ) -> None:
        self._service = service
        self._output_root = Path(output_root)

    def open(
        self, intent: VideoWorkflowIntent
    ) -> tuple[StoryboardSubmissionService, ClipContinuation]:
        """The clip ``intent`` names, checked against what Continue accepts; raises ``ContinueRefused``."""

        service = self._service()
        path = Path(str(intent.fields[CONTINUE_FIELD]))
        if not path.resolve().is_relative_to(self._output_root.resolve()):
            raise ContinueRefused("The clip to continue is not inside the app's output folder.")
        known = resolve_published_clip(path, repository=service.job_repository())
        if known.job_id is None:
            why = _NO_JOB.get(known.cause, "it cannot be traced to one finished job")
            raise ContinueRefused(f"{path.name} cannot be continued: {why}.")
        clip = inspect_continuation(service, str(known.job_id))
        if not clip.takes_storyboard:
            raise ContinueRefused(clip.reason)
        if (intent.workflow, intent.version) != (clip.workflow_id, clip.workflow_version):
            raise ContinueRefused(
                "A continuation keeps the clip's engine: this clip continues on "
                f"{clip.workflow_id} {clip.workflow_version}, not {intent.workflow} {intent.version}."
            )
        return service, clip

    def preview(
        self, builder: Any, intent: VideoWorkflowIntent, form: Mapping[str, Any]
    ) -> NormalizedJobRecord:
        """A job with the continuation's settings and hand-off frame. Never queued; no Storyboard is written."""

        service, clip = self.open(intent)
        with tempfile.TemporaryDirectory(prefix="stablenew-inbox-continue-") as scratch:
            frames = continuation_frames(service, clip, scratch)
            if frames:
                handoff = choose_handoff(clip, frames, DEFAULT_PICK)
                index = len(frames) - 1 if handoff.index is None else handoff.index
                picture = frames[index]
            else:
                picture = clip_last_frame(service.job_repository(), clip.job_id, scratch)
            values = dict(form)
            values["prompt"] = _text(clip, intent)
            values.setdefault("negative_prompt", clip.negative_prompt)
            values.setdefault("frame_count", clip.frame_count or None)
            values.setdefault(HELPER_LORAS_KEY, [dict(slot) for slot in clip.helper_loras])
            values["interpolation"] = {"enabled": bool(intent.fields.get("smooth", True))}
            frozen = builder.freeze_inputs(Path(picture), values)
            record: NormalizedJobRecord = builder.build_job(values, frozen).njr
        return record

    def queue(
        self,
        intent: VideoWorkflowIntent,
        submit: Callable[[list[NormalizedJobRecord]], Sequence[str]],
    ) -> None:
        """Queue the continuation as Continue does; ``submit`` admits the built jobs and returns their ids."""

        service, clip = self.open(intent)
        with tempfile.TemporaryDirectory(prefix="stablenew-inbox-continue-") as scratch:
            frames = continuation_frames(service, clip, scratch)
            handoff: Handoff | None = choose_handoff(clip, frames, DEFAULT_PICK) if frames else None
        fields = intent.fields
        seed = fields.get("seed")
        helpers = fields.get("loras")
        said = "prompt" in fields
        continue_clip(
            service,
            clip,
            prompt=str(fields["prompt"]) if said else clip.prompt,
            motion_phrase="" if said else clip.motion_phrase,
            frame_count=fields.get("frames"),
            seed="" if seed is None else str(seed),
            negative_prompt=str(fields.get("negative_prompt") or ""),
            handoff=handoff,
            experimental_opt_in=True,  # as for every batch video job: the warning must be accepted
            helper_loras=None if helpers is None else tuple(dict(slot) for slot in helpers),
            smooth=bool(fields.get("smooth", True)),
            admit=submit,
        )


def _text(clip: ClipContinuation, intent: VideoWorkflowIntent) -> str:
    if "prompt" in intent.fields:
        text = str(intent.fields["prompt"])
    else:
        text = compose_prompt(clip.prompt, clip.motion_phrase)
    if not text.strip():
        raise BatchRejected(
            RejectReason.PLANNING_FAILED, "Say what happens next; a continuation needs a prompt."
        )
    return text


__all__ = ["ClipContinuer"]
