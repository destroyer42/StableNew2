"""Execution of a frozen Movie Clips assembly (PR-VID-ASM-332).

Only the ``movie_assembly`` stage handler calls ``run_movie_assembly``, inside ``PipelineRunner.run_njr``. A run:

1. re-hashes every frozen input and refuses if any is missing or changed (fresh runs, replays and retries alike);
2. stages each still as an EXIF-oriented RGB PNG in a private folder;
3. runs one FFmpeg command through ``run_ffmpeg`` (contained, time-bounded, cancellable): every input is fitted
   (``scale`` + ``pad``) to the target frame, resampled to the target rate (``fps``) and cut to its exact frame count
   (``tpad`` + ``trim``), neighbours are crossfaded with ``xfade`` (or joined with ``concat``), and the result goes
   through the shared BT.709 encode chain and ``VideoEncodeSettings``; an optional music track is padded or cut to
   the movie's length, set to its volume and faded out; with ``clip_audio`` each clip's own sound is cut or padded to
   its picture's frames (silence for stills and silent clips), crossfaded like the picture and mixed under a limiter;
4. publishes the file under its final name only after FFmpeg succeeded and writes a manifest next to it.

Partial files are removed on any failure or cancel. Nothing here loads a model or touches a GPU.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from src.controller.runtime_state import CancellationError, CancelToken
from src.pipeline.replay_input_verification import (
    assembly_input_checks,
    sha256_of,
    verify_inputs,
)
from src.pipeline.video import (
    ENCODE_TIMEOUT_SECONDS,
    VideoEncodeCancelled,
    VideoEncodeSettings,
    build_video_encode_args,
    build_video_encode_filter,
    resolve_ffmpeg_executable,
    run_ffmpeg,
)
from src.utils.atomic_io import atomic_write_json
from src.video.movie_assembly_models import (
    CLIP_KIND_IMAGE,
    DEFAULT_MUSIC_VOLUME_PERCENT,
    MODE_SEQUENCE,
    MOVIE_ASSEMBLY_STAGE,
    AssemblyAudio,
    AssemblyTimeline,
    MovieAssemblySpec,
    MovieAssemblySpecError,
    plan_timeline,
)

ENGINE_ID = "stablenew_assembly"
MANIFEST_SCHEMA = "stablenew.movie_assembly_manifest.v1"
AUDIO_ENCODE_ARGS = ("-c:a", "aac", "-b:a", "192k")
#: The encode bound grows with the movie (``slow`` x264 at 4K is far from real time) but always has a ceiling.
TIMEOUT_SECONDS_PER_OUTPUT_SECOND = 30.0
MAX_ENCODE_TIMEOUT_SECONDS = 4 * 3600.0
_STDERR_TAIL_CHARS = 600
#: The one format clip sound and music are brought to before they are joined or mixed.
_MIX_RATE = 48000
#: ``pan`` puts a mono source on both channels at its own level (the automatic upmix takes 3 dB off it);
#: a stereo source is unchanged and a surround one keeps its front and centre.
_MIX_FORMAT = (
    "pan=stereo|FL=FL+FC|FR=FR+FC,"
    f"aformat=sample_fmts=fltp:sample_rates={_MIX_RATE}:channel_layouts=stereo"
)
#: Holds a sum of two sources (or music turned up) just under full scale; ``latency`` keeps it in time.
_LIMITER = "alimiter=limit=0.95:level=disabled:latency=1"


class MovieAssemblyError(RuntimeError):
    """The assembly could not be produced; the message is written for the operator."""


class MovieAssemblyInputError(MovieAssemblyError):
    """A frozen input is missing or no longer matches the digest recorded at admission."""


@dataclass(frozen=True, slots=True)
class MovieAssemblyOutcome:
    output_path: Path
    manifest_path: Path
    output_sha256: str
    timeline: AssemblyTimeline


def encode_timeout_seconds(timeline: AssemblyTimeline) -> float:
    scaled = timeline.duration_seconds * TIMEOUT_SECONDS_PER_OUTPUT_SECOND
    return min(MAX_ENCODE_TIMEOUT_SECONDS, max(ENCODE_TIMEOUT_SECONDS, scaled))


def _seconds(frames: int, fps: int) -> str:
    # Microsecond precision: FFmpeg reads durations in microseconds and rescales them to the 1/fps time base with
    # rounding, so a value within half a frame of the boundary lands exactly on it.
    return f"{frames / fps:.6f}"


def _fit_chain(spec: MovieAssemblySpec) -> str:
    """Fit any input inside the target frame (aspect kept, black bars), square pixels, planar RGB for blending."""

    width, height = spec.width, spec.height
    return (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,format=gbrp"
    )


def _music_chain(
    audio: AssemblyAudio, timeline: AssemblyTimeline, input_index: int, label: str, extra: str = ""
) -> str:
    """Pad a short track with silence and cut a long one, so the music always ends with the picture."""

    end = timeline.duration_seconds
    chain = f"[{input_index}:a]apad,atrim=end={end:.6f},asetpts=PTS-STARTPTS"
    if audio.volume_percent != DEFAULT_MUSIC_VOLUME_PERCENT:
        chain += f",volume={audio.volume_percent / 100:.2f}"
    fade = min(float(audio.fade_out_seconds), end)
    if fade > 0:
        chain += f",afade=t=out:st={end - fade:.6f}:d={fade:.6f}"
    return f"{chain}{extra}[{label}]"


def _clip_sound_chains(spec: MovieAssemblySpec, timeline: AssemblyTimeline) -> list[str]:
    """Each item's sound, exactly as long as its picture, joined the way the pictures are: label ``[clips]``."""

    fps = timeline.fps
    chains: list[str] = []
    for index, (clip, frames) in enumerate(zip(spec.clips, timeline.clip_frames, strict=True)):
        length = _seconds(frames, fps)
        if clip.has_sound:
            # first_pts=0 keeps a track that starts after its picture where it was.
            source = f"[{index}:a]aresample={_MIX_RATE}:async=1:first_pts=0,{_MIX_FORMAT},apad"
        else:
            source = f"anullsrc=r={_MIX_RATE}:cl=stereo,{_MIX_FORMAT}"
        chains.append(f"{source},atrim=end={length},asetpts=PTS-STARTPTS[a{index}]")
    count = len(spec.clips)
    previous = "a0"
    if count > 1 and timeline.transition_frames == 0:
        joined = "".join(f"[a{index}]" for index in range(count))
        chains.append(f"{joined}concat=n={count}:v=0:a=1[ajoined]")
        previous = "ajoined"
    elif count > 1:
        duration = _seconds(timeline.transition_frames, fps)
        for index in range(1, count):
            chains.append(f"[{previous}][a{index}]acrossfade=d={duration}:c1=tri:c2=tri[y{index}]")
            previous = f"y{index}"
    end = f"{timeline.duration_seconds:.6f}"
    chains.append(f"[{previous}]apad,atrim=end={end},asetpts=PTS-STARTPTS[clips]")
    return chains


