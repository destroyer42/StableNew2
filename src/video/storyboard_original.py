"""The Storyboard's original picture: what a motion-driven take re-reads (STORY-MIX; read-only).

A motion-driven take keeps the person by the picture the first clip was made from, never by the hand-off frame. An image
root is that picture. A clip root leads to the job it came from, and a job that itself continued another clip leads on:
a Storyboard take to its own Storyboard's root, a clip made from a kept frame to the clip that frame belongs to.

The file must still be the one the job recorded. One that moved or changed is replaced by the copy the job kept of it
(``note`` says so); with neither, :class:`OriginalPictureError` says why. The hand-off frame is never the answer.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from src.pipeline.njr_core_v26 import thaw_json
from src.video.motion_source_preparation import sha256_file
from src.video.sequence_plan import STAGE_SVD_NATIVE, STAGE_VIDEO_WORKFLOW, SequencePlan
from src.video.sequence_resume import PLAN_KEY, SequenceResumeError, plan_from_njr
from src.video.storyboard_cuts import read_job
from src.video.storyboard_import import jobs_named_by
from src.video.storyboard_tree import StoryboardTree, StoryboardTreeError, TreeRoot
from src.video.workflow_source_preparation import prepared_source_hash_prefix

#: How many earlier clips are followed back before giving up.
MAX_STEPS: Final = 12
#: Where a Continue keeps a decoded last frame, under the output root, in a folder named after the clip's job.
KEPT_FRAMES_FOLDER: Final = "continue_frames"

IMPORTED: Final = "This Storyboard started from an imported video, so there is no original picture for a motion-driven take to follow."
NO_PICTURE: Final = (
    "The first clip of this Storyboard was not made from a picture, so a motion-driven take has nothing to keep the "
    "person by."
)
UNCHECKED: Final = "The first clip recorded no fingerprint of its original picture, so a later change to the file cannot be seen."
USED_COPY: Final = (
    "The original picture is missing or was changed, so the copy its job kept is used."
)


class OriginalPictureError(ValueError):
    """There is no original picture a motion-driven take could follow; the message says why."""


@dataclass(frozen=True, slots=True)
class OriginalPicture:
    path: str
    sha256: str
    #: What the operator is told when it is not the first file itself ("" when it is).
    note: str = ""

    def to_source(self) -> dict[str, str]:
        """What ``build_sequence_njr`` takes as ``original``."""

        return {"path": self.path, "sha256": self.sha256}


@dataclass(frozen=True, slots=True)
class _Candidate:
    path: str
    #: The SHA-256 the job recorded, its first digits, or "" when it recorded none.
    digest: str


def resolve_original_picture(
    root: TreeRoot, repository: Any, load_tree: Callable[[str], StoryboardTree]
) -> OriginalPicture:
    """The original picture of the Storyboard that starts at ``root``. Raises :class:`OriginalPictureError`."""

    job_id = ""
    for _step in range(MAX_STEPS):
        if not job_id:
            if root.kind == "image":
                return _checked(_Candidate(root.image_path, root.image_sha256), None)
            if root.origin == "external":
                raise OriginalPictureError(IMPORTED)
            job_id = root.job_id
        found = _of_job(repository, job_id)
        if isinstance(found, OriginalPicture):
            return found
        if isinstance(found, _EarlierJob):
            job_id = found.job_id
            continue
        try:
            root, job_id = load_tree(found.storyboard_id).root, ""
        except (StoryboardTreeError, OSError) as exc:
            raise OriginalPictureError(
                "The Storyboard this clip was made in can no longer be read, so its original picture cannot be found."
            ) from exc
    raise OriginalPictureError(
        f"The original picture was not found within {MAX_STEPS} earlier clips. A motion-driven take needs it."
    )


# ------------------------------------------------------------------------------------------ one step back


@dataclass(frozen=True, slots=True)
class _EarlierJob:
    job_id: str


@dataclass(frozen=True, slots=True)
class _EarlierStoryboard:
    storyboard_id: str


def _of_job(repository: Any, job_id: str) -> OriginalPicture | _EarlierJob | _EarlierStoryboard:
    njr = getattr(read_job(repository, job_id), "_normalized_record", None)
    if njr is None:
        raise OriginalPictureError(
            f"The record of job {job_id[:8]} is gone, so the Storyboard's original picture cannot be found."
        )
    stage = _clip_stage(njr)
    plan = _plan(njr, stage)
    if plan is not None and plan.identity is not None:
        kept = plan.identity
        return _checked(
            _Candidate(str(kept["original_path"]), str(kept["original_sha256"])),
            _Candidate(str(kept["path"]), str(kept["sha256"])),
        )
    if plan is not None and plan.storyboard is not None and plan.storyboard.lead_in is not None:
        return _EarlierStoryboard(
            plan.storyboard.storyboard_id
        )  # its own source is a hand-off frame
    original, copy = _sources(njr, stage, plan)
    if original is None:
        raise OriginalPictureError(NO_PICTURE)
    earlier = _frame_of(repository, original.path, job_id)
    return _EarlierJob(earlier) if earlier else _checked(original, copy)


def _clip_stage(njr: Any) -> dict[str, Any]:
    stages = {stage.stage_type: stage for stage in getattr(njr, "stage_chain", ())}
    stage = stages.get(STAGE_VIDEO_WORKFLOW) or stages.get(STAGE_SVD_NATIVE)
    return {} if stage is None else dict(thaw_json(stage.extra) or {})


def _plan(njr: Any, stage: Mapping[str, Any]) -> SequencePlan | None:
    if not stage.get(PLAN_KEY):
        return None
    try:
        return plan_from_njr(njr, STAGE_VIDEO_WORKFLOW)
    except SequenceResumeError as exc:
        raise OriginalPictureError(
            f"The original picture cannot be read from the clip's record: {exc}"
        ) from exc


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _sources(
    njr: Any, stage: Mapping[str, Any], plan: SequencePlan | None
) -> tuple[_Candidate | None, _Candidate | None]:
    """The picture the job was made from, and the prepared copy it kept, each with the digest it recorded."""

    extra = _mapping(thaw_json(getattr(njr, "extra_metadata", None) or {}))
    identity = _mapping(_mapping(extra.get("video_workflow")).get("source_identity"))
    if identity.get("original_path") and identity.get("original_sha256"):
        copy = _Candidate(
            str(identity.get("prepared_path") or ""), str(identity.get("prepared_sha256") or "")
        )
        return _Candidate(str(identity["original_path"]), str(identity["original_sha256"])), copy
    preparation = _mapping(stage.get("source_preparation"))
    inputs = tuple(getattr(njr, "input_image_paths", ()) or ())
    prepared = str(preparation.get("prepared_image_path") or (inputs[0] if inputs else ""))
    original = str(preparation.get("original_source_path") or prepared)
    if not original:
        return None, None
    prepared_digest = str(_mapping(None if plan is None else plan.source).get("sha256") or "")
    digest = (
        prepared_digest if original == prepared else prepared_source_hash_prefix(prepared)
    )  # an older job names the original only by the copy's own file name
    return _Candidate(original, digest), _Candidate(prepared, prepared_digest)


def _frame_of(repository: Any, picture: str, job_id: str) -> str:
    """The earlier clip ``picture`` is a frame of, or "" when it is a picture of its own.

    Its file or folder is named after that clip's job: the kept last frame of a Continue, or a saved frame."""

    path = Path(picture)
    for named in jobs_named_by(repository, path):
        if named == job_id:
            continue
        njr = getattr(read_job(repository, named), "_normalized_record", None)
        if njr is not None and _clip_stage(njr):
            return named
    if path.parent.parent.name == KEPT_FRAMES_FOLDER:
        raise OriginalPictureError(
            f"The record of job {path.parent.name[:8]} is gone, so the Storyboard's original picture cannot be found."
        )
    return ""


def _checked(original: _Candidate, copy: _Candidate | None) -> OriginalPicture:
    digest = _digest(original)
    if digest:
        return OriginalPicture(original.path, digest, note="" if original.digest else UNCHECKED)
    if copy is not None and copy.digest and copy.path != original.path:
        digest = _digest(copy)
        if digest:
            return OriginalPicture(copy.path, digest, note=USED_COPY)
    raise OriginalPictureError(
        f"The original picture is missing or was changed: {original.path}. A motion-driven take needs it."
    )


def _digest(candidate: _Candidate) -> str:
    """The file's SHA-256 when it is still the recorded file, else ""."""

    try:
        actual = sha256_file(Path(candidate.path).expanduser()) if candidate.path else ""
    except OSError:
        return ""
    return actual if actual.startswith(candidate.digest) else ""


__all__ = [
    "IMPORTED",
    "MAX_STEPS",
    "NO_PICTURE",
    "UNCHECKED",
    "USED_COPY",
    "OriginalPicture",
    "OriginalPictureError",
    "resolve_original_picture",
]
