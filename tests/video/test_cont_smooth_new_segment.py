"""CONT-SMOOTH: a Continue take smooths only the segments it made; the earlier part keeps its already-smoothed frames.

Executor-path tests with a fake RIFE, a fake decoder and a fake encoder; no RIFE, FFmpeg, GPU or network.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.video import storyboard_cuts, video_interpolation
from src.video.sequence_frames import SequenceFrameError
from src.video.sequence_job_build import build_sequence_njr
from src.video.sequence_ledger import sha256_of
from src.video.video_interpolation import (
    SMOOTH_SCOPE_NEW_SEGMENTS,
    VideoInterpolationRequest,
    VideoInterpolationResult,
    interpolate_cut_frames,
)
from tests.video.test_pr_vid_story_380_admission import (
    _a14b_form,
    _intent,
    _lead_in_from_root,
    _link,
)
from tests.video.test_pr_vid_story_380_executor import (
    FPS,
    _run,
    _v2_plan_with_lead_in,
    _v2_plan_without_lead_in,
)

K = 5


def _recording_interpolate(calls: list[dict[str, Any]]):
    def interpolate(
        *,
        frame_paths,
        output_path,
        source_fps,
        request,
        cancel_token=None,
        context_frame_path=None,
        earlier_output_paths=(),
    ) -> VideoInterpolationResult:
        calls.append(
            {
                "frames": [Path(path) for path in frame_paths],
                "context": None if context_frame_path is None else Path(context_frame_path),
                "earlier": [Path(path) for path in earlier_output_paths],
                "fps": source_fps,
            }
        )
        Path(output_path).write_bytes(b"smooth movie")
        total = len(earlier_output_paths) // 2 + len(frame_paths) + (1 if context_frame_path else 0)
        return VideoInterpolationResult(
            "frames", str(output_path), total, 2 * total, source_fps, 2 * source_fps, 2
        )

    return interpolate


def _recording_decoder(calls: list[dict[str, Any]], *, fail: bool = False):
    def decode(clip, out_dir, count, cancel_token=None) -> list[Path]:
        calls.append({"clip": Path(clip), "count": count, "out_dir": Path(out_dir)})
        if fail:
            raise SequenceFrameError("decode failed")
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        paths = []
        for position in range(count):
            path = Path(out_dir) / f"s_{position:04d}.png"
            path.write_bytes(b"png")
            paths.append(path)
        return paths

    return decode


def _parent_record(tmp_path: Path, **override: Any) -> dict[str, Any]:
    """What the parent take's ledger said about its smoothed movie: a real file whose hash is recorded."""

    movie = tmp_path / "parent_take_smooth.mp4"
    movie.write_bytes(b"the parent's smoothed movie")
    record: dict[str, Any] = {
        "job_id": "parent-job",
        "path": str(movie),
        "sha256": sha256_of(movie),
        "multiplier": 2,
        "output_fps": 2 * FPS,
        "native_fps": FPS,
        "frames": K + 3,
        "output_frames": 2 * (K + 3),
    }
    record.update(override)
    return record


def _smoothing(tmp_path: Path, **override: Any) -> dict[str, Any]:
    block: dict[str, Any] = {
        "enabled": True,
        "multiplier": 2,
        "scope": SMOOTH_SCOPE_NEW_SEGMENTS,
        "lead_in_smoothed": _parent_record(tmp_path),
    }
    block.update(override)
    return block


