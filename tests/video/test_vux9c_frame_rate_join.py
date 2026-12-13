"""VUX-9c: the frame-rate join and the seam blend -- the plan fields, admission, the join, the blend and assembly.

No GPU, runtime or network, and RIFE never runs: every join either has no RIFE (``find_rife`` returns ``None``) or a
fake interpolator that writes RIFE-shaped frames (``multiplier`` per source frame, output ``i`` at source time
``i / multiplier``).  Frames are small synthetic PNGs; the FFmpeg test encodes and probes a short clip.
"""

from __future__ import annotations

import functools
import hashlib
import json
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.controller.runtime_state import CancellationError, CancelToken
from src.pipeline.video import resolve_ffmpeg_executable
from src.video.sequence_assembly import (
    JOIN_NEAREST_FALLBACK,
    SOURCE_NATIVE,
    SOURCE_RIFE,
    SequenceAssemblyError,
    assemble_sequence_frames,
    blend_seam,
    convert_segment_frame_rate,
    frame_rate_join_sources,
)
from src.video.sequence_plan import (
    ANCHOR_CARRY,
    ANCHOR_PROVIDED,
    ANCHOR_SOURCE,
    FPS_CONVERSION_RIFE_X4_NEAREST,
    SEQUENCE_POLICY_VERSION_V2,
    STAGE_VIDEO_WORKFLOW,
    SegmentSpec,
    SequenceAssembly,
    SequencePlan,
    SequencePlanError,
    StoryboardPlanLink,
)
from src.video.svd_errors import SVDPostprocessError
from src.video.video_interpolation import InterpolatedFrames
from tests.video.test_pr_vid_seq_330_executor import Segments, _executor, _fake_assemble, _source
from tests.video.test_vux9b_driven_segments import (
    ANIMATE,
    CONTROLS,
    GOLDEN_DIGEST,
    TI2V,
    _freezer,
    _golden_plan,
    _Offerable,
)

A14B = ("wan22_i2v_a14b_4step_v1", "1.0.0")
needs_ffmpeg = pytest.mark.skipif(
    resolve_ffmpeg_executable() is None, reason="FFmpeg is not installed"
)
NO_RIFE = functools.partial(convert_segment_frame_rate, find_rife=lambda _path: None)


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _frames(folder: Path, count: int, *, size: tuple[int, int] = (16, 16)) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for n in range(count):
        path = folder / f"f_{n:05d}.png"
        Image.new("RGB", size, (n * 3 % 256, 255 - n * 3 % 256, n % 7 * 30)).save(path)
        paths.append(path)
    return paths


