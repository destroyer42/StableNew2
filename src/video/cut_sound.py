"""The clips' own sound in a sequence's or storyboard take's joined movie (SOUND-REST).

The joined movie is encoded from pictures, so it has none of the sound its clips had. A :class:`SoundSpan` says which
frames of the joined cut a clip's sound belongs to; :func:`add_cut_sound` lays the spans on a track exactly as long as
the movie (silence between them) and copies the picture stream unchanged. A cut with no span is not touched, so it
stays byte for byte what it was.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.controller.runtime_state import CancellationError, CancelToken
from src.pipeline.video import VideoEncodeCancelled, resolve_ffmpeg_executable, run_ffmpeg
from src.video.after_clip import retry_file_in_use
from src.video.clip_audio import AUDIO_ENCODE_ARGS, clip_has_sound, probe_clip, sound_chain

SoundProbe = Callable[[str | Path], "bool | None"]


@dataclass(frozen=True, slots=True)
class SoundSpan:
    """Frames ``start`` to ``start + count`` of a cut play ``path``'s sound, from that file's frame ``offset``."""

    start: int
    count: int
    path: str
    sha256: str
    offset: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "count": self.count,
            "path": self.path,
            "sha256": self.sha256,
            "offset": self.offset,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SoundSpan:
        return cls(
            start=int(data["start"]),
            count=int(data["count"]),
            path=str(data["path"]),
            sha256=str(data["sha256"]),
            offset=int(data.get("offset", 0)),
        )


def span_for(
    path: str | Path,
    sha256: str,
    *,
    start: int,
    count: int,
    offset: int = 0,
    probe: SoundProbe = clip_has_sound,
) -> SoundSpan | None:
    """The span for a clip that has sound; ``None`` for a silent one, or one that cannot be read."""

    if count <= 0 or probe(path) is not True:
        return None
    return SoundSpan(start=start, count=count, path=str(path), sha256=sha256, offset=offset)


def clip_spans(spans: Sequence[SoundSpan], count: int) -> tuple[SoundSpan, ...]:
    """The spans of the first ``count`` frames."""

    return tuple(
        SoundSpan(
            item.start, min(item.count, count - item.start), item.path, item.sha256, item.offset
        )
        for item in spans
        if item.start < count
    )


def _filter(spans: Sequence[SoundSpan], fps: int, seconds: float) -> str:
    """One track: each span at its place, silence before, between and after them. Input 0 is the movie."""

    chains: list[str] = []
    labels: list[str] = []
    position = 0

    def add(source: int | None, frames: int, offset: int = 0) -> None:
        label = f"a{len(labels)}"
        chains.append(sound_chain(source, label, frames / fps, offset / fps))
        labels.append(f"[{label}]")

    for index, span in enumerate(spans, start=1):
        if span.start > position:
            add(None, span.start - position)
        add(index, span.count, span.offset)
        position = span.start + span.count
    chains.append(
        f"{''.join(labels)}concat=n={len(labels)}:v=0:a=1,apad,atrim=end={seconds:.6f},"
        "asetpts=PTS-STARTPTS[aout]"
    )
    return ";".join(chains)


def add_cut_sound(
    movie: str | Path,
    spans: Sequence[SoundSpan],
    *,
    fps: int,
    hash_file: Callable[[str | Path], str],
    cancel_token: CancelToken | None = None,
) -> dict[str, Any] | None:
    """Give ``movie`` the sound of ``spans`` (at the cut's ``fps``), in place.

    ``None`` when there is no span (the movie is not touched). Otherwise the record for the job's ledger: the spans
    used, the clips left silent because they are gone or changed, and ``left_out`` when the movie stayed silent."""

    if not spans:
        return None
    used: list[SoundSpan] = []
    missing: list[str] = []
    for span in sorted(spans, key=lambda item: item.start):
        source = Path(span.path)
        if source.is_file() and hash_file(source) == span.sha256:
            used.append(span)
        else:
            missing.append(span.path)
    record: dict[str, Any] = {"spans": [span.to_dict() for span in used]}
    if missing:
        record["missing_or_changed"] = missing
    if not used:
        record["left_out"] = "no clip with sound is still there unchanged"
        return record
    target = Path(movie)
    made = probe_clip(target)
    ffmpeg = resolve_ffmpeg_executable()
    if ffmpeg is None or made is None or not made.video_seconds:
        record["left_out"] = "the movie's length could not be read"
        return record
    mixed = target.with_name(f"{target.stem}.sound{target.suffix}")
    command = [str(ffmpeg), "-v", "error", "-nostdin", "-y", "-i", str(target)]
    for span in used:
        command += ["-protocol_whitelist", "file", "-i", span.path]
    command += ["-filter_complex", _filter(used, fps, made.video_seconds)]
    command += ["-map", "0:v:0", "-map", "[aout]", "-c:v", "copy", *AUDIO_ENCODE_ARGS]
    command += ["-movflags", "+faststart", str(mixed)]
    try:
        completed = run_ffmpeg(
            command, cancel=None if cancel_token is None else cancel_token.is_cancelled
        )
        if completed.returncode != 0:
            record["left_out"] = f"FFmpeg could not add it: {completed.stderr.strip()[-300:]}"
            return record
        retry_file_in_use(lambda: os.replace(mixed, target), cancel_token)
    except VideoEncodeCancelled as exc:
        raise CancellationError("the video sequence was cancelled") from exc
    except OSError as exc:
        record["left_out"] = str(exc)
    finally:
        mixed.unlink(missing_ok=True)
    return record


__all__ = ["SoundSpan", "add_cut_sound", "clip_spans", "span_for"]
