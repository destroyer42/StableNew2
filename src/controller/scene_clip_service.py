"""COMPOSE-SCENE-FORM: a "follow a driver clip" job whose person is first put into a setting picture. Tk-free.

Two ordinary jobs, in order. The first is Review's Qwen edit of the start picture with the setting as its second picture
(``qwen_edit_job``). Its frozen job metadata carries ``scene_clip``: the clip form the tab or the phone would have submitted.
When that job ends, one JobService completion handler submits the clip from the new still through the video controller, the
way the tab does. The driving video is lined up to the start picture, so the clip cannot be built before the still exists;
that is why the still carries a request and not a finished clip job, and why no queue dependency is involved.

* The still is a normal output picture and stays, whatever the clip does. The clip records it as its source.
* A still that fails or is cancelled makes no clip.
* The request survives a restart while the still waits or runs. It is lost only if the app closes in the moment between the
  still and the clip; the still can then be followed by hand.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final

from src.controller.qwen_edit_job import prepare_qwen_edit
from src.controller.review_batch_service import ReviewBatchPreview
from src.pipeline.njr_core_v26 import thaw_json
from src.queue.job_model import JobStatus
from src.review.review_evidence import file_sha256
from src.review.review_lineage import resolve_result_images
from src.video.motion_alignment_lineup import LineUpCancelled, line_up
from src.video.motion_alignment_preparation import is_aligned_record
from src.video.motion_alignment_support import OUTCOME_FIELD, OUTCOME_OFF

log = logging.getLogger(__name__)

SCENE_CLIP_KEY: Final = "scene_clip"
SCENE_CLIP_VERSION: Final = 1
_PREPARED: Final = "prepared_motion_source"

#: The words of the composed stills the owner rated, for any person.
SCENE_INSTRUCTION: Final = (
    "Put the person from picture 2 into the scene of picture 1. Keep their face, hair, body and clothes exactly as in "
    "picture 2, standing on the open ground, full figure visible, lighting and perspective matching picture 1. Keep the "
    "scene of picture 1 unchanged."
)
#: Said before the job is queued, on the PC and the phone.
SCENE_LINES: Final = (
    "First a new picture is made: the person of the start picture in the setting. The clip then starts from it.",
    "If that picture fails or is cancelled, no clip is made.",
)


class SceneClipError(ValueError):
    """The request cannot be made or carried out; the message is written for the owner."""


def scene_clip_request(
    form: Mapping[str, Any],
    *,
    window: Mapping[str, Any] | None = None,
    whole: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """What the still carries about its clip.

    ``form`` is the clip form as it would be submitted. ``window`` is the part of the driving video to line up with the
    still (``None``: nothing to line up). ``whole`` asks for the whole driving video in parts: ``driver_frames``,
    ``join_blend_frames``, ``use_cache``, ``start``, ``convert`` and ``cover``. A line-up made for the start picture does not
    fit the still, so it is left out and made again; only "off" is kept.
    """

    kept = {name: value for name, value in form.items() if name != "source_lineage"}
    if is_aligned_record(kept.get(_PREPARED)):
        del kept[_PREPARED]
    said = kept.get(OUTCOME_FIELD)
    off = isinstance(said, Mapping) and said.get("outcome") == OUTCOME_OFF
    if not off:
        kept.pop(OUTCOME_FIELD, None)
    return {
        "version": SCENE_CLIP_VERSION,
        "form": thaw_json(kept),
        "window": None if off or whole or not window else thaw_json(dict(window)),
        "whole": thaw_json(dict(whole)) if whole else None,
    }


def prepare_scene_still(
    controller: Any,
    person: Path,
    setting: Path,
    request: Mapping[str, Any],
    *,
    metadata: Mapping[str, Any] | None = None,
) -> ReviewBatchPreview:
    """The still's job, carrying ``request``. Nothing is queued; a picture it cannot use is in ``blocked`` with why."""

    return prepare_qwen_edit(
        controller,
        person,
        SCENE_INSTRUCTION,
        setting=setting,
        metadata={**(metadata or {}), SCENE_CLIP_KEY: dict(request)},
    )


def queue_scene_clip(
    controller: Any, video: Any, person: Path, setting: Path, request: Mapping[str, Any]
) -> str:
    """Queue the still that carries ``request`` and return its job id (the PC's Queue; call it off the UI thread).

    A clip that could not be built from the start picture could not be built from the still either, so it is refused here,
    before the still costs any time. Raises with the reason; nothing is then queued.
    """

    if not request["whole"]:
        video.check_video_workflow_job(source_image_path=person, form_data=request["form"])
    preview = prepare_scene_still(controller, person, setting, request)
    if preview.blocked:
        raise SceneClipError(str(preview.blocked[0].error))
    controller.submit_review_reprocess_batch(preview)
    return str(preview.jobs[0].job_id)


