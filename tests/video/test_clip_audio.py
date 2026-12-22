"""AUDIO-DO-NOW: finishing keeps a clip's sound; a silent clip comes out as before."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from src.pipeline.video import VideoEncodeSettings, resolve_ffmpeg_executable
from src.review.output_info import info_rows, recorded_has_sound
from src.video.clip_audio import clip_has_sound, probe_clip, restore_sound
from src.video.clip_finishing import (
    ClipFinishRequest,
    FramePlan,
    build_finish_command,
    finish_video_file,
)
from src.video.container_metadata import resolve_ffprobe_executable

needs_ffmpeg = pytest.mark.skipif(
    resolve_ffmpeg_executable() is None or resolve_ffprobe_executable() is None,
    reason="FFmpeg is not installed",
)


def _clip(path: Path, seconds: float = 2.0, *, tone: bool = True) -> Path:
    command = [str(resolve_ffmpeg_executable()), "-v", "error", "-y"]
    command += ["-f", "lavfi", "-i", f"testsrc=size=64x64:rate=8:duration={seconds}"]
    if tone:
        command += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-c:a", "aac"]
    subprocess.run([*command, "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


@needs_ffmpeg
def test_sound_goes_back_onto_a_new_picture_of_the_same_length(tmp_path: Path) -> None:
    source = _clip(tmp_path / "source.mp4")
    remade = _clip(tmp_path / "remade.mp4", tone=False)

    assert restore_sound(source, remade) == ""

    found = probe_clip(remade)
    assert found is not None and found.has_sound
    assert found.video_seconds == pytest.approx(2.0, abs=0.05)
    assert not list(tmp_path.glob("*.sound.mp4"))


@needs_ffmpeg
def test_silent_source_and_other_length_leave_the_new_clip_untouched(tmp_path: Path) -> None:
    silent = _clip(tmp_path / "silent.mp4", tone=False)
    sound = _clip(tmp_path / "sound.mp4")
    longer = _clip(tmp_path / "longer.mp4", 4.0, tone=False)
    before = longer.read_bytes()

    assert restore_sound(silent, longer) is None
    assert "left out" in str(restore_sound(sound, longer))
    assert longer.read_bytes() == before
    assert (clip_has_sound(silent), clip_has_sound(sound)) == (False, True)
    assert clip_has_sound(tmp_path / "missing.mp4") is None


@needs_ffmpeg
def test_trim_cuts_the_sound_and_a_loop_leaves_it_out(tmp_path: Path) -> None:
    source = _clip(tmp_path / "source.mp4")

    trimmed = finish_video_file(
        video_path=source,
        output_path=tmp_path / "trimmed.mp4",
        fps=8,
        request=ClipFinishRequest(trim_start_seconds=0.5, trim_end_seconds=1.5),
    )
    looped = finish_video_file(
        video_path=source,
        output_path=tmp_path / "looped.mp4",
        fps=8,
        request=ClipFinishRequest(loop_mode="ping_pong"),
    )

    found = probe_clip(trimmed.video_path)
    assert found is not None and found.has_sound
    assert found.video_seconds == pytest.approx(1.0, abs=0.05)
    assert trimmed.to_dict()["sound"] == "trimmed"
    assert clip_has_sound(looped.video_path) is False
    assert looped.to_dict()["sound"].startswith("left out")


def test_the_command_for_a_silent_clip_is_unchanged() -> None:
    command = build_finish_command(
        "ffmpeg", "a.mp4", "b.mp4", 8, FramePlan(0, 8, 0, 8), "off", VideoEncodeSettings()
    )

    assert "-an" in command and "atrim" not in " ".join(command)


def test_the_recorded_mark_shows_only_for_a_clip_recorded_with_sound(tmp_path: Path) -> None:
    (tmp_path / "manifests").mkdir()
    (tmp_path / "manifests" / "clip.json").write_text(json.dumps({"has_sound": True}))

    assert recorded_has_sound(tmp_path / "clip.mp4")
    assert not recorded_has_sound(tmp_path / "older.mp4")
    assert ("Sound", "♪ Yes") in info_rows({"has_sound": True})
    assert not any(name == "Sound" for name, _value in info_rows({}))