def test_a_take_reuses_the_parents_smoothed_frames_and_smooths_only_its_new_ones(
    tmp_path: Path,
) -> None:
    plan, lead_in = _v2_plan_with_lead_in(tmp_path, k=K, segments=1)
    calls: list[dict[str, Any]] = []
    decodes: list[dict[str, Any]] = []
    smoothing = _smoothing(tmp_path)

    run, outcome = _run(
        tmp_path,
        plan,
        smoothing=smoothing,
        interpolate=_recording_interpolate(calls),
        decode_smoothed=_recording_decoder(decodes),
    )

    assembled = run.assembled_frames
    assert assembled is not None and len(calls) == 1 and len(decodes) == 1
    assert assembled[:K] == lead_in.frame_paths
    # The parent's movie is decoded for the first K-1 source frames (multiplier each); the hand-off is read as context.
    assert decodes[0]["clip"] == Path(smoothing["lead_in_smoothed"]["path"])
    assert decodes[0]["count"] == (K - 1) * 2
    assert calls[0]["earlier"] == [
        decodes[0]["out_dir"] / f"s_{position:04d}.png" for position in range((K - 1) * 2)
    ]
    assert calls[0]["context"] == assembled[K - 1]
    assert calls[0]["frames"] == assembled[K:]
    assert not decodes[0]["out_dir"].exists()  # the decoded frames are not left behind
    movie = outcome.ledger.assembly
    assert movie is not None and movie["output_path"].endswith("_smooth.mp4")
    assert movie["smoothing_scope"] == {
        "scope": SMOOTH_SCOPE_NEW_SEGMENTS,
        "path": "parent_smoothed",
        "reused_frames": (K - 1) * 2,
        "new_source_frames": len(assembled) - K,
        "source": {
            "job_id": "parent-job",
            "path": smoothing["lead_in_smoothed"]["path"],
            "sha256": smoothing["lead_in_smoothed"]["sha256"],
        },
    }
    # One frame rate and one multiplier for the whole movie, as if the whole cut had been smoothed.
    assert movie["fps"] == 2 * plan.fps and movie["total_frames"] == 2 * len(assembled)
    assert movie["native"]["fps"] == plan.fps and movie["native"]["total_frames"] == len(assembled)


def _break_file_missing(record: dict[str, Any], tmp_path: Path) -> None:
    Path(record["path"]).unlink()


def _break_hash(record: dict[str, Any], tmp_path: Path) -> None:
    Path(record["path"]).write_bytes(b"changed afterwards")


@pytest.mark.parametrize(
    ("override", "reason"),
    [
        ({"multiplier": 4, "output_frames": 4 * (K + 3)}, "was not smoothed at x2"),
        ({"native_fps": FPS + 8}, "was not smoothed at x2"),
        ({"output_frames": 2 * (K + 3) - 1}, "was not smoothed at x2"),
        ({"frames": K - 1, "output_frames": 2 * (K - 1)}, "was not smoothed at x2"),
        ({"sha256": "0" * 64}, "changed since it was recorded"),
        ({"path": "missing.mp4"}, "movie is missing"),
        ({"sha256": None}, "record is incomplete"),
    ],
)
def test_an_unusable_parent_record_falls_back_to_smoothing_the_whole_cut(
    tmp_path: Path, override: dict[str, Any], reason: str
) -> None:
    plan, _lead_in = _v2_plan_with_lead_in(tmp_path, k=K, segments=1)
    calls: list[dict[str, Any]] = []
    decodes: list[dict[str, Any]] = []
    record = _parent_record(tmp_path)
    record.update(override)
    if record.get("sha256") is None:
        del record["sha256"]

    run, outcome = _run(
        tmp_path,
        plan,
        smoothing=_smoothing(tmp_path, lead_in_smoothed=record),
        interpolate=_recording_interpolate(calls),
        decode_smoothed=_recording_decoder(decodes),
    )

    assert run.assembled_frames is not None
    # The whole cut, as before: no repeated native frames, no decoded frames, no context.
    assert calls[0]["frames"] == run.assembled_frames
    assert calls[0]["context"] is None and calls[0]["earlier"] == [] and decodes == []
    scope = outcome.ledger.assembly["smoothing_scope"]  # type: ignore[index]
    assert scope["scope"] == SMOOTH_SCOPE_NEW_SEGMENTS and scope["path"] == "whole_cut"
    assert reason in scope["reason"]


@pytest.mark.parametrize("mutation", [_break_file_missing, _break_hash])
def test_a_parent_movie_that_is_gone_or_changed_since_admission_falls_back(
    tmp_path: Path, mutation
) -> None:
    plan, _lead_in = _v2_plan_with_lead_in(tmp_path, k=K, segments=1)
    calls: list[dict[str, Any]] = []
    smoothing = _smoothing(tmp_path)
    mutation(smoothing["lead_in_smoothed"], tmp_path)

    run, outcome = _run(
        tmp_path,
        plan,
        smoothing=smoothing,
        interpolate=_recording_interpolate(calls),
        decode_smoothed=_recording_decoder([]),
    )

    assert calls[0]["frames"] == run.assembled_frames and calls[0]["earlier"] == []
    assert outcome.ledger.assembly["smoothing_scope"]["path"] == "whole_cut"  # type: ignore[index]


