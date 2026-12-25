"""A clip's sound: whether a saved clip has any, and putting it back after a step that made a new picture.

Every finishing step re-encodes from pictures and so loses the sound. A step that keeps the clip's length gets the
source clip's sound back (the picture stream is copied, not encoded again); a length it cannot match is left without
sound and the caller records why. Sound is never stretched.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from src.controller.runtime_state import CancellationError, CancelToken
from src.pipeline.video import VideoEncodeCancelled, resolve_ffmpeg_executable, run_ffmpeg
from src.video.after_clip import retry_file_in_use
from src.video.container_metadata import resolve_ffprobe_executable

AUDIO_ENCODE_ARGS: tuple[str, ...] = ("-c:a", "aac", "-b:a", "192k")
#: How far the new picture's length may differ from the source's for the source's sound to still fit it.
LENGTH_TOLERANCE_SECONDS = 0.2
PROBE_TIMEOUT_SECONDS = 30.0
#: The one format clip sound and music are brought to before they are joined or mixed.
MIX_RATE = 48000
#: ``pan`` puts a mono source on both channels at its own level (the automatic upmix takes 3 dB off it);
#: a stereo source is unchanged and a surround one keeps its front and centre.
MIX_FORMAT = (
    "pan=stereo|FL=FL+FC|FR=FR+FC,"
    f"aformat=sample_fmts=fltp:sample_rates={MIX_RATE}:channel_layouts=stereo"
)


def sound_chain(source: int | None, label: str, seconds: float, start: float = 0.0) -> str:
    """One filter chain: input ``source``'s sound from ``start`` (silence for ``None``), exactly ``seconds`` long."""

    if source is None:
        head = f"anullsrc=r={MIX_RATE}:cl=stereo,{MIX_FORMAT}"
    else:
        # first_pts=0 keeps a track that starts after its picture where it was.
        head = f"[{source}:a]aresample={MIX_RATE}:async=1:first_pts=0,{MIX_FORMAT},apad"
    cut = f"start={start:.6f}:end={start + seconds:.6f}" if start else f"end={seconds:.6f}"
    return f"{head},atrim={cut},asetpts=PTS-STARTPTS[{label}]"


@dataclass(frozen=True)
class ClipStreams:
    """What one look at a clip file found."""

    has_sound: bool
    video_seconds: float | None


def probe_clip(path: str | Path) -> ClipStreams | None:
    """The clip's streams by ffprobe; ``None`` when that cannot be told (no tool, unreadable file)."""

    ffprobe = resolve_ffprobe_executable()
    if ffprobe is None or not Path(path).is_file():
        return None
    command = [
        str(ffprobe),
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,duration:format=duration",
        "-of",
        "json",
        str(path),
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_SECONDS,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        found = json.loads(completed.stdout) if completed.returncode == 0 else {}
        streams = list(found.get("streams") or [])
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        return None
    try:
        seconds = float(video.get("duration") or found["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        seconds = None
    return ClipStreams(any(s.get("codec_type") == "audio" for s in streams), seconds)


def clip_has_sound(path: str | Path) -> bool | None:
    """``True``/``False`` for a readable clip, ``None`` when it cannot be told."""

    streams = probe_clip(path)
    return None if streams is None else streams.has_sound


def restore_sound(
    source: str | Path, clip: str | Path, cancel_token: CancelToken | None = None
) -> str | None:
    """Give ``clip``, a new picture made from ``source``, the source's sound, in place.

    ``None`` when the source has no sound (``clip`` is not touched), ``""`` when the sound was put back, else why it
    was left out."""

    found = probe_clip(source)
    if found is None or not found.has_sound:
        return None
    made = probe_clip(clip)
    ffmpeg = resolve_ffmpeg_executable()
    if made is None or ffmpeg is None or not made.video_seconds or not found.video_seconds:
        return "the sound was left out: the new clip's length could not be read"
    if abs(made.video_seconds - found.video_seconds) > LENGTH_TOLERANCE_SECONDS:
        return (
            f"the sound was left out: it is {found.video_seconds:.2f} s long and the new clip "
            f"{made.video_seconds:.2f} s"
        )
    target = Path(clip)
    mixed = target.with_name(f"{target.stem}.sound{target.suffix}")
    command = [str(ffmpeg), "-v", "error", "-y", "-i", str(target), "-i", str(source)]
    command += ["-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", *AUDIO_ENCODE_ARGS]
    command += ["-t", f"{made.video_seconds + 0.001:.6f}", "-movflags", "+faststart", str(mixed)]
    try:
        completed = run_ffmpeg(
            command, cancel=None if cancel_token is None else cancel_token.is_cancelled
        )
        if completed.returncode != 0:
            return (
                f"the sound was left out: FFmpeg could not add it: {completed.stderr.strip()[:300]}"
            )
        retry_file_in_use(lambda: os.replace(mixed, target), cancel_token)
    except VideoEncodeCancelled as exc:
        raise CancellationError("video finishing cancelled") from exc
    except OSError as exc:
        return f"the sound was left out: {exc}"
    finally:
        mixed.unlink(missing_ok=True)
    return ""


__all__ = [
    "AUDIO_ENCODE_ARGS",
    "MIX_FORMAT",
    "ClipStreams",
    "clip_has_sound",
    "probe_clip",
    "restore_sound",
    "sound_chain",
]
