"""AUDIO-JOINED-FILMS: a joined film can keep its clips' sound, and the music track has a volume."""

from __future__ import annotations

import subprocess
from array import array
from pathlib import Path

import pytest
from PIL import Image

from src.controller.movie_clips_submission_service import build_movie_assembly_intent
from src.pipeline.video import resolve_ffmpeg_executable
from src.video.clip_audio import probe_clip
from src.video.container_metadata import resolve_ffprobe_executable
from src.video.movie_assembly_compiler import build_movie_assembly_njr, freeze_movie_assembly
from src.video.movie_assembly_engine import build_slideshow_command, run_movie_assembly
from src.video.movie_assembly_models import MovieAssemblySpec, plan_timeline

needs_ffmpeg = pytest.mark.skipif(
    resolve_ffmpeg_executable() is None or resolve_ffprobe_executable() is None,
    reason="FFmpeg is not installed",
)

RATE = 48000


def _ffmpeg(*args: str) -> bytes:
    command = [str(resolve_ffmpeg_executable()), "-v", "error", "-y", *args]
    return subprocess.run(command, check=True, capture_output=True).stdout


def _clip(path: Path, *, tone: float = 0.0, seconds: float = 1.0) -> str:
    """A tiny clip; ``tone`` is the loudness of its sine (0 = no sound track, 1 = full scale)."""

    args = ["-f", "lavfi", "-i", f"testsrc=size=64x64:rate=8:duration={seconds}"]
    if tone:
        # ffmpeg's sine source peaks at 1/8 of full scale.
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds},volume={tone * 8}"]
    _ffmpeg(*args, "-pix_fmt", "yuv420p", str(path))
    return str(path)


def _music(path: Path, *, loudness: float = 0.5) -> str:
    _ffmpeg("-f", "lavfi", "-i", f"sine=frequency=880:duration=9,volume={loudness * 8}", str(path))
    return str(path)


def _still(path: Path) -> str:
    Image.new("RGB", (64, 64), (200, 40, 40)).save(path)
    return str(path)


def _spec(paths: list[str], **settings: object) -> MovieAssemblySpec:
    base = {"fps": 8, "still_seconds": 1.0, "transition_seconds": 0.0, "quality": "draft"}
    return freeze_movie_assembly(build_movie_assembly_intent(paths, {**base, **settings}))


def _samples(movie: Path) -> array[int]:
    return array(
        "h", _ffmpeg("-i", str(movie), "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-")
    )


def _peak(samples: array[int], start: float, end: float) -> int:
    return max(map(abs, samples[int(start * RATE) : int(end * RATE)]), default=0)


@needs_ffmpeg
def test_sound_lands_after_a_silent_clip_and_a_still(tmp_path: Path) -> None:
    paths = [
        _clip(tmp_path / "silent.mp4"),
        _still(tmp_path / "still.png"),
        _clip(tmp_path / "tone.mp4", tone=0.5),
    ]
    spec = _spec(paths, clip_audio=True)
    assert [clip.has_sound for clip in spec.clips] == [False, False, True]

    outcome = run_movie_assembly(spec, run_dir=tmp_path / "out")

    samples = _samples(outcome.output_path)
    assert _peak(samples, 0.0, 1.9) < 300  # the silent clip and the still
    assert _peak(samples, 2.1, 2.9) == pytest.approx(
        16_384, rel=0.1
    )  # the third item's tone, at its own time
    assert outcome.timeline.total_frames == plan_timeline(_spec(paths)).total_frames == 24
    found = probe_clip(outcome.output_path)
    assert found is not None and found.video_seconds == pytest.approx(3.0, abs=0.05)
    assert len(samples) / RATE == pytest.approx(3.0, abs=0.1)

    # A rerun of the recorded spec gives the same film.
    again = run_movie_assembly(
        MovieAssemblySpec.from_dict(spec.to_dict()), run_dir=tmp_path / "again"
    )
    assert _samples(again.output_path) == samples


