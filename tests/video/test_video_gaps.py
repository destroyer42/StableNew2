"""VIDEO-GAPS: the idle work inside a Continue job is gone (no second hash pass, no re-encoded or copied frames)."""

from __future__ import annotations

import os
from pathlib import Path
from unittest import mock

from PIL import Image

from src.pipeline import video as pipeline_video
from src.video import movie_assembly_engine as engine
from src.video import sequence_assembly, video_interpolation


def _png(path: Path, mode: str = "RGB") -> Path:
    Image.new(mode, (8, 8), (10, 20, 30) if mode == "RGB" else (10, 20, 30, 40)).save(path)
    return path


def test_sequence_assembly_does_not_rehash_frames_it_just_froze(tmp_path: Path) -> None:
    frames = [_png(tmp_path / f"f{i}.png") for i in range(3)]
    plan = mock.Mock(fps=24)
    spec = mock.Mock(fps=24, transition_seconds=0.0)
    outcome = mock.Mock(output_path=tmp_path / "out.mp4")
    outcome.timeline.total_frames = 3
    outcome.timeline.fps = 24
    (tmp_path / "out.mp4").write_bytes(b"x")
    with (
        mock.patch.object(sequence_assembly, "freeze_sequence_assembly", return_value=spec),
        mock.patch.object(sequence_assembly, "run_movie_assembly", return_value=outcome) as run,
    ):
        plan.assembly.clip_name = "a"
        sequence_assembly.assemble_sequence_frames(frames, plan, run_dir=tmp_path, job_id="j")
    assert run.call_args.kwargs["verify_inputs"] is False


def test_run_movie_assembly_keeps_verification_on_by_default() -> None:
    import inspect

    assert inspect.signature(engine.run_movie_assembly).parameters["verify_inputs"].default is True


def test_stage_still_links_plain_rgb_png_without_reencoding(tmp_path: Path) -> None:
    source = _png(tmp_path / "s.png")
    target = tmp_path / "t.png"
    with mock.patch.object(engine.ImageOps, "exif_transpose") as transpose:
        engine.stage_still(source, target)
    transpose.assert_not_called()
    assert target.read_bytes() == source.read_bytes()


def test_stage_still_still_converts_transparent_png(tmp_path: Path) -> None:
    source = _png(tmp_path / "s.png", "RGBA")
    target = tmp_path / "t.png"
    engine.stage_still(source, target)
    with Image.open(target) as image:
        assert image.mode == "RGB"


def test_frame_staging_falls_back_symlink_then_hardlink_then_copy(tmp_path: Path) -> None:
    source = _png(tmp_path / "s.png")
    with mock.patch.object(Path, "symlink_to", side_effect=OSError("no privilege")):
        linked = tmp_path / "a.png"
        pipeline_video._link_or_copy(source, linked)
        assert os.path.samefile(source, linked)
        with mock.patch.object(pipeline_video.os, "link", side_effect=OSError("cross volume")):
            copied = tmp_path / "b.png"
            pipeline_video._link_or_copy(source, copied)
    assert copied.read_bytes() == source.read_bytes()
    assert not os.path.samefile(source, copied)


def test_rife_scratch_frames_are_saved_fast_and_lossless() -> None:
    assert video_interpolation.SCRATCH_PNG_COMPRESS_LEVEL == 1


def test_rife_frames_written_at_scratch_level(tmp_path: Path) -> None:
    src = [_png(tmp_path / f"in{i}.png") for i in range(2)]
    images = [Image.new("RGB", (8, 8)) for _ in range(4)]
    saved: list[dict] = []
    real_save = Image.Image.save

    def spy(self: Image.Image, fp: object, format: str | None = None, **params: object) -> None:
        saved.append(params)
        real_save(self, fp, format, **params)

    runner = mock.Mock()
    runner.process_frames.return_value = (images, {"interpolation": {}})
    with (
        mock.patch.object(video_interpolation, "SVDPostprocessRunner", return_value=runner),
        mock.patch.object(Image.Image, "save", spy),
    ):
        result = video_interpolation.interpolate_frames_to_dir(
            frame_paths=src,
            out_dir=tmp_path / "o",
            work_dir=tmp_path / "w",
            source_fps=12,
            request=video_interpolation.VideoInterpolationRequest(multiplier=2),
        )
    assert len(result.paths) == 4
    assert all(item.get("compress_level") == 1 for item in saved)