def test_a_take_with_no_recorded_parent_movie_smooths_the_whole_cut(tmp_path: Path) -> None:
    """A first Continue from an imported clip: its smoothed movie has no per-frame record."""

    plan, _lead_in = _v2_plan_with_lead_in(tmp_path, k=K, segments=1)
    calls: list[dict[str, Any]] = []

    run, outcome = _run(
        tmp_path,
        plan,
        smoothing={"enabled": True, "multiplier": 2, "scope": SMOOTH_SCOPE_NEW_SEGMENTS},
        interpolate=_recording_interpolate(calls),
        decode_smoothed=_recording_decoder([]),
    )

    assert calls[0]["frames"] == run.assembled_frames and calls[0]["earlier"] == []
    scope = outcome.ledger.assembly["smoothing_scope"]  # type: ignore[index]
    assert scope["path"] == "whole_cut" and "not recorded" in scope["reason"]


def test_frames_that_cannot_be_decoded_fall_back_to_the_whole_cut(tmp_path: Path) -> None:
    plan, _lead_in = _v2_plan_with_lead_in(tmp_path, k=K, segments=1)
    calls: list[dict[str, Any]] = []

    run, outcome = _run(
        tmp_path,
        plan,
        smoothing=_smoothing(tmp_path),
        interpolate=_recording_interpolate(calls),
        decode_smoothed=_recording_decoder([], fail=True),
    )

    assert calls[0]["frames"] == run.assembled_frames and calls[0]["earlier"] == []
    scope = outcome.ledger.assembly["smoothing_scope"]  # type: ignore[index]
    assert scope["path"] == "whole_cut" and "could not be read" in scope["reason"]


def test_a_job_queued_before_the_scope_existed_still_smooths_the_whole_cut(
    tmp_path: Path,
) -> None:
    plan, _lead_in = _v2_plan_with_lead_in(tmp_path, k=K, segments=1)
    calls: list[dict[str, Any]] = []
    decodes: list[dict[str, Any]] = []

    run, outcome = _run(
        tmp_path,
        plan,
        smoothing={"enabled": True, "multiplier": 2},
        interpolate=_recording_interpolate(calls),
        decode_smoothed=_recording_decoder(decodes),
    )

    assert run.assembled_frames is not None
    assert calls[0]["frames"] == run.assembled_frames and calls[0]["earlier"] == []
    assert calls[0]["context"] is None and decodes == []
    assert outcome.ledger.assembly is not None
    assert "smoothing_scope" not in outcome.ledger.assembly


def test_a_take_without_a_lead_in_has_nothing_to_reuse(tmp_path: Path) -> None:
    plan = _v2_plan_without_lead_in(tmp_path, segments=1)
    calls: list[dict[str, Any]] = []

    run, outcome = _run(
        tmp_path,
        plan,
        smoothing={"enabled": True, "multiplier": 2, "scope": SMOOTH_SCOPE_NEW_SEGMENTS},
        interpolate=_recording_interpolate(calls),
    )

    assert run.assembled_frames is not None
    assert calls[0]["frames"] == run.assembled_frames and calls[0]["earlier"] == []
    assert outcome.ledger.assembly is not None
    assert "smoothing_scope" not in outcome.ledger.assembly


def test_the_cut_manifest_keeps_every_native_frame(tmp_path: Path) -> None:
    """Smoothing never changes what a later Continue is built from: the parent cut's native frames."""

    plan, lead_in = _v2_plan_with_lead_in(tmp_path, k=K, segments=1)
    run, outcome = _run(
        tmp_path,
        plan,
        smoothing=_smoothing(tmp_path),
        interpolate=_recording_interpolate([]),
        decode_smoothed=_recording_decoder([]),
    )

    assert run.assembled_frames is not None
    assert run.assembled_frames[:K] == lead_in.frame_paths
    assert outcome.ledger.assembly["native"]["total_frames"] == len(run.assembled_frames)  # type: ignore[index]