def _audio_chains(
    spec: MovieAssemblySpec, timeline: AssemblyTimeline, music_index: int
) -> list[str]:
    """The filter chains that end in ``[aout]``; none for a silent movie."""

    audio = spec.audio
    if not spec.clip_audio:
        if audio is None:
            return []
        loud = audio.volume_percent > DEFAULT_MUSIC_VOLUME_PERCENT
        extra = f",{_LIMITER}" if loud else ""
        return [_music_chain(audio, timeline, music_index, "aout", extra)]
    chains = _clip_sound_chains(spec, timeline)
    if audio is None:
        chains.append("[clips]anull[aout]")
    else:
        chains.append(_music_chain(audio, timeline, music_index, "music", f",{_MIX_FORMAT}"))
        chains.append(f"[clips][music]amix=inputs=2:duration=first:normalize=0,{_LIMITER}[aout]")
    return chains


def _output_args(
    spec: MovieAssemblySpec, timeline: AssemblyTimeline, output_path: Path
) -> list[str]:
    encode = VideoEncodeSettings(
        crf=spec.encode.crf, preset=spec.encode.preset, pix_fmt=spec.encode.pix_fmt
    )
    args = ["-map", "[vout]"]
    if spec.audio is not None or spec.clip_audio:
        args += ["-map", "[aout]", *AUDIO_ENCODE_ARGS, "-shortest"]
    args += build_video_encode_args(
        codec=spec.encode.codec, settings=encode, output_path=output_path, include_filter=False
    )
    return [*args, "-frames:v", str(timeline.total_frames), str(output_path)]


