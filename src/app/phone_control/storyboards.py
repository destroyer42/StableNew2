"""PHONE-STORYBOARD: make a Storyboard from a picture or a clip, and branch a take, from the phone.

All three go through ``StoryboardSubmissionService``. Making a Storyboard queues nothing: it is saved when the phone
confirms, under an id taken from the confirming receipt, so an answer lost to a restart does not make a second one.
Branching queues one sibling take, built on admission like a continuation. Refusals are the schema's closed detail
codes. Worker-safe; never Tk.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

from src.app.phone_control import clip_helpers, continue_motion
from src.app.phone_control.clip_sets import SETTINGS_VERSION
from src.app.phone_control.descriptors import setting_set
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
)
from src.app.review_gateway_protocol import ActionInput
from src.app.site_media_files import SiteOutputError
from src.app.site_phone_continue import (
    AdmitRecords,
    carried_lines,
    phone_storyboard_service,
    published_clip_job,
    shown_prompt,
)
from src.app.site_phone_video import make_video_spec, phone_specs
from src.controller.continue_clip import (
    ClipContinuation,
    ContinueRefused,
    branch_prompt,
    branch_take,
    branch_view,
    branched_take,
    inspect_continuation,
)
from src.controller.storyboard_submission_service import StoryboardSubmissionService
from src.video.licence_attestation import attestation_record, declared_attestation
from src.video.storyboard_root import StoryboardRootError, check_clip_job, prepare_image_root
from src.video.storyboard_tree import StoryboardTreeError
from src.video.workflow_warnings import accepted_workflow_warnings

_ID_SPACE: Final = uuid.uuid5(uuid.NAMESPACE_URL, "stablenew:phone-storyboard")
_TITLE_WORDS: Final = 48
_IMAGE_SUFFIXES: Final = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_VIDEO_SUFFIXES: Final = frozenset({".mp4", ".webm", ".mov", ".mkv"})


def storyboard_id_for(receipt_id: str) -> str:
    """The id of the Storyboard one confirmed request makes."""

    return uuid.uuid5(_ID_SPACE, receipt_id).hex


def _title(*candidates: str) -> str:
    return next(
        (
            words[:_TITLE_WORDS].rstrip()
            for words in (" ".join(str(item or "").split()) for item in candidates)
            if words
        ),
        "From the phone",
    )


def _created(
    context: ControlContext,
    root: Path,
    receipt_id: str,
    make: Any,
) -> Mapping[str, Any]:
    """The Storyboard of ``receipt_id``: the one already saved, else ``make(service)``."""

    storyboard_id = storyboard_id_for(receipt_id)
    jobs = context.app
    service = phone_storyboard_service(
        context.repository, root, lambda: jobs.job_service, new_id=lambda: storyboard_id
    )
    try:
        tree = service.store.load(storyboard_id)
    except StoryboardTreeError:
        tree = make(service)
    return {"storyboard_id": tree.storyboard_id, "title": tree.title}


def _creation(
    lines: tuple[str, ...], identity: tuple[str, ...], kind: str, apply: Any
) -> CompiledAction:
    return CompiledAction((), lines, (), identity, reprocess=False, kind=kind, apply=apply)


def _from_image(
    context: ControlContext,
    service: StoryboardSubmissionService,
    root: Path,
    path: Path,
    digest: str,
    text: str,
) -> CompiledAction:
    spec = make_video_spec(phone_specs(service.registry))
    if spec is None:
        raise ActionRefused("video_unavailable")
    settings = {"workflow_id": spec.workflow_id, "workflow_version": spec.workflow_version}
    # Reads only: the workflow and the picture are checked now, and nothing is saved until the confirm.
    prepared = prepare_image_root(image_path=path, settings=settings, registry=service.registry)
    prompt = context.host.image_baseline(path).get("prompt")
    # A typed name is kept whole; only a name taken from a prompt is shortened.
    title = text or _title(str(prompt or ""), path.stem)
    return _creation(
        (
            "A new Storyboard from this picture. Nothing is queued.",
            f"Title: {title}",
            f"{spec.display_name} makes its takes · {prepared.width}×{prepared.height}",
            "Add the first take at the PC.",
        ),
        ("storyboard_from_image", digest, *spec.registry_key, title),
        "video",
        lambda receipt_id: _created(
            context,
            root,
            receipt_id,
            lambda own: own.create_from_image(str(path), settings, title),
        ),
    )


def _clip(service: StoryboardSubmissionService, path: Path) -> ClipContinuation:
    job_id = published_clip_job(service.job_repository(), path)
    try:
        return inspect_continuation(service, job_id)
    except ContinueRefused as exc:
        raise ActionRefused("operation_unsupported") from exc


def _from_clip(
    context: ControlContext,
    service: StoryboardSubmissionService,
    root: Path,
    path: Path,
    digest: str,
    text: str,
) -> CompiledAction:
    clip = _clip(service, path)
    check_clip_job(service.job_repository(), clip.job_id, service.registry)
    title = text or _title(clip.motion_phrase, clip.prompt, path.stem)
    again = (
        (f'This clip is already in "{clip.storyboard_title}"; this makes a second Storyboard.',)
        if clip.storyboard_id
        else ()
    )
    return _creation(
        (
            "A new Storyboard that starts with this clip. Nothing is queued.",
            f"Title: {title}",
            f"{clip.workflow_label} makes its takes.",
            *again,
        ),
        ("storyboard_from_clip", clip.job_id, digest, title, clip.storyboard_id),
        "video",
        lambda receipt_id: _created(
            context, root, receipt_id, lambda own: own.create_from_clip(clip.job_id, title)
        ),
    )


def _told(refusal: continue_motion.MotionRefused) -> ActionRefused:
    """``refusal`` with its sentence, which the phone reads from the settings' hint."""

    hint = refusal.why[:200]
    said = setting_set("branch_take", [], version=SETTINGS_VERSION, hint=hint, action="branch_take")
    return ActionRefused(refusal.detail, settings=said)


