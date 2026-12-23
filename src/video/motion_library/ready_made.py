"""Ready-made movements (REFPACK-MOTION-LIB): the stick-figure clips the app draws itself, offered by the Motion Library.

``skeleton_driver_clips.MOVEMENTS`` are offered by name under ids of their own (``ready_<movement>``). Nothing is on disk
until a job needs one: ``ensure_clip`` then draws it at that job's size and length and adds it to the library as an ordinary
managed clip, whose ``DerivationRecord`` says which movement it is and how it was drawn. The same movement, size and length
is the same clip, found again by that record. From there on it is a library clip like any other: the hand-over, the hashes
and the job's checks are the ones every driving clip gets. The PC and the phone both come through ``ensure_for_job``.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any, Final

from src.video.driver_intent import plan_driver_clip, working_cover
from src.video.motion_intent import length_policy
from src.video.motion_library.importer import import_video
from src.video.motion_library.models import (
    FRAMING_FULL_BODY,
    LOCATOR_MANAGED,
    REVIEW_REVIEWED,
    SOURCE_STABLENEW_GENERATED,
    SUBJECT_HUMAN,
    AssetLocator,
    DerivationRecord,
    MotionAsset,
)
from src.video.motion_library.store import LibraryError, MotionLibraryStore
from src.video.motion_library.verification import FILE_UNVERIFIED, quick_check
from src.video.skeleton_driver_clips import (
    BASE_SIZE,
    FPS,
    FRAMES,
    MOVEMENTS,
    SCHEMA,
    Movement,
    SkeletonClipError,
    last_key,
    movement_keypoints,
    pose_person,
    write_clip,
)
from src.video.workflow_conditioning import MECH_RGB_VAE, conditioning_contract

ID_PREFIX: Final = "ready_"
SOURCE_TYPE: Final = "movement"
PROFILE: Final = "stick_figure"
TAG: Final = "ready-made"
#: What the phone's preview and the listed facts show; a job draws its own size and length.
PREVIEW_SIZE: Final = (480, 640)


class ReadyMadeRefused(Exception):
    """Why a ready-made movement cannot be used here, in words for the user."""


def is_ready_made(asset_id: str) -> bool:
    return asset_id.startswith(ID_PREFIX) and asset_id[len(ID_PREFIX) :] in MOVEMENTS


def _movement(asset_id: str) -> Movement:
    if not is_ready_made(asset_id):
        raise ReadyMadeRefused("This ready-made movement is not in this version of the app.")
    return MOVEMENTS[asset_id[len(ID_PREFIX) :]]


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


def definition_digest(asset_id: str) -> str:
    """What identifies the movement itself, whatever size it is drawn at: its keyframes and the clip format."""

    return _digest([SCHEMA, FPS, asdict(_movement(asset_id))])


def _drawing_digest(asset_id: str, size: Sequence[int], frames: int) -> str:
    return _digest([definition_digest(asset_id), list(size), frames])


def ready_made_assets() -> tuple[MotionAsset, ...]:
    """One entry per movement, as the library lists them. They are offers, not files: the locator is empty."""

    return tuple(
        MotionAsset(
            asset_id=f"{ID_PREFIX}{movement_id}",
            display_name=movement.label,
            sha256=definition_digest(f"{ID_PREFIX}{movement_id}"),
            locator=AssetLocator(LOCATOR_MANAGED, "", 0, 0),
            source_category=SOURCE_STABLENEW_GENERATED,
            tags=(TAG,),
            duration_seconds=round(FRAMES / FPS, 3),
            fps=float(FPS),
            frame_count=FRAMES,
            subject_kind=SUBJECT_HUMAN,
            subject_count=1,
            framing=FRAMING_FULL_BODY,
            camera_movement="static",
            viewpoint="front",
            review_status=REVIEW_REVIEWED,
            provenance_notes="Drawn by the app when a job needs it, at that job's size and length.",
        )
        for movement_id, movement in MOVEMENTS.items()
    )


def engine_refusal(spec: Any) -> str:
    """Why the engine ``spec`` cannot follow a stick figure; empty when it can.

    Only an engine that sees the driver's frames as they are has followed one. A graph that first looks for a person, or
    keeps only edges, would be given a drawing it was never checked with."""

    contract = conditioning_contract(spec)
    name = str(getattr(spec, "display_name", "") or "This engine")
    if contract is None:
        return f"{name} does not follow a driving video."
    if contract.mechanism == MECH_RGB_VAE:
        return ""
    return (
        f"{name} does not take a stick figure as it is: it works from edges or from a person it finds in the video. "
        "Choose Wan Animate-2 for a ready-made movement."
    )


def drawing_for_job(
    record: Mapping[str, Any], orientation: str, seconds: float | None
) -> tuple[tuple[int, int], int]:
    """The size and frames the job needs: the engine's working size for the picture, and the legal length."""

    readiness = record.get("motion_readiness") or {}
    size = working_cover(readiness.get("source_preparation"), orientation) or BASE_SIZE
    policy = length_policy(record.get("frame_count"))
    if policy is None:
        return size, FRAMES
    plan = plan_driver_clip(seconds, policy, FRAMES / FPS)
    return size, max(2, min(FRAMES, round(plan.frames * FPS / policy.fps)))


def _poses(asset_id: str, size: Sequence[int], frames: int) -> list[list[list[float]]]:
    """The whole movement within ``frames``: at its own speed when it fits, quicker when the clip is shorter."""

    movement = _movement(asset_id)
    return movement_keypoints(
        movement, size, frames, speed=max(1.0, last_key(movement) / (frames - 1))
    )


