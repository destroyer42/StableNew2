"""JOIN-CAM-2: the sequence executor carries the camera of the cut so far into a motion-driven segment.

Most tests give the step a made-up measurement and a made-up picture change, so they need no OpenCV: the plan between the
two is the real one. The last tests move real (made-up) pictures. No GPU, runtime or network is used.
"""

from __future__ import annotations

import functools
import math
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

from src.controller.runtime_state import CancellationError
from src.video import join_camera as jc
from src.video import join_camera_step, sequence_plan
from src.video.join_camera_step import CAMERA_JOIN_FOLDER, CAMERA_JOIN_KEY, carry_camera
from src.video.sequence_assembly import convert_segment_frame_rate
from src.video.sequence_frames import SegmentArtifacts
from src.video.sequence_ledger import (
    BASIS_DECODED,
    STATE_COMPLETED,
    FileRecord,
    FinalFrame,
    LedgerSegment,
    SequenceLedger,
)
from src.video.sequence_plan import (
    FPS_CONVERSION_RIFE_X4_NEAREST,
    SegmentDriver,
    SegmentSpec,
    SequenceAssembly,
    SequencePlan,
    SequencePlanError,
)
from src.video.storyboard_cut import read_cut_manifest, write_cut_manifest
from tests.helpers.optional_deps import requires_cv2
from tests.video.test_pr_vid_seq_330_executor import (
    _decoder,
    _plan,
    _png,
    _resume_block,
    _segment,
)
from tests.video.test_pr_vid_story_380_executor import (
    SIZE,
    _ledger,
    _run,
    _v2_plan_with_lead_in,
    _v2_plan_without_lead_in,
)
from tests.video.test_vux9c_frame_rate_join import _fake_rife

FRAMES = 13


def _driven(tmp_path: Path, plan: SequencePlan, *, frames: int = FRAMES, **kw: Any) -> SequencePlan:
    """``plan`` with every segment following a driving clip and the switch on (unless ``kw`` says otherwise)."""

    clip = tmp_path / "walk.mp4"
    clip.write_bytes(b"walk")
    driver = SegmentDriver(str(clip), FileRecord.of(clip).sha256, 0, frames)
    changes = {"driver": driver, "frame_count": frames, "camera_join": True, **kw}
    return replace(plan, segments=tuple(replace(item, **changes) for item in plan.segments))


def _take(tmp_path: Path, segments: int = 1, **kw: Any) -> SequencePlan:
    plan = _driven(tmp_path, _v2_plan_with_lead_in(tmp_path, k=6, segments=segments)[0], **kw)
    assert plan.validate() == []
    return plan


def _movement(pan: float = 0.0, *, size: tuple[int, int] = SIZE, **read: float) -> jc.Movement:
    found = {"fitted": 1.0, "agreement": 1.0, "spread": 0.0} | read
    return jc.Movement(
        pan=pan, tilt=0.0, zoom=0.0, roll=0.0, width=size[0], height=size[1], **found
    )


class Camera:
    """The measurement and the picture change, made up: the camera pans before the join and stands still after it."""

    def __init__(self, before: jc.Movement | None, after: jc.Movement | None) -> None:
        self.movements = (before, after)
        self.seen: list[tuple[list[np.ndarray], float, list[np.ndarray], float]] = []

    def measure(self, parent: Any, parent_fps: float, clip: Any, clip_fps: float) -> Any:
        self.seen.append((list(parent), parent_fps, list(clip), clip_fps))
        return self.movements

    def apply(self, frames: Sequence[np.ndarray], plan: dict[str, Any]) -> list[np.ndarray]:
        assert plan["action"] == jc.CARRY_ON
        return [frames[0], *(255 - frame for frame in frames[1:])]


@pytest.fixture
def camera(monkeypatch: pytest.MonkeyPatch) -> Camera:
    made_up = Camera(_movement(4.0), _movement())
    monkeypatch.setattr(join_camera_step, "measure_join", made_up.measure)
    monkeypatch.setattr(join_camera_step, "apply_treatment", made_up.apply)
    return made_up


def _execute(base: Path, plan: SequencePlan, **kw: Any) -> tuple[Any, SequenceLedger]:
    """A run whose engine leaves only its video, as the motion engine does."""

    count = plan.segments[0].frame_count
    calls, _outcome = _run(
        base, plan, mode="decoded", decode_clip=_decoder(base / "run", count), **kw
    )
    return calls, _ledger(base)