def _command_head(ffmpeg: Path | str) -> list[str]:
    return [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]


def _audio_input(spec: MovieAssemblySpec) -> list[str]:
    if spec.audio is None:
        return []
    return ["-protocol_whitelist", "file", "-i", spec.audio.path]


def build_slideshow_command(
    spec: MovieAssemblySpec,
    timeline: AssemblyTimeline,
    *,
    ffmpeg: Path | str,
    sources: list[Path],
    output_path: Path,
) -> list[str]:
    """One FFmpeg command for a slideshow: ``sources[i]`` is clip ``i`` (a staged still or the verified video)."""

    if len(sources) != len(spec.clips):
        raise MovieAssemblyError("every clip needs exactly one source file")
    fps = timeline.fps
    command = _command_head(ffmpeg)
    chains: list[str] = []
    fit = _fit_chain(spec)
    for index, (clip, source, frames) in enumerate(
        zip(spec.clips, sources, timeline.clip_frames, strict=True)
    ):
        command += ["-protocol_whitelist", "file"]
        if clip.kind == CLIP_KIND_IMAGE:
            command += ["-loop", "1", "-framerate", str(fps), "-t", _seconds(frames, fps)]
        command += ["-i", str(source)]
        # tpad clones the last frame so a clip that decodes a little short still fills exactly ``frames`` frames.
        chains.append(
            f"[{index}:v]{fit},fps={fps},"
            f"tpad=stop_mode=clone:stop_duration={_seconds(frames + fps, fps)},"
            f"trim=end_frame={frames},setpts=PTS-STARTPTS[v{index}]"
        )
    encode = build_video_encode_filter()
    count = len(spec.clips)
    if count == 1:
        chains.append(f"[v0]{encode}[vout]")
    elif timeline.transition_frames == 0:
        joined = "".join(f"[v{index}]" for index in range(count))
        chains.append(f"{joined}concat=n={count}:v=1:a=0,{encode}[vout]")
    else:
        previous = "v0"
        duration = _seconds(timeline.transition_frames, fps)
        for index, offset in enumerate(timeline.transition_offsets, start=1):
            label = f"x{index}"
            chains.append(
                f"[{previous}][v{index}]xfade=transition=fade:duration={duration}:"
                f"offset={_seconds(offset, fps)}[{label}]"
            )
            previous = label
        chains.append(f"[{previous}]{encode}[vout]")
    command += _audio_input(spec)
    chains += _audio_chains(spec, timeline, count)
    command += ["-filter_complex", ";".join(chains)]
    return command + _output_args(spec, timeline, output_path)


def build_sequence_command(
    spec: MovieAssemblySpec,
    timeline: AssemblyTimeline,
    *,
    ffmpeg: Path | str,
    frame_pattern: Path,
    output_path: Path,
) -> list[str]:
    """One FFmpeg command for a frame sequence: the staged, numbered frames in list order, one per frame."""

    command = _command_head(ffmpeg) + [
        "-framerate",
        str(timeline.fps),
        "-start_number",
        "0",
        "-protocol_whitelist",
        "file",
        "-i",
        str(frame_pattern),
    ]
    chains = [f"[0:v]{_fit_chain(spec)},{build_video_encode_filter()}[vout]"]
    command += _audio_input(spec)
    chains += _audio_chains(spec, timeline, 1)
    command += ["-filter_complex", ";".join(chains)]
    return command + _output_args(spec, timeline, output_path)


def verify_assembly_inputs(spec: MovieAssemblySpec, *, hash_file: Any = sha256_of) -> None:
    """Refuse when any frozen clip or the audio track is missing or changed since admission."""

    issues = verify_inputs(assembly_input_checks(spec.to_dict()), hash_file=hash_file)
    if issues:
        details = "; ".join(issue.describe() for issue in issues)
        raise MovieAssemblyInputError(
            f"Movie assembly inputs are no longer the ones that were queued: {details}"
        )