def _fake_rife(monkeypatch, seen: dict[str, Any]) -> None:
    def process(self, *, frames, config, work_dir):
        seen.setdefault("rife_inputs", []).append([frame.getpixel((0, 0))[0] for frame in frames])
        seen.setdefault("rife_counts", []).append(len(frames))
        # RIFE: every input, then its in-between (the last input is held for the tail).
        smoothed = [item for frame in frames for item in (frame, frame.copy())]
        return smoothed, {"interpolation": {"model": "fake"}}

    def export(*, image_paths, output_path, fps, **_kwargs):
        seen["encoded"] = [Image.open(path).getpixel((0, 0)) for path in image_paths]
        seen["fps"] = fps
        Path(output_path).write_bytes(b"mp4")
        return Path(output_path)

    monkeypatch.setattr(video_interpolation.SVDPostprocessRunner, "process_frames", process)
    monkeypatch.setattr(
        video_interpolation, "validate_svd_postprocess_config", lambda _c: (True, None)
    )
    monkeypatch.setattr(video_interpolation, "export_image_sequence_video", export)


def _frames(folder: Path, colours: list[int]) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for position, colour in enumerate(colours):
        path = folder / f"f_{position:03d}.png"
        Image.new("RGB", (4, 4), (colour, 0, 0)).save(path)
        paths.append(path)
    return paths


def test_earlier_smoothed_frames_pass_through_and_rife_reads_only_the_seam_and_the_new_frames(
    tmp_path: Path, monkeypatch
) -> None:
    seen: dict[str, Any] = {}
    _fake_rife(monkeypatch, seen)
    # The parent's smoothed frames for two earlier source frames (x2): distinct values RIFE never sees.
    earlier = _frames(tmp_path / "earlier", [100, 101, 102, 103])
    context = _frames(tmp_path / "context", [12])[
        0
    ]  # the hand-off, the cut's last earlier source frame
    new = _frames(tmp_path / "new", [20, 21])

    result = interpolate_cut_frames(
        frame_paths=new,
        context_frame_path=context,
        earlier_output_paths=earlier,
        output_path=tmp_path / "cut_smooth.mp4",
        source_fps=16,
        request=VideoInterpolationRequest(multiplier=2),
    )

    # RIFE reads the hand-off and the new frames, nothing earlier.
    assert seen["rife_inputs"] == [[12, 20, 21]]
    # The earlier frames are untouched (no native repeats); then the hand-off, its in-between, the new frames.
    assert [pixel[0] for pixel in seen["encoded"]] == [100, 101, 102, 103, 12, 12, 20, 20, 21, 21]
    assert seen["fps"] == 32
    # Same frame count as smoothing the whole cut: 2 earlier sources + hand-off + 2 new = 5 sources x 2.
    assert (result.input_frame_count, result.output_frame_count, result.output_fps) == (5, 10, 32)


def test_earlier_frames_that_are_not_a_whole_multiple_are_refused(
    tmp_path: Path, monkeypatch
) -> None:
    from src.video.svd_errors import SVDExportError

    seen: dict[str, Any] = {}
    _fake_rife(monkeypatch, seen)

    with pytest.raises(SVDExportError):
        interpolate_cut_frames(
            frame_paths=_frames(tmp_path / "new", [20]),
            context_frame_path=_frames(tmp_path / "context", [12])[0],
            earlier_output_paths=_frames(tmp_path / "earlier", [100, 101, 102]),
            output_path=tmp_path / "cut_smooth.mp4",
            source_fps=16,
            request=VideoInterpolationRequest(multiplier=2),
        )
    assert "encoded" not in seen


def test_without_earlier_frames_the_cut_is_smoothed_as_before(tmp_path: Path, monkeypatch) -> None:
    seen: dict[str, Any] = {}
    _fake_rife(monkeypatch, seen)

    result = interpolate_cut_frames(
        frame_paths=_frames(tmp_path / "all", [1, 2, 3]),
        output_path=tmp_path / "cut_smooth.mp4",
        source_fps=16,
        request=VideoInterpolationRequest(multiplier=2),
    )

    assert seen["rife_counts"] == [3]
    assert [pixel[0] for pixel in seen["encoded"]] == [1, 1, 2, 2, 3, 3]
    assert (result.input_frame_count, result.output_frame_count) == (3, 6)