def scene_request_of(job: Any) -> dict[str, Any] | None:
    """The clip request a finished job carries, or ``None`` for every other job."""

    record = getattr(job, "_normalized_record", None)
    metadata = getattr(record, "extra_metadata", None)
    found = metadata.get(SCENE_CLIP_KEY) if isinstance(metadata, Mapping) else None
    if not isinstance(found, Mapping) or found.get("version") != SCENE_CLIP_VERSION:
        return None
    request = thaw_json(found)
    return request if isinstance(request.get("form"), dict) else None


def submit_clip(
    video: Any, request: Mapping[str, Any], still: Path, still_job_id: str, cancel: threading.Event
) -> str:
    """Line the driving video up with ``still`` and submit the clip; returns its job id."""

    form = dict(request["form"])
    whole = request.get("whole")
    if whole:
        plan = video.whole_driver_plan(
            whole["driver_frames"],
            join_blend_frames=whole["join_blend_frames"],
            use_cache=whole["use_cache"],
            engine=tuple(whole["engine"]),
        )
        cover = whole.get("cover")
        return str(
            video.submit_whole_driver_job(
                source_image_path=str(still),
                form_data=form,
                plan=plan,
                start=whole["start"],
                convert=whole["convert"],
                cover=tuple(cover) if cover else None,
                cancel=cancel,
            )
        )
    if request.get("window"):
        asked = {**form, "source_image_path": str(still)}
        form.update(line_up(video, asked, request["window"], cancel=cancel).fields())
    form["source_lineage"] = {
        "source_job_id": still_job_id,
        "source_artifact_id": f"sha256:{file_sha256(still)}",
    }
    return str(video.submit_video_workflow_job(source_image_path=str(still), form_data=form))


def _stills(job: Any, result: Any) -> tuple[str, ...]:
    recorded = getattr(job, "result", None)
    for found in (recorded, result):
        if isinstance(found, Mapping):
            images = resolve_result_images(
                job.job_id, JobStatus.COMPLETED, job.created_at, found
            ).images
            if images:
                return tuple(str(path) for path in images)
    return ()


def attach_scene_clips(
    job_service: Any,
    video: Callable[[], Any],
    spawn: Callable[..., Any],
    say: Callable[[str], None] = lambda _words: None,
) -> None:
    """Make the clip of each finished setting still (composition root; a no-op for other jobs).

    ``video`` gives the video workflow controller, ``spawn`` starts a tracked thread (lining up takes seconds and must not
    hold the queue) and ``say`` shows the owner one sentence."""

    register = getattr(job_service, "register_completion_handler", None)
    if not callable(register):
        return
    started: set[str] = set()

    def make(job: Any, request: Mapping[str, Any], still: Path) -> None:
        try:
            clip = submit_clip(video(), request, still, str(job.job_id), threading.Event())
        except (LineUpCancelled, Exception) as error:  # noqa: BLE001 - said to the owner; the still is kept
            log.exception("The clip of a setting still could not be queued")
            say(f"No clip was made: {error} The picture in the setting is kept.")
            return
        say(f"The picture in the setting is ready; its clip is queued as job {clip}.")

    def finished(job: Any, result: Any) -> None:
        request = scene_request_of(job)
        if request is None or job.job_id in started:
            return
        status = result.get("status") if isinstance(result, Mapping) else None
        if status is JobStatus.CANCELLED:
            say("No clip was made: the picture in the setting was cancelled.")
            return
        if status is not JobStatus.COMPLETED:
            say("No clip was made: the picture in the setting failed.")
            return
        stills = _stills(job, result)
        if len(stills) != 1:
            say("No clip was made: the picture in the setting was not found.")
            return
        started.add(job.job_id)
        spawn(
            make,
            args=(job, request, Path(stills[0])),
            name="SceneClip",
            purpose="Line the driving video up with a finished setting still and queue its clip",
        )

    register(finished)


__all__ = [
    "SCENE_CLIP_KEY",
    "SCENE_INSTRUCTION",
    "SCENE_LINES",
    "SceneClipError",
    "attach_scene_clips",
    "prepare_scene_still",
    "queue_scene_clip",
    "scene_clip_request",
    "scene_request_of",
    "submit_clip",
]