def stage_still(source: Path, target: Path) -> None:
    """Write ``source`` as an RGB PNG the way it is displayed: EXIF rotation applied, transparency over black."""

    with Image.open(source) as image:
        if _is_plain_rgb_png(image):
            _link_or_copy_still(
                source, target
            )  # already what this would write: no decode and re-encode
            return
        oriented = ImageOps.exif_transpose(image)
        if oriented.mode in ("RGBA", "LA", "PA") or "transparency" in oriented.info:
            rgba = oriented.convert("RGBA")
            frame = Image.new("RGB", rgba.size, (0, 0, 0))
            frame.paste(rgba, mask=rgba.getchannel("A"))
        else:
            frame = oriented.convert("RGB")
        frame.save(target, format="PNG", compress_level=1)


def _is_plain_rgb_png(image: Image.Image) -> bool:
    """An opaque RGB PNG with no EXIF rotation: ``stage_still`` would write the same pixels (header read only)."""

    return (
        image.format == "PNG"
        and image.mode == "RGB"
        and "transparency" not in image.info
        and not image.getexif().get(0x0112)
    )


def _link_or_copy_still(source: Path, target: Path) -> None:
    try:
        os.link(source, target)
    except OSError:
        shutil.copyfile(source, target)


def _check_cancel(cancel_token: CancelToken | None) -> None:
    if cancel_token is not None and cancel_token.is_cancelled():
        raise CancellationError("Movie assembly was cancelled")


def _unique_output_path(run_dir: Path, clip_name: str) -> Path:
    candidate = run_dir / f"{clip_name}.mp4"
    counter = 2
    while candidate.exists():
        candidate = run_dir / f"{clip_name}_{counter}.mp4"
        counter += 1
    return candidate


def _stderr_tail(stderr: str) -> str:
    text = " ".join(str(stderr or "").split())
    return text[-_STDERR_TAIL_CHARS:] or "no error output"


def _manifest_payload(
    spec: MovieAssemblySpec,
    timeline: AssemblyTimeline,
    *,
    output_path: Path,
    output_sha256: str,
    job_id: str,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema": MANIFEST_SCHEMA,
        "stage": "movie_assembly",
        "engine": ENGINE_ID,
        "job_id": job_id,
        "output_path": str(output_path),
        "output_sha256": output_sha256,
        "width": spec.width,
        "height": spec.height,
        "fps": timeline.fps,
        "total_frames": timeline.total_frames,
        "duration_seconds": round(timeline.duration_seconds, 6),
        "timeline": {
            "clip_frames": list(timeline.clip_frames),
            "transition_frames": timeline.transition_frames,
            "transition_offsets": list(timeline.transition_offsets),
        },
        "spec": spec.to_dict(),
    }
    # Caller records (a sequence's licence attestation) never replace the engine's own keys.
    payload.update({key: value for key, value in dict(extra or {}).items() if key not in payload})
    return payload


def require_ffmpeg(*, outcome: str = "") -> Path:
    """The FFmpeg executable that assembles Movie Clips; ``MovieAssemblyError`` when none resolves."""

    executable = resolve_ffmpeg_executable()
    if executable is None:
        raise MovieAssemblyError(
            " ".join(
                part
                for part in (
                    "FFmpeg was not found, so the movie cannot be assembled.",
                    outcome,
                    "Install FFmpeg or set STABLENEW_FFMPEG_PATH.",
                )
                if part
            )
        )
    return executable


def require_movie_assembly_admission(record: Any) -> None:
    """Queue twin of the FFmpeg check (N1 follow-up), so a batch is never queued only to fail after the operator left.

    Dispatch re-checks in ``run_movie_assembly``: FFmpeg can be installed or removed while the job waits.
    """

    if MOVIE_ASSEMBLY_STAGE not in tuple(getattr(record, "stage_chain_labels", ()) or ()):
        return
    try:
        require_ffmpeg(outcome="Nothing was queued.")
    except MovieAssemblyError as exc:
        raise ValueError(str(exc)) from exc