def _freeze(tmp_path: Path, monkeypatch, *, with_lead_in: bool, smoothed: dict[str, Any] | None):
    from src.video import video_workflow_njr_builder
    from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
    from src.video.workflow_registry import build_default_workflow_registry

    registry = build_default_workflow_registry()
    a14b_builder = VideoWorkflowNjrBuilder(
        workflow_registry=registry, output_dir_provider=lambda: str(tmp_path / "out")
    )
    rife = tmp_path / "rife-ncnn-vulkan.exe"
    rife.write_bytes(b"x")
    monkeypatch.setattr(video_workflow_njr_builder, "find_rife_executable", lambda _p=None: rife)
    form = {**_a14b_form(), "interpolation": {"enabled": True}}
    lead_in, handoff = _lead_in_from_root(tmp_path, k=78)

    built = build_sequence_njr(
        njr_builder=a14b_builder,
        registry=registry,
        source_image_path=str(handoff),
        form_data=form,
        sequence_intent=_intent(rows=1),
        storyboard=_link(lead_in if with_lead_in else None, take_ids=("t1",)),
        exact_source=True,
        lead_in_smoothed=smoothed,
    )
    return dict(built.njr.stage_chain[0].extra)["cut_interpolation"]


def test_a_take_freezes_its_smoothing_scope_and_the_parent_record(
    tmp_path: Path, monkeypatch
) -> None:
    record = _parent_record(tmp_path)

    block = _freeze(tmp_path, monkeypatch, with_lead_in=True, smoothed=record)

    assert block["enabled"] is True and block["scope"] == SMOOTH_SCOPE_NEW_SEGMENTS
    assert block["lead_in_smoothed"] == record


def test_a_take_without_a_parent_record_freezes_only_the_scope(tmp_path: Path, monkeypatch) -> None:
    block = _freeze(tmp_path, monkeypatch, with_lead_in=True, smoothed=None)

    assert block["scope"] == SMOOTH_SCOPE_NEW_SEGMENTS and "lead_in_smoothed" not in block


def test_a_plain_sequence_freezes_neither(tmp_path: Path, monkeypatch) -> None:
    block = _freeze(tmp_path, monkeypatch, with_lead_in=False, smoothed=_parent_record(tmp_path))

    assert block["enabled"] is True
    assert "scope" not in block and "lead_in_smoothed" not in block


# ------------------------------------------------------------------------------ the parent descriptor


def _descriptor_world(
    monkeypatch, tmp_path: Path, assembly: dict[str, Any] | None, *, same_manifest: bool = True
) -> tuple[Any, Any]:
    """A repository with one take attempt whose ledger shows ``assembly``."""

    reference = {"path": str(tmp_path / "cut.json"), "sha256": "a" * 64}
    ledger = SimpleNamespace(
        job_id="parent-job",
        assembly=assembly,
        cut_manifest={"path": reference["path"], "sha256": ("a" if same_manifest else "b") * 64},
    )
    monkeypatch.setattr(
        storyboard_cuts, "take_cut_source", lambda *_a, **_k: (object(), "parent-job", reference)
    )
    monkeypatch.setattr(storyboard_cuts, "read_ledger", lambda _path: ledger)
    job = SimpleNamespace(result={"ledger_path": str(tmp_path / "sequence_state.json")})
    repository = SimpleNamespace(get_job_model=lambda _job_id: job)
    take = SimpleNamespace(take_id="t1", attempts=("parent-job",))
    return repository, take


def _assembly(tmp_path: Path, **override: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "output_path": str(tmp_path / "cut_smooth.mp4"),
        "output_sha256": "ABC123",
        "total_frames": 16,
        "fps": 2 * FPS,
        "interpolation": {"multiplier": 2, "output_fps": 2 * FPS},
        "native": {
            "output_path": str(tmp_path / "cut.mp4"),
            "output_sha256": "def",
            "total_frames": 8,
            "fps": FPS,
        },
    }
    base.update(override)
    return base