def _pixels(record: FileRecord | Path) -> np.ndarray:
    with Image.open(getattr(record, "path", record)) as image:
        return np.asarray(image.convert("RGB")).copy()


def _originals(base: Path, index: int) -> list[Path]:
    return sorted((base / "run" / "sequence" / "decoded" / f"seg_{index:02d}").iterdir())


def _untouched(base: Path, segment: LedgerSegment) -> bool:
    """The segment's frames and final frame are the decoded ones, and the step left no file."""

    originals = [FileRecord.of(path).sha256 for path in _originals(base, segment.index)]
    folder = base / "run" / "sequence" / CAMERA_JOIN_FOLDER / f"seg_{segment.index:02d}"
    return (
        [record.sha256 for record in segment.frames] == originals
        and segment.final_frame.file.sha256 == originals[-1]
        and FileRecord.of(segment.final_frame.file.path) == segment.final_frame.file
        and "camera_join" not in segment.final_frame.detail
        and not folder.exists()
    )


# ------------------------------------------------------------------------------------------ the treated frames


def test_the_first_segment_of_a_take_carries_on_the_camera_of_the_cut_before_it(
    tmp_path: Path, camera: Camera
) -> None:
    plan = _take(tmp_path)
    calls, ledger = _execute(tmp_path, plan)

    # Measured: the cut up to the hand-off frame, and the new frames after the repeated one, each at its own rate.
    ((parent, parent_fps, clip, clip_fps),) = camera.seen
    assert (len(parent), parent_fps, len(clip), clip_fps) == (6, 24, FRAMES - 1, 24)
    assert (parent[-1][:, :, ::-1] == _pixels(Path(plan.source["path"]))).all()

    (segment,) = ledger.segments
    originals = _originals(tmp_path, 0)
    before, shown = [_pixels(path) for path in originals], [_pixels(r) for r in segment.frames]
    assert len(shown) == FRAMES
    # The repeated hand-off frame and the first kept frame are the engine's own files.
    assert [Path(record.path) for record in segment.frames[:2]] == originals[:2]
    assert all((after == 255 - old).all() for old, after in zip(before[2:], shown[2:], strict=True))
    assert len({Path(record.path).name for record in segment.frames}) == FRAMES

    # The final frame, the cut manifest and the movie all hold the treated frames.
    final = segment.final_frame
    assert final.file.sha256 == segment.frames[-1].sha256 == FileRecord.of(final.file.path).sha256
    assert final.basis == BASIS_DECODED and final.detail["camera_join"] == jc.CARRY_ON
    assert final.detail["before_camera_join"]["source"] == str(originals[-1])
    cut = read_cut_manifest(ledger.cut_manifest["path"])
    assert [frame.sha256 for frame in cut.frames[6:]] == [r.sha256 for r in segment.frames[1:]]
    assert [str(path) for path in calls.assembled_frames[6:]] == [f.path for f in cut.frames[6:]]
    assert segment.clip is not None and Path(segment.clip.path).read_bytes() == b"clip-0"

    recorded = segment.processing[CAMERA_JOIN_KEY]
    assert recorded["schema"] == jc.PLAN_SCHEMA and recorded["action"] == jc.CARRY_ON
    assert recorded["before"]["pan"] == 4.0 and recorded["jump_left"] < recorded["jump"]
    assert segment.processing["frame_count_matches_plan"] is True


def test_a_later_segment_follows_the_treated_frames_of_the_one_before(
    tmp_path: Path, camera: Camera
) -> None:
    calls, ledger = _execute(tmp_path, _take(tmp_path, 2))

    first, second = ledger.segments
    parent = camera.seen[1][0]
    assert (
        len(parent) == FRAMES - 1
    )  # half a second at 24 fps is 13 frames; the repeated one is not in the cut
    assert (parent[-1][:, :, ::-1] == _pixels(first.frames[-1])).all()
    assert calls.segments.input_hashes[1] == first.frames[-1].sha256
    assert second.processing[CAMERA_JOIN_KEY]["action"] == jc.CARRY_ON


