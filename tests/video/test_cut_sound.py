"""SOUND-REST: a sequence's or storyboard take's joined movie keeps its clips' own sound."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from src.video.clip_audio import probe_clip
from src.video.cut_sound import SoundSpan, add_cut_sound
from src.video.sequence_assembly import assemble_sequence_frames
from src.video.sequence_ledger import FileRecord, sha256_of
from src.video.sequence_plan import SequenceAssembly
from src.video.storyboard_cut import CutManifest, take_manifest
from tests.video.test_movie_assembly_sound import (
    _clip,
    _ffmpeg,
    _peak,
    _samples,
    needs_ffmpeg,
)


def _frames(folder: Path, count: int) -> list[FileRecord]:
    folder.mkdir()
    _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=64x64:rate=8",
        "-frames:v",
        str(count),
        str(folder / "f_%03d.png"),
    )
    return [FileRecord.of(path, hash_file=sha256_of) for path in sorted(folder.glob("*.png"))]


def _cut(tmp_path: Path, clips: list[str]) -> CutManifest:
    """Two 1 s shots at 8 fps; the second repeats one frame of the first (its overlap)."""

    return take_manifest(
        lead_in=None,
        segments=[
            ("first", _frames(tmp_path / "a", 8), 0, "native"),
            ("second", _frames(tmp_path / "b", 9), 1, "native"),
        ],
        clips=[FileRecord.of(Path(clip), hash_file=sha256_of) for clip in clips],
        fps=8,
        width=64,
        height=64,
        job_id="job",
    )


@needs_ffmpeg
def test_a_clip_with_sound_is_heard_where_its_frames_are(tmp_path: Path) -> None:
    silent = _clip(tmp_path / "silent.mp4")
    tone = _clip(tmp_path / "tone.mp4", tone=0.5, seconds=1.125)
    cut = _cut(tmp_path, [silent, tone])

    assert [(span.start, span.count, span.offset) for span in cut.sound] == [(8, 8, 1)]
    assert CutManifest.from_dict(cut.to_dict()) == cut
    assert cut.prefix(8).sound == ()
    assert cut.prefix(12).sound[0].count == 4

    plan = SimpleNamespace(fps=8, assembly=SequenceAssembly())
    frames = [Path(frame.path) for frame in cut.frames]
    outcome = assemble_sequence_frames(
        frames,
        plan,  # type: ignore[arg-type]  # only the rate and the assembly settings are read
        run_dir=tmp_path / "run",
        job_id="job",
        sound=cut.sound,
    )

    streams = probe_clip(outcome.output_path)
    assert streams is not None and streams.has_sound
    assert streams.video_seconds == pytest.approx(2.0, abs=0.05)
    assert outcome.output_sha256 == sha256_of(outcome.output_path)
    samples = _samples(outcome.output_path)
    assert len(samples) / 48000 == pytest.approx(2.0, abs=0.05)
    assert _peak(samples, 0.05, 0.9) < 100
    assert _peak(samples, 1.1, 1.9) > 10000


@needs_ffmpeg
def test_silent_clips_leave_the_movie_and_the_record_as_they_were(tmp_path: Path) -> None:
    silent = _clip(tmp_path / "silent.mp4")
    cut = _cut(tmp_path, [silent, silent])
    movie = Path(silent)
    before = movie.read_bytes()

    assert "sound" not in cut.to_dict()
    assert add_cut_sound(movie, cut.sound, fps=8, hash_file=sha256_of) is None
    assert movie.read_bytes() == before


@needs_ffmpeg
def test_a_changed_clip_is_named_and_the_movie_stays_silent(tmp_path: Path) -> None:
    movie = Path(_clip(tmp_path / "movie.mp4"))
    tone = _clip(tmp_path / "tone.mp4", tone=0.5)
    before = movie.read_bytes()

    record = add_cut_sound(movie, [SoundSpan(0, 8, tone, "0" * 64)], fps=8, hash_file=sha256_of)

    assert record is not None and record["missing_or_changed"] == [tone]
    assert movie.read_bytes() == before
