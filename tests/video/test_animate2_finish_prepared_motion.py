"""ANIMATE2-FINISH: a movement prepared for an Animate-2 version also serves the copy of it that saves frames.

A finishing pass moves the job to that copy when it is built, so the record names the version the form named and the
job names the copy (or the other way round, when the finishing choice is taken off again)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.video.motion_alignment import AlignmentIntent
from src.video.motion_source_preparation import prepare_for_form
from src.video.workflow_catalog_animate2_frames import FRAMES_VARIANTS
from src.video.workflow_catalog_wan_animate2 import WAN_ANIMATE2_DRIVE_ID
from tests.video.test_animate2_frames_out import PASSES, REGISTRY, installed  # noqa: F401
from tests.video.test_pr_vid_motion_210_preparation import FFMPEG, _run, needs_ffmpeg
from tests.video.test_pr_vid_motion_420_admission import (
    _aligned,
    _form,
    _source,
    _stack,
    _submit,
    moving_square_clip,
)
from tests.video.test_vid_finish_njr import _queue, _stage

FRAMES = 41
PAIRS = [(base[1], copy[1]) for base, copy in FRAMES_VARIANTS.items()]


def _movement(tmp_path: Path, version: str) -> tuple[Path, dict[str, Any]]:
    """A real driving clip and the record the desktop keeps after Prepare on ``version``."""

    clip = tmp_path / "movement.mp4"
    _run(
        FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=64x96:rate=24",
        "-frames:v", 48, "-pix_fmt", "yuv420p", "-c:v", "libx264", clip,
    )  # fmt: skip
    outcome = prepare_for_form(
        REGISTRY.get_offerable(WAN_ANIMATE2_DRIVE_ID, version),
        {"pose_video_path": str(clip), "frame_count": FRAMES},
        {},
        output_root=tmp_path / "out",
    )
    assert outcome.record is not None, outcome.message
    return clip, outcome.record


def _queued(
    tmp_path: Path, version: str, clip: Path, record: Any, **choices: Any
) -> dict[str, Any]:
    njr = _queue(
        tmp_path,
        workflow_id=WAN_ANIMATE2_DRIVE_ID,
        workflow_version=version,
        frame_count=FRAMES,
        pose_video_path=str(clip),
        prepared_motion_source=record,
        **choices,
    )
    return _stage(njr)


@needs_ffmpeg
@pytest.mark.parametrize(("base", "copy"), PAIRS)
def test_a_finishing_pass_takes_the_movement_prepared_for_the_base_version(
    tmp_path: Path, base: str, copy: str
) -> None:
    clip, record = _movement(tmp_path, base)
    stage = _queued(tmp_path, base, clip, record, **PASSES["seedvr2"])
    assert stage["workflow_version"] == copy
    assert stage["pose_video_sha256"] == record["derived"]["sha256"]


@needs_ffmpeg
def test_a_movement_prepared_with_the_pass_chosen_still_serves_once_it_is_taken_off(
    tmp_path: Path,
) -> None:
    base, copy = PAIRS[0]
    clip, record = _movement(tmp_path, copy)
    stage = _queued(tmp_path, base, clip, record)
    assert stage["workflow_version"] == base
    assert stage["pose_video_sha256"] == record["derived"]["sha256"]


@needs_ffmpeg
def test_a_movement_prepared_for_another_version_is_still_refused(tmp_path: Path) -> None:
    clip, record = _movement(tmp_path, "1.6.0")
    with pytest.raises(Exception, match=r"prepared for workflow version '1\.6\.0'.*'1\.9\.0'"):
        _queued(tmp_path, "1.7.0", clip, record, **PASSES["seedvr2"])


@needs_ffmpeg
def test_a_finishing_pass_takes_a_lined_up_movement_too(tmp_path: Path) -> None:
    controller, service = _stack(tmp_path)
    clip, source = moving_square_clip(tmp_path), _source(tmp_path)
    base = {"workflow_version": "1.6.0"}
    record = _aligned(controller, _form(clip, source, **base), AlignmentIntent(), tmp_path)
    njr = _submit(
        controller, service, source, _form(clip, source, record, **base, **PASSES["seedvr2"])
    )
    stage = _stage(njr)
    assert stage["workflow_version"] == "1.8.0"
    assert stage["pose_video_sha256"] == record["derived"]["sha256"]