def _fake_rife(calls: list[dict[str, Any]]) -> Any:
    """RIFE's shape on disk: ``multiplier`` frames per source frame, output ``i`` at source time ``i / multiplier``."""

    def interpolate(
        *, frame_paths, out_dir, work_dir, source_fps, request, cancel_token=None
    ) -> InterpolatedFrames:
        calls.append(
            {"source_fps": source_fps, "multiplier": request.multiplier, "n": len(frame_paths)}
        )
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        m = int(request.multiplier)
        images = [Image.open(path).convert("RGB") for path in frame_paths]
        written = []
        for i in range(len(images) * m):
            low = min(i // m, len(images) - 1)
            high = min(low + 1, len(images) - 1)
            # A visibly "interpolated" frame (never byte-identical to a source frame).
            frame = Image.blend(images[low], images[high], (i % m) / m).point(lambda v: v ^ 1)
            written.append(out / f"frame_{i:06d}.png")
            frame.save(written[-1])
        return InterpolatedFrames(paths=written, multiplier=m, model="rife-v4.6")

    return interpolate


# ----------------------------------------------------------------------------- the plan fields


def _joined_plan(
    *, conversion: str = FPS_CONVERSION_RIFE_X4_NEAREST, **segment_zero: Any
) -> SequencePlan:
    """A14B (16 fps) then Animate-2 at the plan's 24 fps, both 81 frames."""

    zero: dict[str, Any] = {
        "index": 0,
        "seed": 1,
        "frame_count": 81,
        "anchor_policy": ANCHOR_SOURCE,
        "workflow_id": A14B[0],
        "workflow_version": A14B[1],
        "fps": 16,
    }
    zero.update(segment_zero)
    return SequencePlan(
        sequence_id="join",
        stage=STAGE_VIDEO_WORKFLOW,
        fps=24,
        segments=(
            SegmentSpec(**zero),
            SegmentSpec(
                index=1,
                seed=2,
                frame_count=81,
                anchor_policy=ANCHOR_CARRY,
                workflow_id=ANIMATE[0],
                workflow_version=ANIMATE[1],
                overlap_frames=1,
                seam_blend_frames=4,
            ),
        ),
        assembly=SequenceAssembly(fps_conversion=conversion),
    )


def test_a_plan_without_a_join_or_blend_keeps_its_digest_and_shape() -> None:
    plan = _golden_plan()
    data = plan.to_dict()

    assert plan.plan_sha256() == GOLDEN_DIGEST
    assert "fps_conversion" not in data["assembly"]
    assert all("fps" not in seg and "seam_blend_frames" not in seg for seg in data["segments"])
    assert SequencePlan.from_dict(data) == plan
    assert not plan.has_frame_rate_join and not plan.has_seam_blend
    assert plan.assembled_frames == 49 + 16


def test_a_joined_plan_freezes_its_rates_and_blend_into_the_digest_and_round_trips() -> None:
    plan = _joined_plan()
    data = plan.to_dict()

    assert plan.validate() == []
    assert data["assembly"]["fps_conversion"] == FPS_CONVERSION_RIFE_X4_NEAREST
    assert data["segments"][0]["fps"] == 16 and "fps" not in data["segments"][1]
    assert data["segments"][1]["seam_blend_frames"] == 4
    assert SequencePlan.from_dict(json.loads(json.dumps(data))) == plan
    assert [plan.output_frame_count(s) for s in plan.segments] == [121, 81]
    assert plan.assembled_frames == 121 + 80
    assert plan.total_frames == 162  # the generation budget counts native frames
    assert replace(plan, assembly=SequenceAssembly()).plan_sha256() != plan.plan_sha256()
    altered = {**data, "segments": [{**data["segments"][0], "fps": 12}, data["segments"][1]]}
    with pytest.raises(SequencePlanError, match="digest"):
        SequencePlan.from_dict(altered)


@pytest.mark.parametrize(
    "plan, needle",
    [
        (_joined_plan(conversion=""), "declares no frame-rate conversion"),
        (_joined_plan(fps=24), "differ from the plan's 24"),
        (_joined_plan(fps=5), "cannot raise to 24 fps"),
        (_joined_plan(fps=30), "never down"),
        (_joined_plan(frame_count=80), "does not fall on a 24 fps frame"),
        (
            replace(
                _joined_plan(),
                segments=(
                    replace(_joined_plan().segments[0], fps=None),
                    _joined_plan().segments[1],
                ),
            ),
            "every segment plays at 24 fps",
        ),
        (
            replace(
                _joined_plan(),
                assembly=SequenceAssembly(enabled=False, fps_conversion="rife_x4_nearest"),
            ),
            "must be assembled",
        ),
    ],
)
def test_a_join_the_plan_cannot_keep_exact_is_refused(plan: SequencePlan, needle: str) -> None:
    assert any(needle in error for error in plan.validate()), plan.validate()


def test_an_unknown_conversion_is_refused_when_the_plan_is_read() -> None:
    with pytest.raises(SequencePlanError, match="unknown frame-rate conversion"):
        SequenceAssembly.from_dict({"fps_conversion": "optical_flow"})


@pytest.mark.parametrize(
    "segment_one, needle",
    [
        ({"frame_count": 17, "seam_blend_frames": 16}, "below the 16 frames it keeps"),
        ({"seam_blend_frames": 25}, "must be 0-24"),
        ({"seam_blend_frames": -1}, "must not be negative"),
        (
            {
                "anchor_policy": ANCHOR_PROVIDED,
                "anchor_path": "C:/a.png",
                "anchor_sha256": "d" * 64,
            },
            "only a segment that carries",
        ),
    ],
)
def test_a_seam_blend_is_bounded(segment_one: dict[str, Any], needle: str) -> None:
    plan = _joined_plan()
    plan = replace(plan, segments=(plan.segments[0], replace(plan.segments[1], **segment_one)))
    assert any(needle in error for error in plan.validate()), plan.validate()


def test_segment_zero_never_blends_and_a_storyboard_take_is_joined_but_never_blended() -> None:
    plan = _joined_plan(seam_blend_frames=2)
    assert any("only a segment that carries" in e for e in plan.validate())
    take = replace(
        _joined_plan(),
        policy_version=SEQUENCE_POLICY_VERSION_V2,
        storyboard=StoryboardPlanLink("sb", "root", ("t0", "t1"), None),
    )
    assert any("starts on its exact hand-off frame" in e for e in take.validate())
    exact = replace(
        take, segments=(take.segments[0], replace(take.segments[1], seam_blend_frames=0))
    )
    assert exact.validate() == []  # STORY-MIX: a take's cut may be joined to its root's rate


# ----------------------------------------------------------------------------- admission


def _intent(*segments: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"segments": list(segments), "assembly": {"clip_name": "join"}, **extra}


def _driven(frames: int = 81) -> dict[str, Any]:
    return {
        "workflow_id": ANIMATE[0],
        "workflow_version": ANIMATE[1],
        "frame_count": frames,
        "driver": {
            "pose_video_path": "C:/driver.mp4",
            "window_start": 0,
            "window_end": frames,
            "operator_controls": dict(CONTROLS),
        },
    }


def _freeze_a14b_first(intent: dict[str, Any]) -> SequencePlan:
    from src.video.sequence_admission import freeze_sequence_plan

    # What ``build_sequence_njr`` passes: the first workflow's rate; the intent states the clip's.
    return freeze_sequence_plan(
        intent,
        stage=STAGE_VIDEO_WORKFLOW,
        fps=16,
        base_prompt="she stands",
        base_workflow=A14B,
        registry=_Offerable(),
        target_size=(480, 832),
        experimental_opt_in=True,
        freeze_driver=_freezer([]),
    )


def test_admission_freezes_a_16_fps_segment_into_a_24_fps_clip_only_with_the_declared_join() -> (
    None
):
    joined = _intent(
        {"frame_count": 81},
        {**_driven(), "seam_blend_frames": 6},
        fps=24,
        assembly={"clip_name": "join", "fps_conversion": FPS_CONVERSION_RIFE_X4_NEAREST},
    )
    plan = _freeze_a14b_first(joined)

    assert plan.fps == 24 and [s.fps for s in plan.segments] == [16, None]
    assert [s.seam_blend_frames for s in plan.segments] == [0, 6]
    assert plan.assembly.fps_conversion == FPS_CONVERSION_RIFE_X4_NEAREST
    assert plan.assembled_frames == 121 + 80

    with pytest.raises(SequencePlanError, match="every segment must share one frame rate"):
        _freeze_a14b_first(_intent({"frame_count": 81}, _driven(), fps=24))
    with pytest.raises(SequencePlanError, match="does not fall on a 25 fps frame"):
        # At 25 fps the A14B shot still lands on the grid (80 x 25 / 16), but the 24 fps driven shot does not.
        _freeze_a14b_first({**joined, "fps": 25})


def test_admission_of_a_plan_at_one_rate_is_unchanged() -> None:
    from tests.video.test_vux9b_driven_segments import _freeze
    from tests.video.test_vux9b_driven_segments import _intent as intent_9b

    plan = _freeze(
        intent_9b({"frame_count": 49}, {**_driven(17), "prompt": "she dances"}),
        freeze_driver=_freezer([]),
    )
    assert [s.fps for s in plan.segments] == [None, None]
    assert plan.assembly.fps_conversion == ""
    assert "fps_conversion" not in plan.to_dict()["assembly"]


# ----------------------------------------------------------------------------- the join, pure


def test_81_frames_at_16_fps_become_121_at_24_with_both_ends_native() -> None:
    sources = frame_rate_join_sources(81, 16, 24, rife_factor=4)

    assert len(sources) == 121
    assert sources[0] == (SOURCE_NATIVE, 0) and sources[-1] == (SOURCE_NATIVE, 80)
    # Every third output frame (k = 3m, at m/8 s) is native frame 2m; the others are RIFE frames nearest in time.
    assert all(sources[3 * m] == (SOURCE_NATIVE, 2 * m) for m in range(41))
    assert sources[1:3] == [(SOURCE_RIFE, 3), (SOURCE_RIFE, 5)]
    assert sum(kind == SOURCE_RIFE for kind, _ in sources) == 80
    for k, (kind, index) in enumerate(sources):
        seconds = index / (64 if kind == SOURCE_RIFE else 16)
        assert abs(seconds - k / 24) <= 1 / 128 + 1e-9  # within half a RIFE frame


def test_without_rife_the_join_takes_the_nearest_native_frame() -> None:
    sources = frame_rate_join_sources(17, 16, 24, rife_factor=None)

    assert len(sources) == 25 and {kind for kind, _ in sources} == {SOURCE_NATIVE}
    assert [index for _, index in sources[:7]] == [0, 1, 1, 2, 3, 3, 4]
    assert sources[-1] == (SOURCE_NATIVE, 16)


def test_a_join_that_would_lose_the_hand_off_frame_is_refused() -> None:
    with pytest.raises(SequenceAssemblyError, match="does not fall on a 24 fps frame"):
        frame_rate_join_sources(80, 16, 24, rife_factor=4)
    with pytest.raises(SequenceAssemblyError, match="does not fall on a 16 fps frame"):
        frame_rate_join_sources(81, 24, 16, rife_factor=4)
    with pytest.raises(SequenceAssemblyError, match="cannot be brought to"):
        frame_rate_join_sources(81, 24, 24, rife_factor=4)


def test_121_frames_at_24_fps_become_81_at_16_with_both_ends_native() -> None:
    """STORY-MIX: a motion take joins a 16 fps cut; its last frame, the next hand-off, is never an in-between."""

    sources = frame_rate_join_sources(121, 24, 16, rife_factor=4)

    assert len(sources) == 81
    assert sources[0] == (SOURCE_NATIVE, 0) and sources[-1] == (SOURCE_NATIVE, 120)
    assert all(sources[2 * m] == (SOURCE_NATIVE, 3 * m) for m in range(41))


# ----------------------------------------------------------------------------- the join, on files


def test_the_rife_join_keeps_the_hand_off_frame_byte_identical(tmp_path: Path) -> None:
    natives = _frames(tmp_path / "native", 81)
    calls: list[dict[str, Any]] = []

    join = convert_segment_frame_rate(
        natives,
        native_fps=16,
        output_fps=24,
        out_dir=tmp_path / "converted",
        interpolate_frames=_fake_rife(calls),
        find_rife=lambda _path: "rife-ncnn-vulkan.exe",
    )

    assert calls == [{"source_fps": 16, "multiplier": 4, "n": 81}]
    assert len(join.frames) == 121 and join.method == FPS_CONVERSION_RIFE_X4_NEAREST
    assert _sha(join.frames[-1]) == _sha(natives[-1]) and _sha(join.frames[0]) == _sha(natives[0])
    assert all(_sha(join.frames[3 * m]) == _sha(natives[2 * m]) for m in range(41))
    assert _sha(join.frames[1]) not in {_sha(path) for path in natives}  # an in-between frame
    record = join.to_record()
    assert record["rife_frames_used"] == 80 and record["rife_model"] == "rife-v4.6"
    assert record["converted_frames"] == 121 and record["warning"] is None
    assert not (tmp_path / "converted_rife").exists()  # RIFE's own frames are removed


def test_without_rife_the_join_falls_back_with_a_judder_warning(tmp_path: Path) -> None:
    natives = _frames(tmp_path / "native", 17)
    join = NO_RIFE(natives, native_fps=16, output_fps=24, out_dir=tmp_path / "converted")

    assert join.method == JOIN_NEAREST_FALLBACK and "judders" in str(join.warning)
    assert len(join.frames) == 25 and _sha(join.frames[-1]) == _sha(natives[-1])
    assert {_sha(path) for path in join.frames} <= {_sha(path) for path in natives}


def test_a_rife_failure_falls_back_but_a_cancel_does_not(tmp_path: Path) -> None:
    natives = _frames(tmp_path / "native", 17)

    def broken(**_kw: Any) -> InterpolatedFrames:
        raise SVDPostprocessError("vulkan device lost")

    join = convert_segment_frame_rate(
        natives,
        native_fps=16,
        output_fps=24,
        out_dir=tmp_path / "a",
        interpolate_frames=broken,
        find_rife=lambda _path: "rife.exe",
    )
    assert join.method == JOIN_NEAREST_FALLBACK and "vulkan device lost" in str(join.warning)

    def short(**kw: Any) -> InterpolatedFrames:
        return InterpolatedFrames(paths=list(kw["frame_paths"]), multiplier=4)

    join = convert_segment_frame_rate(
        natives,
        native_fps=16,
        output_fps=24,
        out_dir=tmp_path / "b",
        interpolate_frames=short,
        find_rife=lambda _path: "rife.exe",
    )
    assert join.method == JOIN_NEAREST_FALLBACK and "RIFE made 17 frames" in str(join.warning)

    token = CancelToken()
    token.cancel()
    with pytest.raises(CancellationError):
        NO_RIFE(natives, native_fps=16, output_fps=24, out_dir=tmp_path / "c", cancel_token=token)


# ----------------------------------------------------------------------------- the seam blend


def test_the_seam_blend_dissolves_from_the_hand_off_frame_and_keeps_the_count(
    tmp_path: Path,
) -> None:
    handoff = tmp_path / "handoff.png"
    Image.new("RGB", (8, 8), (0, 0, 0)).save(handoff)
    head = []
    for n in range(6):
        head.append(tmp_path / f"h{n}.png")
        Image.new("RGB", (8, 8), (200, 100, 40)).save(head[-1])

    blended = blend_seam(handoff, head, 3, out_dir=tmp_path / "blended")

    assert len(blended) == len(head) and blended[3:] == head[3:]
    reds = [Image.open(path).getpixel((0, 0))[0] for path in blended[:3]]
    assert reds == [50, 100, 150]  # 1/4, 2/4, 3/4 of the new frame
    assert blend_seam(handoff, head, 0, out_dir=tmp_path / "none") == head
    with pytest.raises(SequenceAssemblyError, match="needs more than"):
        blend_seam(handoff, head, 6, out_dir=tmp_path / "x")
    small = tmp_path / "small.png"
    Image.new("RGB", (4, 4)).save(small)
    with pytest.raises(SequenceAssemblyError, match="one frame size"):
        blend_seam(small, head, 2, out_dir=tmp_path / "y")


# ----------------------------------------------------------------------------- the executor


def _executor_plan(blend: int = 2) -> SequencePlan:
    """A 5-frame segment at 16 fps (7 frames at 24 fps) then a 5-frame carried segment at 24 fps."""

    return SequencePlan(
        sequence_id="join-run",
        stage=STAGE_VIDEO_WORKFLOW,
        fps=24,
        segments=(
            SegmentSpec(0, 100, 5, ANCHOR_SOURCE, A14B[0], A14B[1], fps=16),
            SegmentSpec(
                1,
                101,
                5,
                ANCHOR_CARRY,
                TI2V[0],
                TI2V[1],
                overlap_frames=1,
                seam_blend_frames=blend,
            ),
        ),
        assembly=SequenceAssembly(fps_conversion=FPS_CONVERSION_RIFE_X4_NEAREST),
    )


def _recording_assemble(seen: list[list[Path]]) -> Any:
    def assemble(frames, plan, **kw: Any) -> Any:
        seen.append([Path(frame) for frame in frames])
        return _fake_assemble(frames, plan, run_dir=kw["run_dir"], job_id=kw["job_id"])

    return assemble


def test_the_executor_joins_converts_and_blends_before_it_assembles(tmp_path: Path) -> None:
    seen: list[list[Path]] = []
    segments = Segments(tmp_path)
    outcome = _executor(
        tmp_path,
        _executor_plan(),
        segments,
        assemble=_recording_assemble(seen),
        convert_rate=NO_RIFE,
    ).execute(source_image_path=_source(tmp_path))

    ledger = outcome.ledger
    frames = seen[0]
    assert len(frames) == 7 + 4 == ledger.assembly["total_frames"]
    natives = [Path(record.path) for record in ledger.segments[0].frames]
    # The hand-off frame: the converted segment's last frame is its last native frame, and segment 1 starts from it.
    assert _sha(frames[6]) == _sha(natives[-1]) == ledger.segments[0].final_frame.file.sha256
    assert segments.input_hashes[1] == _sha(natives[-1])
    second = [Path(record.path) for record in ledger.segments[1].frames]
    assert frames[9:] == second[3:]  # after the 2-frame blend, segment 1's own frames
    assert all("blended" in str(path) for path in frames[7:9])
    used = ledger.assembly["segments"]
    assert used[0]["fps_conversion"]["method"] == JOIN_NEAREST_FALLBACK
    assert used[0]["fps_conversion"]["converted_frames"] == 7 and used[0]["frames_used"] == 7
    assert "fps_conversion" not in used[1] and used[1]["seam_blend_frames"] == 2
    assert [s.processing["fps"] for s in ledger.segments] == [16, 24]


def test_a_plan_at_one_rate_assembles_exactly_as_before(tmp_path: Path) -> None:
    seen: list[list[Path]] = []

    def never(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("a plan at one rate converts nothing")

    plan = replace(
        _executor_plan(blend=0),
        segments=tuple(replace(s, fps=None) for s in _executor_plan(blend=0).segments),
        assembly=SequenceAssembly(),
    )
    outcome = _executor(
        tmp_path, plan, Segments(tmp_path), assemble=_recording_assemble(seen), convert_rate=never
    ).execute(source_image_path=_source(tmp_path))

    used = outcome.ledger.assembly["segments"]
    assert [set(entry) for entry in used] == [
        {"segment", "origin", "frames_used", "frames_dropped", "color_matched"}
    ] * 2
    assert len(seen[0]) == 5 + 4


def test_a_join_that_returns_the_wrong_count_is_refused_before_the_encode(tmp_path: Path) -> None:
    def wrong(frames: Any, **kw: Any) -> Any:
        return replace(NO_RIFE(frames, **kw), frames=tuple(frames))  # 5 frames, not 7

    seen: list[list[Path]] = []
    with pytest.raises(SequenceAssemblyError, match="plan expects 7"):
        _executor(
            tmp_path,
            _executor_plan(),
            Segments(tmp_path),
            assemble=_recording_assemble(seen),
            convert_rate=wrong,
        ).execute(source_image_path=_source(tmp_path))
    assert seen == []


@needs_ffmpeg
def test_the_joined_movie_encodes_at_the_plans_rate_with_every_frame(tmp_path: Path) -> None:
    outcome = _executor(
        tmp_path,
        _executor_plan(),
        Segments(tmp_path),
        assemble=assemble_sequence_frames,
        convert_rate=NO_RIFE,
    ).execute(source_image_path=_source(tmp_path))

    movie = Path(str(outcome.assembled_path))
    decoded = tmp_path / "decoded_movie"
    decoded.mkdir()
    completed = subprocess.run(
        [
            str(resolve_ffmpeg_executable()),
            "-v",
            "info",
            "-i",
            str(movie),
            "-fps_mode",
            "passthrough",
            str(decoded / "f_%04d.png"),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    assert len(list(decoded.glob("f_*.png"))) == 11
    assert " 24 fps" in completed.stderr  # the input stream's rate
    assert outcome.ledger.assembly["total_frames"] == 11 and outcome.ledger.assembly["fps"] == 24