def test_a_lowered_frame_rate_is_converted_after_the_treatment_and_keeps_its_last_frame(
    tmp_path: Path, camera: Camera
) -> None:
    take = _take(tmp_path, frames=25)
    parent = read_cut_manifest(take.storyboard.lead_in.manifest_path)
    slow = write_cut_manifest(tmp_path / "slow.json", replace(parent, fps=16))
    lead_in = replace(take.storyboard.lead_in, manifest_path=slow.path, manifest_sha256=slow.sha256)
    plan = replace(
        take,
        fps=16,
        segments=(replace(take.segments[0], fps=24),),
        assembly=SequenceAssembly(fps_conversion=FPS_CONVERSION_RIFE_X4_NEAREST),
        storyboard=replace(take.storyboard, lead_in=lead_in),
    )
    calls: list[dict[str, Any]] = []
    _seen, ledger = _execute(
        tmp_path,
        plan,
        convert_rate=functools.partial(
            convert_segment_frame_rate,
            interpolate_frames=_fake_rife(calls),
            find_rife=lambda _path: "rife-ncnn-vulkan.exe",
        ),
    )

    assert [(rate, clip_rate) for _p, rate, _c, clip_rate in camera.seen] == [(16, 24)]
    assert len(camera.seen[0][2]) == 13  # no more of the clip is read than the measurement looks at
    (segment,) = ledger.segments
    assert len(segment.frames) == 25 and [call["source_fps"] for call in calls] == [24]
    cut = read_cut_manifest(ledger.cut_manifest["path"])
    assert cut.fps == 16 and len(cut.frames) == 6 + 16
    assert cut.frames[-1].sha256 == segment.frames[-1].sha256 == segment.final_frame.file.sha256
    assert (_pixels(segment.frames[-1]) == 255 - _pixels(_originals(tmp_path, 0)[-1])).all()


# ------------------------------------------------------------------------------------------ left alone, and why


@pytest.mark.parametrize(
    ("movements", "action"),
    [
        ((_movement(4.0), _movement(4.0)), jc.NOT_NEEDED),
        ((None, _movement()), jc.CANNOT_TELL),
        ((_movement(4.0, agreement=0.0), _movement()), jc.CANNOT_TELL),
        ((_movement(400.0), _movement()), jc.CANNOT_CARRY),
    ],
)
def test_a_join_that_is_left_alone_says_why(
    tmp_path: Path, camera: Camera, movements: Any, action: str
) -> None:
    camera.movements = movements
    _calls, ledger = _execute(tmp_path, _take(tmp_path))

    (segment,) = ledger.segments
    recorded = segment.processing[CAMERA_JOIN_KEY]
    assert recorded["action"] == action and recorded["reason"]
    assert _untouched(tmp_path, segment)


def _raise(error: BaseException) -> Any:
    def broken(*_args: Any, **_kw: Any) -> Any:
        raise error

    return broken


class _FullDisk:
    """A picture that can be written once; the engine's own frames are not made from arrays."""

    def save(self, target: Path, **_kw: Any) -> None:
        if list(target.parent.iterdir()):
            raise OSError("the disk is full")
        target.write_bytes(b"half a picture")


@pytest.mark.parametrize(
    ("where", "broken", "reason"),
    [
        ("measure_join", _raise(ImportError("No module named 'cv2'")), "No module named 'cv2'"),
        ("measure_join", lambda *_a: (_movement(math.nan), _movement()), "ValueError"),
        ("_read", _raise(OSError("image file is truncated")), "image file is truncated"),
        ("apply_treatment", _raise(ValueError("not the size")), "not the size"),
        ("apply_treatment", lambda frames, _plan: frames[1:], "ValueError"),
        ("_final_frame", _raise(PermissionError("in use")), "in use"),
        ("Image.fromarray", lambda _array: _FullDisk(), "the disk is full"),
    ],
)
def test_the_clip_is_kept_as_it_was_when_the_step_fails(
    tmp_path: Path,
    camera: Camera,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    where: str,
    broken: Any,
    reason: str,
) -> None:
    monkeypatch.setattr(f"{join_camera_step.__name__}.{where}", broken)
    _calls, ledger = _execute(tmp_path, _take(tmp_path))

    assert ledger.state == STATE_COMPLETED
    (segment,) = ledger.segments
    recorded = segment.processing[CAMERA_JOIN_KEY]
    assert recorded["action"] == join_camera_step.FAILED and reason in recorded["reason"]
    assert _untouched(tmp_path, segment)
    assert "was not carried on" in caplog.text