@needs_ffmpeg
def test_a_crossfade_fades_the_sound_with_the_picture(tmp_path: Path) -> None:
    paths = [_clip(tmp_path / "tone.mp4", tone=0.5, seconds=2.0), _still(tmp_path / "still.png")]
    spec = _spec(paths, clip_audio=True, transition_seconds=0.5, still_seconds=2.0)

    outcome = run_movie_assembly(spec, run_dir=tmp_path / "out")

    samples = _samples(outcome.output_path)
    assert outcome.timeline.duration_seconds == pytest.approx(3.5)
    assert len(samples) / RATE == pytest.approx(3.5, abs=0.1)
    full = _peak(samples, 0.5, 1.4)
    assert _peak(samples, 1.7, 1.8) == pytest.approx(full / 2, rel=0.25)  # half way through
    assert _peak(samples, 2.1, 3.4) < 300


@needs_ffmpeg
def test_music_volume_changes_the_level_and_a_loud_mix_does_not_clip(tmp_path: Path) -> None:
    tone = _clip(tmp_path / "tone.mp4", tone=0.9, seconds=2.0)
    quiet = _clip(tmp_path / "quiet.mp4", seconds=2.0)
    music = _music(tmp_path / "music.wav")

    def peak(name: str, clip: str, **settings: object) -> int:
        spec = _spec([clip], audio_path=music, audio_fade_out_seconds=0, **settings)
        outcome = run_movie_assembly(spec, run_dir=tmp_path / name)
        assert outcome.timeline.total_frames == 16
        return _peak(_samples(outcome.output_path), 0.2, 1.8)

    full = peak("full", quiet)
    assert peak("half", quiet, music_volume_percent=50) == pytest.approx(full / 2, rel=0.1)
    # Clip sound alongside silence leaves the music where it was.
    assert peak("kept", quiet, clip_audio=True) == pytest.approx(full, rel=0.05)
    # 0.9 of clip sound plus 1.0 of music would pass full scale without the limiter.
    mixed = peak("mixed", tone, clip_audio=True, music_volume_percent=200)
    assert full < mixed < 32_700


@needs_ffmpeg
def test_the_job_records_the_choice_and_the_default_records_nothing_new(tmp_path: Path) -> None:
    paths = [_clip(tmp_path / "tone.mp4", tone=0.5)]
    music = _music(tmp_path / "music.wav")

    plain = _spec(paths, audio_path=music)
    chosen = _spec(paths, audio_path=music, clip_audio=True, music_volume_percent=40)

    record = plain.to_dict()
    assert "clip_audio" not in record and "has_sound" not in record["clips"][0]
    assert "volume_percent" not in record["audio"]
    assert MovieAssemblySpec.from_dict(record) == plain
    assert MovieAssemblySpec.from_dict(chosen.to_dict()) == chosen
    njr = build_movie_assembly_njr(chosen, output_dir=tmp_path)
    summary = njr.extra_metadata["movie_assembly"]
    assert summary["clip_audio"] is True and summary["music_volume_percent"] == 40

    # The default command is the one built before there was a choice.
    command = build_slideshow_command(
        plain,
        plan_timeline(plain),
        ffmpeg="ffmpeg",
        sources=[Path(paths[0])],
        output_path=tmp_path / "out.mp4",
    )
    graph = command[command.index("-filter_complex") + 1]
    assert graph.endswith(
        "[1:a]apad,atrim=end=1.000000,asetpts=PTS-STARTPTS,afade=t=out:st=0.000000:d=1.000000[aout]"
    )


def test_volume_outside_the_range_and_clip_sound_in_a_sequence(tmp_path: Path) -> None:
    still = _still(tmp_path / "still.png")
    music = tmp_path / "music.wav"
    music.write_bytes(b"x")

    def freeze(**settings: object) -> MovieAssemblySpec:
        intent = build_movie_assembly_intent([still], {"still_seconds": 2.0, **settings})
        return freeze_movie_assembly(intent, audio_probe=lambda _path: 1.0)

    with pytest.raises(ValueError, match="music volume"):
        freeze(audio_path=str(music), music_volume_percent=300)
    assert freeze(mode="sequence", fps=1, clip_audio=True, transition_seconds=0).clip_audio is False