def draw(asset_id: str, destination: Path, size: Sequence[int], frames: int = FRAMES) -> None:
    """Write the movement as a new video file (CPU)."""

    from src.pipeline.video import resolve_ffmpeg_executable

    ffmpeg = resolve_ffmpeg_executable()
    if ffmpeg is None:
        raise ReadyMadeRefused("FFmpeg is not available, so the movement could not be drawn.")
    try:
        write_clip(
            _poses(asset_id, size, frames),
            size,
            destination,
            ffmpeg=ffmpeg,
            clip_id=asset_id,
            label=_movement(asset_id).label,
            source="keyframes",
        )
    except (SkeletonClipError, OSError) as error:
        raise ReadyMadeRefused(f"The movement could not be drawn: {error}") from error


def _kept(store: MotionLibraryStore, digest: str) -> MotionAsset | None:
    for asset in store.assets():
        made = asset.derivation
        if made is None or made.source_type != SOURCE_TYPE or made.plan_digest != digest:
            continue
        try:
            if quick_check(asset, store.asset_path(asset)).state == FILE_UNVERIFIED:
                return asset
        except (LibraryError, OSError):
            continue
    return None


def _restore(store: MotionLibraryStore, asset_id: str, drawn: Path) -> None:
    """Put the library's own copy back when its entry was still there but the file was gone or changed."""

    asset = store.require(asset_id)
    if quick_check(asset, store.asset_path(asset)).state == FILE_UNVERIFIED:
        return
    try:
        name, size, mtime_ns = store.copy_into_managed(
            drawn, expected_sha256=asset.sha256, suffix=drawn.suffix
        )
        store.relink(asset_id, AssetLocator(LOCATOR_MANAGED, name, size, mtime_ns))
    except (LibraryError, OSError) as error:
        raise ReadyMadeRefused(f"The movement could not be kept in the library: {error}") from error


def ensure_clip(
    store: MotionLibraryStore,
    asset_id: str,
    size: Sequence[int],
    frames: int,
    cancel: threading.Event | None = None,
) -> MotionAsset:
    """The library clip of this movement at this size and length, drawn and added when the library has none."""

    digest = _drawing_digest(asset_id, size, frames)
    found = _kept(store, digest)
    if found is not None:
        return found
    label = _movement(asset_id).label
    with tempfile.TemporaryDirectory(prefix="stablenew-movement-") as folder:
        path = Path(folder) / f"{asset_id}_{size[0]}x{size[1]}_{frames}.mp4"
        draw(asset_id, path, size, frames)
        if cancel is not None and cancel.is_set():
            raise ReadyMadeRefused("Cancelled.")
        outcome = import_video(
            store,
            path,
            mode=LOCATOR_MANAGED,
            annotations={
                "display_name": f"{label} ({size[0]}x{size[1]}, {frames / FPS:.1f} s)",
                "source_category": SOURCE_STABLENEW_GENERATED,
                "tags": [TAG],
                "subject_kind": SUBJECT_HUMAN,
                "subject_count": 1,
                "framing": FRAMING_FULL_BODY,
                "camera_movement": "static",
                "viewpoint": "front",
                "review_status": REVIEW_REVIEWED,
            },
            derivation=DerivationRecord(
                source_sha256=definition_digest(asset_id),
                source_type=SOURCE_TYPE,
                source_name=asset_id,
                plan_digest=digest,
                profile=PROFILE,
            ),
            cancel=cancel,
        )
        if outcome.ok:
            _restore(store, outcome.asset_id, path)
    if cancel is not None and cancel.is_set():
        raise ReadyMadeRefused("Cancelled.")
    if not outcome.ok:
        raise ReadyMadeRefused(f"The movement could not be kept in the library: {outcome.reason}")
    return store.require(outcome.asset_id)


def ensure_for_job(
    store: MotionLibraryStore,
    asset_id: str,
    *,
    spec: Any,
    record: Mapping[str, Any],
    orientation: str,
    seconds: float | None,
    cancel: threading.Event | None = None,
) -> MotionAsset:
    """The one way a chosen ready-made movement becomes a driving clip, for the PC and the phone."""

    _movement(asset_id)
    reason = engine_refusal(spec)
    if reason:
        raise ReadyMadeRefused(reason)
    if not orientation:
        raise ReadyMadeRefused(
            "Choose the start picture first: the movement is drawn to its shape."
        )
    size, frames = drawing_for_job(record, orientation, seconds)
    return ensure_clip(store, asset_id, size, frames, cancel)


def drawn_people(asset: MotionAsset | None) -> Callable[[int], tuple[Any, ...]] | None:
    """The figure of a drawn clip, frame by frame, so nothing has to detect a person in a drawing; ``None`` for another
    clip, and for one whose movement is drawn differently by this version of the app."""

    made = None if asset is None else asset.derivation
    if asset is None or made is None or made.source_type != SOURCE_TYPE:
        return None
    if not is_ready_made(made.source_name) or not (
        asset.width and asset.height and asset.frame_count
    ):
        return None
    size, frames = (asset.width, asset.height), asset.frame_count
    if made.plan_digest != _drawing_digest(made.source_name, size, frames):
        return None
    poses = _poses(made.source_name, size, frames)
    return lambda frame: (pose_person(poses[min(max(frame, 0), frames - 1)]),)


__all__ = [
    "ID_PREFIX",
    "PREVIEW_SIZE",
    "SOURCE_TYPE",
    "TAG",
    "ReadyMadeRefused",
    "definition_digest",
    "draw",
    "drawing_for_job",
    "drawn_people",
    "engine_refusal",
    "ensure_clip",
    "ensure_for_job",
    "is_ready_made",
    "ready_made_assets",
]