# ------------------------------------------------------------------------------------------ stop, resume, replay


@pytest.mark.parametrize("stop", [KeyboardInterrupt(), SystemExit()])
def test_a_stop_in_the_middle_leaves_nothing_behind(
    tmp_path: Path, camera: Camera, monkeypatch: pytest.MonkeyPatch, stop: BaseException
) -> None:
    final_frame = join_camera_step._final_frame

    def stopped(*args: Any) -> Any:
        final_frame(*args)  # every frame is written and the final frame replaced
        raise stop

    monkeypatch.setattr(join_camera_step, "_final_frame", stopped)
    with pytest.raises(type(stop)):
        _execute(tmp_path, _take(tmp_path))

    run = tmp_path / "run" / "sequence"
    assert not [path for path in run.rglob("*") if path.is_file()]
    assert _ledger(tmp_path).segments == []


def test_the_frames_of_a_killed_attempt_are_cleared_first(tmp_path: Path, camera: Camera) -> None:
    stale = tmp_path / "run" / "sequence" / CAMERA_JOIN_FOLDER / "seg_00" / "d_999999.png"
    _png(stale, 1)
    _calls, ledger = _execute(tmp_path, _take(tmp_path))
    assert not stale.exists()
    assert ledger.segments[0].processing[CAMERA_JOIN_KEY]["action"] == jc.CARRY_ON


def test_a_cancel_after_a_segment_keeps_its_treated_frames(tmp_path: Path, camera: Camera) -> None:
    with pytest.raises(CancellationError):
        _execute(tmp_path, _take(tmp_path), cancel_in_assembly=True)
    (segment,) = _ledger(tmp_path).segments
    assert segment.final_frame.detail["camera_join"] == jc.CARRY_ON


def test_a_resume_keeps_the_treated_prefix_and_measures_against_it(
    tmp_path: Path, camera: Camera
) -> None:
    plan = _take(tmp_path, 2)
    with pytest.raises(RuntimeError, match="segment failed"):
        _execute(tmp_path / "parent", plan, fail_on=1)
    ledger_path = tmp_path / "parent" / "run" / "sequence_state.json"
    parent = _ledger(tmp_path / "parent").segments[0]

    block = _resume_block(plan, ledger_path, FileRecord.of(ledger_path).sha256, start=1)
    calls, ledger = _execute(tmp_path / "child", plan, resume=block)

    kept, added = ledger.segments
    assert [item.sha256 for item in kept.frames] == [item.sha256 for item in parent.frames]
    assert kept.processing[CAMERA_JOIN_KEY] == parent.processing[CAMERA_JOIN_KEY]
    assert calls.segments.input_hashes == [parent.frames[-1].sha256]
    assert (camera.seen[-1][0][-1][:, :, ::-1] == _pixels(parent.frames[-1])).all()
    assert added.processing[CAMERA_JOIN_KEY]["action"] == jc.CARRY_ON


def test_a_replay_treats_again_with_the_same_result(tmp_path: Path, camera: Camera) -> None:
    plan = _take(tmp_path, 2)
    ledgers = [_execute(tmp_path / name, plan)[1] for name in ("first", "again")]
    hashes = [[[r.sha256 for r in item.frames] for item in ledger.segments] for ledger in ledgers]
    assert hashes[0] == hashes[1]


# ------------------------------------------------------------------------------------------ the switch


def test_a_plan_without_the_switch_is_read_hashed_and_run_as_before(
    tmp_path: Path, camera: Camera
) -> None:
    plan = _take(tmp_path, camera_join=False)
    assert "camera_join" not in plan.segments[0].to_dict()
    _calls, ledger = _execute(tmp_path, plan)
    assert camera.seen == [] and CAMERA_JOIN_KEY not in ledger.segments[0].processing
    assert _untouched(tmp_path, ledger.segments[0])


def test_the_switch_is_part_of_the_plan_and_an_older_build_refuses_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _take(tmp_path)
    stored = plan.to_dict()
    assert stored["segments"][0]["camera_join"] is True
    assert SequencePlan.from_dict(stored) == plan
    assert plan.plan_sha256() != _take(tmp_path, camera_join=False).plan_sha256()

    older = sequence_plan.SEGMENT_KEYS - {"camera_join"}
    monkeypatch.setattr(sequence_plan, "SEGMENT_KEYS", older)
    with pytest.raises(SequencePlanError, match="camera_join"):
        SequencePlan.from_dict(stored)


