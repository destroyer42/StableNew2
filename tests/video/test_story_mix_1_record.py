"""STORY-MIX-1: what a motion-driven take records, the lengths it may have, and which picture is the original.

Plain files and the Storyboard job fakes; no FFmpeg, Comfy or GPU.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.video.sequence_ledger import sha256_of
from src.video.sequence_plan import SequencePlanError
from src.video.storyboard_motion import (
    MotionTake,
    MotionTakeError,
    check_driving_clip,
    default_length_on_cut,
    frames_on_cut,
    length_refusal,
    lengths_on_cut,
    prepare_driver_window,
)
from src.video.storyboard_original import (
    IMPORTED,
    USED_COPY,
    OriginalPictureError,
    resolve_original_picture,
)
from src.video.storyboard_tree import StoryboardTree, StoryboardTreeError, Take, TreeRoot
from src.video.workflow_catalog_wan_animate2 import (
    WAN_ANIMATE2_CONTINUE_ID,
    WAN_ANIMATE2_CONTINUE_VERSION,
)
from tests.helpers.storyboard_380 import (
    REG,
    FakeRepository,
    a14b_settings,
    builder,
    frames_out_job,
    png,
    take_job,
)
from tests.video.test_vux9b_driven_segments import (
    _driven,
    _freeze,
    _freezer,
    _intent,
    driver_file,
    prepared_record,
)

MOTION = (WAN_ANIMATE2_CONTINUE_ID, WAN_ANIMATE2_CONTINUE_VERSION)
SPEC = REG.get(*MOTION)
PROMPT_TAKE = {
    "take_id": "a" * 32,
    "parent_id": "root",
    "handoff_index": 3,
    "mode": "parallel",
    "batch_id": "b" * 32,
    "chain_position": 0,
    "segment_index": 0,
    "prompt": "the person turns",
    "negative_prompt": "",
    "seed_intent": "random",
    "attempts": [],
    "replay_of": None,
    "mark": "none",
    "created_at": "2026-12-12T21:26:31+00:00",
}


def _motion(tmp_path: Path, **choices: Any) -> MotionTake:
    return MotionTake.for_clip(driver_file(tmp_path / "library" / "walk.mp4"), **choices)


# ------------------------------------------------------------------------------------------ the record


def test_a_prompt_take_writes_the_fields_it_always_wrote() -> None:
    take = Take.from_dict(PROMPT_TAKE)
    assert take.motion is None and take.to_dict() == PROMPT_TAKE
    assert list(take.to_dict()) == list(PROMPT_TAKE)  # the order is part of the file's bytes


def test_a_motion_take_round_trips_with_its_clip_window_engine_and_controls(tmp_path: Path) -> None:
    digest = sha256_of(driver_file(tmp_path / "library" / "walk.mp4"))
    motion = _motion(tmp_path, start=2.5, asset={"asset_id": "walk-1", "sha256": digest})
    take = replace(Take.from_dict(PROMPT_TAKE), motion=motion)
    stored = json.loads(json.dumps(take.to_dict()))

    assert set(stored) - set(PROMPT_TAKE) == {"motion"}
    assert stored["motion"] == {
        "workflow_id": MOTION[0],
        "workflow_version": MOTION[1],
        "frame_count": 121,
        "driver": {
            "path": motion.driver_path,
            "sha256": digest,
            "asset": {"asset_id": "walk-1", "sha256": digest},
            "start": 2.5,
            "end": round(2.5 + 121 / 24, 6),
        },
        "operator_controls": {
            "pose_strength": 1.0,
            "pose_start_percent": 0.0,
            "pose_end_percent": 1.0,
            "reference_image_strength": 1.0,
        },
    }
    assert Take.from_dict(stored) == take


@pytest.mark.parametrize(
    "change",
    [
        {"extra": 1},
        {"frame_count": "121"},
        {"frame_count": 41},  # no longer the recorded window
        {"operator_controls": [1]},
        {"workflow_id": ""},
        {"driver": {"path": "x"}},
    ],
)
def test_a_malformed_motion_block_leaves_the_file_untouched(
    tmp_path: Path, change: dict[str, Any]
) -> None:
    stored = {**PROMPT_TAKE, "motion": {**_motion(tmp_path).to_dict(), **change}}
    with pytest.raises(StoryboardTreeError, match="File left untouched"):
        Take.from_dict(stored)
    with pytest.raises(StoryboardTreeError, match="File left untouched"):
        Take.from_dict({**PROMPT_TAKE, "motion": None})


def test_a_library_identity_must_be_the_clips_own(tmp_path: Path) -> None:
    stored = _motion(tmp_path).to_dict()
    stored["driver"]["asset"] = {"asset_id": "walk-1", "sha256": "0" * 64}
    with pytest.raises(MotionTakeError, match="not the driving clip's"):
        MotionTake.from_dict(stored)


# ------------------------------------------------------------------------------------------ lengths


def test_the_tested_length_lands_on_a_16_fps_cut() -> None:
    assert frames_on_cut(121, 24, 16) == 81
    assert frames_on_cut(117, 24, 16) is None
    assert frames_on_cut(81, 16, 24) == 121  # a prompt take on a driven root
    assert frames_on_cut(117, 24, 24) == 117
    assert lengths_on_cut(SPEC, 16) == (25, 37, 49, 61, 73, 85, 97, 109, 121)
    assert default_length_on_cut(SPEC, 16) == 49
    assert length_refusal(SPEC, 121, 16) == ""
    assert length_refusal(SPEC, 41, 16) == (
        "41 frames at 24 fps do not land on a 16 fps cut. The nearest lengths that do are 37 and 49."
    )
    assert length_refusal(SPEC, 17, 16).endswith("The nearest length that does is 25.")


# ------------------------------------------------------------------------------------------ the driving clip


def _prepared(tmp_path: Path, *, held: int = 0, ok: bool = True) -> Any:
    def prepare(spec: Any, form: Any, request: Any, root: Any, cancel: Any = None) -> Any:
        record = prepared_record(
            tmp_path, Path(form["pose_video_path"]), int(form["frame_count"]), workflow=MOTION
        )
        record["plan"]["held_frames"] = held
        return SimpleNamespace(prepared=ok, record=record if ok else None, message="Too short.")

    return prepare


def test_a_clip_too_short_for_the_length_is_refused_not_held(tmp_path: Path) -> None:
    picture = png(tmp_path / "frame.png", (832, 480))
    motion = _motion(tmp_path, start=1.0)
    ask = {"picture": picture, "output_root": tmp_path}
    block = prepare_driver_window(SPEC, motion, prepare=_prepared(tmp_path), **ask)
    assert (block["window_start"], block["window_end"]) == (0, 121)
    assert block["operator_controls"] == dict(motion.operator_controls)
    with pytest.raises(
        MotionTakeError,
        match=r"The driving clip gives 91 frames from 1 s; this length needs 121\.",
    ):
        prepare_driver_window(SPEC, motion, prepare=_prepared(tmp_path, held=30), **ask)
    with pytest.raises(MotionTakeError, match=r"Too short\. Nothing was queued\."):
        prepare_driver_window(SPEC, motion, prepare=_prepared(tmp_path, ok=False), **ask)


def test_a_clip_never_chosen_is_named_by_its_shot(tmp_path: Path) -> None:
    with pytest.raises(MotionTakeError, match="Shot 3 follows a driving clip, and none was chosen"):
        check_driving_clip(replace(_motion(tmp_path), driver_path=""), 3)


# ------------------------------------------------------------------------------------------ position 0


def test_the_continuation_engine_still_starts_nothing_but_a_storyboard_take() -> None:
    """Every other position-0 use stays refused: there is no exact carried frame to continue from."""

    shot = {**_driven(25), "workflow_id": MOTION[0], "workflow_version": MOTION[1]}
    with pytest.raises(SequencePlanError, match="cannot be the first segment of a sequence"):
        _freeze(_intent(shot, shot), base_workflow=MOTION, registry=REG, freeze_driver=_freezer([]))


# ------------------------------------------------------------------------------------------ the original picture


def _clip_root(job_id: str, **changes: Any) -> TreeRoot:
    return TreeRoot(
        **{
            "kind": "clip",
            "job_id": job_id,
            "image_path": "",
            "image_sha256": "",
            "manifest_path": "cut.json",
            "manifest_sha256": "0" * 64,
            "settings": (),
            "fps": 16,
            "width": 832,
            "height": 480,
            "smoothing_text": "",
            **changes,
        }
    )


def _no_tree(_storyboard_id: str) -> StoryboardTree:
    raise StoryboardTreeError("not read in this test")


def test_the_original_of_a_clip_root_is_the_picture_its_job_was_made_from(tmp_path: Path) -> None:
    repo, job_id, frames = frames_out_job(tmp_path, count=17)
    root = _clip_root(job_id)
    source = tmp_path / "sources" / "source.png"
    found = resolve_original_picture(root, repo, _no_tree)
    assert (Path(found.path), found.sha256, found.note) == (source, sha256_of(source), "")
    assert found.sha256 not in {sha256_of(frame) for frame in frames}

    source.write_bytes(b"another picture")  # the job's own copy stands in, and the note says so
    copy = resolve_original_picture(root, repo, _no_tree)
    njr = repo.jobs[job_id]._normalized_record
    assert njr is not None
    assert copy.note == USED_COPY and Path(copy.path) == Path(njr.input_image_paths[0])
    Path(copy.path).unlink()
    with pytest.raises(OriginalPictureError, match="missing or was changed: .*source.png"):
        resolve_original_picture(root, repo, _no_tree)


def test_an_image_root_is_the_original_itself(tmp_path: Path) -> None:
    still = png(tmp_path / "still.png")
    root = _clip_root("", kind="image", image_path=str(still), image_sha256=sha256_of(still))
    found = resolve_original_picture(root, FakeRepository(), _no_tree)
    assert (Path(found.path).name, found.sha256) == ("still.png", sha256_of(still))


def test_a_clip_made_from_a_kept_frame_leads_back_to_the_clip_before(tmp_path: Path) -> None:
    """A clip continued outside a Storyboard started from the last frame of an earlier one, kept by that job's name."""

    repo, first, frames = frames_out_job(tmp_path, count=17)
    kept = tmp_path / "continue_frames" / first / "last_frame.png"
    kept.parent.mkdir(parents=True)
    kept.write_bytes(frames[-1].read_bytes())
    njr_builder, form = builder(tmp_path), dict(a14b_settings(frame_count=17))
    njr = njr_builder.build_job(form, njr_builder.freeze_inputs(str(kept), form)).njr
    second = repo.add(njr, result={"success": True, "metadata": {}})
    root = _clip_root(second)

    found = resolve_original_picture(root, repo, _no_tree)
    assert Path(found.path) == tmp_path / "sources" / "source.png"

    del repo.jobs[first]
    with pytest.raises(OriginalPictureError, match="is gone"):
        resolve_original_picture(root, repo, _no_tree)


def test_a_take_from_a_still_leads_to_that_still(tmp_path: Path) -> None:
    repo, job_id, _frames = take_job(tmp_path)
    found = resolve_original_picture(_clip_root(job_id), repo, _no_tree)
    assert sha256_of(found.path) == found.sha256 and "sources" in Path(found.path).parts


def test_an_imported_video_has_no_original_and_says_so(tmp_path: Path) -> None:
    repo, job_id, _frames = frames_out_job(tmp_path, count=17)
    root = _clip_root("", origin="external")
    with pytest.raises(OriginalPictureError) as caught:
        resolve_original_picture(root, repo, _no_tree)
    assert str(caught.value) == IMPORTED