def test_the_descriptor_comes_from_the_parent_attempts_smoothed_assembly(
    tmp_path: Path, monkeypatch
) -> None:
    repository, take = _descriptor_world(monkeypatch, tmp_path, _assembly(tmp_path))

    assert storyboard_cuts.parent_smoothed_lead_in(repository, take, [str(tmp_path)]) == {
        "job_id": "parent-job",
        "path": str(tmp_path / "cut_smooth.mp4"),
        "sha256": "abc123",
        "multiplier": 2,
        "output_fps": 2 * FPS,
        "native_fps": FPS,
        "frames": 8,
        "output_frames": 16,
    }


@pytest.mark.parametrize(
    "assembly_override",
    [
        {"interpolation": None},
        {"interpolation_error": "RuntimeError: no rife"},
        {"native": None},
        {"output_sha256": None},
        {"output_path": "same"},
    ],
)
def test_no_descriptor_when_the_parent_was_not_smoothed(
    tmp_path: Path, monkeypatch, assembly_override: dict[str, Any]
) -> None:
    assembly = _assembly(tmp_path, **assembly_override)
    if assembly_override.get("output_path") == "same":
        assembly["output_path"] = assembly["native"]["output_path"]
    repository, take = _descriptor_world(monkeypatch, tmp_path, assembly)

    assert storyboard_cuts.parent_smoothed_lead_in(repository, take, [str(tmp_path)]) is None


def test_no_descriptor_when_the_ledger_was_made_from_another_manifest(
    tmp_path: Path, monkeypatch
) -> None:
    repository, take = _descriptor_world(
        monkeypatch, tmp_path, _assembly(tmp_path), same_manifest=False
    )

    assert storyboard_cuts.parent_smoothed_lead_in(repository, take, [str(tmp_path)]) is None


def test_no_descriptor_when_the_attempt_has_no_assembly_or_no_cut(
    tmp_path: Path, monkeypatch
) -> None:
    repository, take = _descriptor_world(monkeypatch, tmp_path, None)
    assert storyboard_cuts.parent_smoothed_lead_in(repository, take, [str(tmp_path)]) is None

    monkeypatch.setattr(storyboard_cuts, "take_cut_source", lambda *_a, **_k: None)
    assert storyboard_cuts.parent_smoothed_lead_in(repository, take, [str(tmp_path)]) is None


# ------------------------------------------------------------------------------ decoding the parent's frames


def _fake_ffmpeg(
    monkeypatch, tmp_path: Path, *, writes: int, returncode: int = 0
) -> list[list[str]]:
    from src.video import sequence_frames

    commands: list[list[str]] = []
    monkeypatch.setattr(sequence_frames, "resolve_ffmpeg_executable", lambda: tmp_path / "ffmpeg")

    def run(command, **_kwargs):
        commands.append(list(command))
        target = Path(command[-1]).parent
        for position in range(writes):
            (target / f"d_{position + 1:06d}.png").write_bytes(b"png")
        return SimpleNamespace(returncode=returncode, stderr="boom")

    monkeypatch.setattr(sequence_frames, "run_ffmpeg", run)
    return commands


def test_decode_leading_frames_asks_for_exactly_the_count_and_returns_them_in_order(
    tmp_path: Path, monkeypatch
) -> None:
    from src.video.sequence_frames import decode_leading_frames

    commands = _fake_ffmpeg(monkeypatch, tmp_path, writes=12)

    frames = decode_leading_frames(tmp_path / "parent_smooth.mp4", tmp_path / "out", 12)

    assert [path.name for path in frames] == [f"d_{n:06d}.png" for n in range(1, 13)]
    assert commands[0][commands[0].index("-frames:v") + 1] == "12"


@pytest.mark.parametrize(("writes", "returncode"), [(11, 0), (0, 1)])
def test_decode_leading_frames_refuses_a_short_or_failed_decode(
    tmp_path: Path, monkeypatch, writes: int, returncode: int
) -> None:
    from src.video.sequence_frames import decode_leading_frames

    _fake_ffmpeg(monkeypatch, tmp_path, writes=writes, returncode=returncode)

    with pytest.raises(SequenceFrameError):
        decode_leading_frames(tmp_path / "parent_smooth.mp4", tmp_path / "out", 12)