def _branch(
    service: StoryboardSubmissionService,
    path: Path,
    digest: str,
    text: str,
    seed: int,
    video: Any,
    change: Mapping[str, Any] | None = None,
) -> CompiledAction:
    """Another take of the shot; with ``change`` (PHONE-AGAIN-TAKES) the same take with the words, length and seed the
    operator edited: ``prompt`` (whole, motion words included), ``motion``, ``negative``, ``frame_count``, ``seed``
    (text) and ``lines`` (what the summary says was changed)."""

    change = change or {}
    clip = _clip(service, path)
    if not clip.takes_storyboard:
        raise ActionRefused("operation_unsupported")
    try:
        tree, take = branched_take(service, clip)
    except ContinueRefused as exc:
        raise ActionRefused("not_a_take") from exc
    try:
        # STORY-MIX: a motion-driven take runs its own engine again, so the summary and its digest name that one.
        clip = branch_view(service, clip, take)
    except ContinueRefused as exc:  # only a motion-driven take's own engine can be missing here
        missing = continue_motion.refused("video_unavailable", continue_motion.NO_ENGINE)
        raise _told(missing) from exc
    if change.get("frame_count") and clip.motion is None:
        clip = replace(clip, frame_count=int(change["frame_count"]))
    prompt = change.get("prompt") or branch_prompt(clip, take, text)
    seed_text = str(change.get("seed") or seed)
    if not prompt.strip():
        raise ActionRefused("prompt_required")
    spec = service.registry.get(clip.workflow_id, clip.workflow_version or None)
    motion = clip.motion
    moved: tuple[str, ...] = ()
    if motion is not None:
        try:
            moved = continue_motion.branch_lines(service, clip, take, video, prompt=prompt)
        except continue_motion.MotionRefused as refusal:
            raise _told(refusal) from refusal
    # VID-CAND-LTX25: the phone's confirm of a summary that states the sentence is the operator's attestation.
    attestation = declared_attestation(clip.workflow_id)

    def build(admit: AdmitRecords) -> list[str]:
        try:
            return queued(admit)
        except (ValueError, OSError) as exc:
            if motion is None:
                raise
            raise _told(continue_motion.plain_refusal(exc)) from exc

    def queued(admit: AdmitRecords) -> list[str]:
        result = branch_take(
            service,
            inspect_continuation(service, clip.job_id),
            motion_phrase=text or str(change.get("motion") or ""),
            seed=seed_text,
            prompt=change.get("prompt") or None,
            negative_prompt=change.get("negative"),
            frame_count=change.get("frame_count"),
            experimental_opt_in=clip.experimental,
            admit=admit,
            licence_attestation=None if attestation is None else attestation_record(attestation),
        )
        return list(result.job_ids)

    length = "" if clip.policy is None else f"{clip.policy.seconds(clip.frame_count):.1f} s"
    return CompiledAction(
        (),
        (
            f'Another take of this shot in "{tree.title}", from the same frame.',
            " · ".join(
                part
                for part in (
                    clip.workflow_label,
                    length,
                    "same seed"
                    if change.get("seed") == take.seed_intent and change
                    else "new seed",
                )
                if part
            ),
            *change.get("lines", ()),
            *moved,
            f"Prompt: {shown_prompt(prompt, text or clip.motion_phrase)}",
            *carried_lines(
                clip,
                length="" if moved else length,
                helpers=clip.helper_loras,
                dropped=clip.helpers_dropped,
            ),
            *(() if attestation is None else (attestation.text,)),
            "The clip comes back to the inbox when it is published.",
        ),
        accepted_workflow_warnings(spec, opted_in=clip.experimental),
        (
            "branch_take",
            clip.job_id,
            tree.storyboard_id,
            take.take_id,
            take.parent_id,
            str(take.handoff_index),
            clip.workflow_id,
            clip.workflow_version,
            str(clip.frame_count),
            prompt,
            clip.negative_prompt if change.get("negative") is None else str(change["negative"]),
            clip_helpers.text(clip.helper_loras),
            digest,
            *(("again", str(change.get("seed") or "")) if change else ()),
            *(() if motion is None else (motion.driver_sha256, str(motion.start))),
            *(() if attestation is None else (attestation.version,)),
        ),
        reprocess=False,
        kind="video",
        build=build,
        pairs_original=bool(change.get("again")),
    )