def run_movie_assembly(
    spec: MovieAssemblySpec,
    *,
    run_dir: Path,
    cancel_token: CancelToken | None = None,
    ffmpeg: Path | str | None = None,
    hash_file: Any = sha256_of,
    job_id: str = "",
    manifest_extra: Mapping[str, Any] | None = None,
    verify_inputs: bool = True,
) -> MovieAssemblyOutcome:
    """Produce the movie a frozen spec describes under ``run_dir``.

    ``verify_inputs=False`` skips the re-hash of every clip: only for a caller that froze the spec in the same call
    (VIDEO-GAPS), where that pass would read each frame a second time seconds after the freeze hashed it.

    Raises ``MovieAssemblyInputError`` for a changed input, ``CancellationError`` on cancel and ``MovieAssemblyError``
    for anything else; no partial output is left behind in any of these cases.
    """

    errors = spec.validate()
    if errors:
        raise MovieAssemblyError("The frozen movie assembly is invalid: " + "; ".join(errors))
    try:
        timeline = plan_timeline(spec)
    except MovieAssemblySpecError as exc:
        raise MovieAssemblyError(str(exc)) from exc
    _check_cancel(cancel_token)
    if verify_inputs:
        verify_assembly_inputs(spec, hash_file=hash_file)
    _check_cancel(cancel_token)
    executable = ffmpeg if ffmpeg is not None else require_ffmpeg()

    run_dir.mkdir(parents=True, exist_ok=True)
    output_path = _unique_output_path(run_dir, spec.clip_name)
    partial_path = output_path.with_name(f"{output_path.stem}.assembling{output_path.suffix}")
    manifest_path = run_dir / "manifests" / f"{output_path.stem}_movie_assembly.json"
    staging = Path(tempfile.mkdtemp(prefix=".asm_", dir=str(run_dir)))  # short: Windows MAX_PATH
    output_sha256 = ""
    published = False
    try:
        if spec.mode == MODE_SEQUENCE:
            for index, clip in enumerate(spec.clips):
                _check_cancel(cancel_token)
                stage_still(Path(clip.path), staging / f"f{index:06d}.png")
            command = build_sequence_command(
                spec,
                timeline,
                ffmpeg=executable,
                frame_pattern=staging / "f%06d.png",
                output_path=partial_path,
            )
        else:
            sources: list[Path] = []
            for index, clip in enumerate(spec.clips):
                _check_cancel(cancel_token)
                if clip.kind == CLIP_KIND_IMAGE:
                    staged = staging / f"s{index:04d}.png"
                    stage_still(Path(clip.path), staged)
                    sources.append(staged)
                else:
                    sources.append(Path(clip.path))
            command = build_slideshow_command(
                spec, timeline, ffmpeg=executable, sources=sources, output_path=partial_path
            )
        cancel = None if cancel_token is None else cancel_token.is_cancelled
        try:
            result = run_ffmpeg(
                command, timeout_seconds=encode_timeout_seconds(timeline), cancel=cancel
            )
        except VideoEncodeCancelled as exc:
            raise CancellationError("Movie assembly was cancelled") from exc
        if result.returncode != 0 or not partial_path.is_file() or partial_path.stat().st_size == 0:
            raise MovieAssemblyError(
                f"FFmpeg could not assemble the movie: {_stderr_tail(result.stderr)}"
            )
        os.replace(partial_path, output_path)
        output_sha256 = sha256_of(output_path)
        atomic_write_json(
            manifest_path,
            _manifest_payload(
                spec,
                timeline,
                output_path=output_path,
                output_sha256=output_sha256,
                job_id=job_id,
                extra=manifest_extra,
            ),
            indent=2,
        )
        published = True
    finally:
        if not published:
            partial_path.unlink(missing_ok=True)
            output_path.unlink(missing_ok=True)
            manifest_path.unlink(missing_ok=True)
        shutil.rmtree(staging, ignore_errors=True)
    return MovieAssemblyOutcome(
        output_path=output_path,
        manifest_path=manifest_path,
        output_sha256=output_sha256,
        timeline=timeline,
    )


__all__ = [
    "ENGINE_ID",
    "MANIFEST_SCHEMA",
    "MovieAssemblyError",
    "MovieAssemblyInputError",
    "MovieAssemblyOutcome",
    "build_sequence_command",
    "build_slideshow_command",
    "encode_timeout_seconds",
    "require_ffmpeg",
    "require_movie_assembly_admission",
    "run_movie_assembly",
    "stage_still",
    "verify_assembly_inputs",
]