@pytest.mark.parametrize("value", [1, "true", "false", None])
def test_the_switch_is_never_guessed_at(value: Any) -> None:
    with pytest.raises(SequencePlanError, match="camera_join must be true or false"):
        SegmentSpec.from_dict({**_segment(0).to_dict(), "camera_join": value})


def test_only_a_motion_driven_take_with_frames_before_it_has_the_switch(tmp_path: Path) -> None:
    refusal = "only a motion-driven Storyboard take that follows earlier frames"
    words = _v2_plan_with_lead_in(tmp_path, k=6, segments=1)[0]
    plans = {
        "prompt-driven": replace(words, segments=(replace(words.segments[0], camera_join=True),)),
        "two-shot and whole-driver": _driven(tmp_path, _plan(2)),  # their plans have no Storyboard
        "after a still": _driven(tmp_path, _v2_plan_without_lead_in(tmp_path, segments=1)),
    }
    for name, plan in plans.items():
        assert any(refusal in error for error in plan.validate()), name


# ------------------------------------------------------------------------------------------ real pictures


def _scene(count: int, size: tuple[int, int], fps: float, *, start: float, pan: float) -> list[Any]:
    """RGB frames of a smooth made-up background, the camera having panned ``start`` pixels and going on at ``pan``."""

    import cv2

    width, height = size
    noise = np.random.default_rng(1).integers(0, 256, (height // 4, width // 2, 3), np.uint8)
    world = cv2.resize(noise, (width * 2, height), interpolation=cv2.INTER_CUBIC)
    moves = [start + pan * index / fps for index in range(count)]
    return [
        cv2.warpAffine(world, np.array([[1.0, 0.0, at - width / 2], [0.0, 1.0, 0.0]]), size)
        for at in moves
    ]


@requires_cv2
@pytest.mark.parametrize(
    ("size", "cut_fps", "fps"), [((832, 480), 16, 24), ((624, 624), 24, 24), ((480, 832), 24, 16)]
)
def test_a_real_movement_runs_on_at_any_size_and_rate(
    tmp_path: Path, size: tuple[int, int], cut_fps: int, fps: int
) -> None:
    pan = 40.0

    def saved(name: str, frames: list[np.ndarray]) -> tuple[Path, ...]:
        paths = [tmp_path / name / f"d_{number:06d}.png" for number in range(len(frames))]
        paths[0].parent.mkdir()
        for path, frame in zip(paths, frames, strict=True):
            Image.fromarray(frame).save(path)
        return tuple(paths)

    cut = saved("cut", _scene(cut_fps + 1, size, cut_fps, start=0.0, pan=pan))
    clip = saved("clip", _scene(fps + 2, size, fps, start=pan, pan=0.0))

    def carried(name: str) -> SegmentArtifacts:
        anchor = tmp_path / name / "anchors" / "seg_00_last.png"
        anchor.parent.mkdir(parents=True)
        anchor.write_bytes(clip[-1].read_bytes())
        return carry_camera(
            SegmentArtifacts(
                frames=clip,
                final_frame=FinalFrame(FileRecord.of(anchor), BASIS_DECODED),
                clip=None,
                processing={},
                manifest=None,
            ),
            cut_frames=cut,
            cut_fps=cut_fps,
            fps=fps,
            overlap_frames=1,
            segment_index=0,
            run_dir=tmp_path / name,
        )

    first, again = carried("one"), carried("two")
    plan = first.processing[CAMERA_JOIN_KEY]
    assert plan["action"] == jc.CARRY_ON, plan["reason"]
    assert plan["before"]["pan"] == pytest.approx(pan, abs=1.5)
    assert plan["after"]["pan"] == pytest.approx(0.0, abs=1.5)
    assert first.frames[:2] == clip[:2]
    with Image.open(first.frames[-1]) as image:
        assert image.size == size
    # The treated pictures themselves move on from the join in the same direction.
    moved = jc.measure([_pixels(path)[:, :, ::-1] for path in first.frames[1:6]], fps)
    assert moved is not None and moved.pan > pan / 4
    assert again.processing == first.processing
    assert [path.read_bytes() for path in again.frames] == [p.read_bytes() for p in first.frames]