class StoryboardHandler(ControlHandler):
    def compile_action(
        self,
        context: ControlContext,
        action: str,
        path: Path,
        digest: str,
        seeds: tuple[int, ...],
        options: ActionInput,
    ) -> CompiledAction:
        suffixes = _IMAGE_SUFFIXES if action == "storyboard_from_image" else _VIDEO_SUFFIXES
        if path.suffix.lower() not in suffixes or options.variants is not None:
            raise ActionRefused("operation_unsupported")
        if options.settings:
            raise ActionRefused("setting_unknown")
        root = context.output_root
        if root is None:
            raise ActionRefused("video_unavailable")
        jobs = context.app
        service = phone_storyboard_service(context.repository, root, lambda: jobs.job_service)
        text = " ".join(str(options.text or "").split())
        try:
            if action == "storyboard_from_image":
                return _from_image(context, service, root, path, digest, text)
            if action == "storyboard_from_clip":
                return _from_clip(context, service, root, path, digest, text)
            return _branch(service, path, digest, text, seeds[0], context.video)
        except ActionRefused:
            raise
        except SiteOutputError as exc:
            raise ActionRefused(str(exc)) from exc
        except StoryboardRootError as exc:
            raise ActionRefused("operation_unsupported") from exc
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            raise ActionRefused("compile_failed") from exc


HANDLER: Final = StoryboardHandler()


__all__ = ["HANDLER", "StoryboardHandler", "storyboard_id_for"]
