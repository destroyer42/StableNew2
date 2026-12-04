"""PHONE-MOTION PM-3: the still a follow starts from, taken from a published clip (``review.clip_frames``).

Real FFmpeg on clips of a few KB (ten solid grey frames, so a frame is told from its neighbours by its grey), and a stub
for the job repository. Nothing here touches Comfy, a GPU or the network.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from src.app.review_gateway_sources import _is_working
from src.pipeline.video import resolve_ffmpeg_executable
from src.review import clip_frames
from src.review.clip_frames import (
    PICK_AT,
    PICK_LAST,
    SOURCE_DECODED,
    SOURCE_RECORDED,
    ClipFrameError,
    clip_still,
    decode_frame,
    kept_path,
)
from src.video.container_metadata import resolve_ffprobe_executable

FFMPEG = resolve_ffmpeg_executable()
pytestmark = pytest.mark.skipif(
    FFMPEG is None or resolve_ffprobe_executable() is None,
    reason="FFmpeg/FFprobe are not installed",
)
FRAMES = 10
FPS = 10
JOB = "job-1"


def _grey(n: int) -> int:
    return 20 + n * 22


def _clip(folder: Path) -> Path:
    """Ten frames of a flat grey that brightens by frame, at 10 frames a second."""

    frames = folder / "frames"
    frames.mkdir(parents=True)
    for n in range(FRAMES):
        Image.new("RGB", (64, 64), (_grey(n),) * 3).save(frames / f"f{n:02d}.png")
    clip = folder / "clip.mp4"
    command = [
        str(FFMPEG), "-v", "error", "-y", "-framerate", str(FPS), "-i", str(frames / "f%02d.png"),
        "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "12", str(clip),
    ]  # fmt: skip
    subprocess.run(command, check=True, capture_output=True, timeout=120)
    return clip


def _level(path: Path) -> float:
    with Image.open(path) as image:
        pixels = image.convert("L").resize((1, 1))
        return float(pixels.getpixel((0, 0)))


def _frame_of(level: float) -> int:
    return min(range(FRAMES), key=lambda n: abs(_grey(n) - level))


def _repository(
    clip: Path, frames: list[Path], *, manifest: Path | None = None, primary: Path | None = None
):
    artifact = {
        "primary_path": str(primary or clip),
        "frame_paths": [str(path) for path in frames],
        "manifest_paths": [str(manifest)] if manifest else [],
    }
    job = SimpleNamespace(result={"metadata": {"video_workflow_artifact": artifact}})
    return SimpleNamespace(get_job_model=lambda job_id: job if job_id == JOB else None)


@pytest.fixture
def made(tmp_path: Path) -> tuple[Path, Path]:
    """``(the Output root, the clip)``."""

    root = tmp_path / "output"
    return root, _clip(root / "run")


def test_the_last_frame_of_a_clip_with_no_job_is_decoded_from_the_published_video(made) -> None:
    root, clip = made

    still = clip_still(root, clip, pick=PICK_LAST)

    assert still.source == SOURCE_DECODED and still.pick == PICK_LAST and still.job_id == ""
    assert _frame_of(_level(still.path)) == FRAMES - 1


@pytest.mark.parametrize("frame", [0, 3, 7])
def test_the_frame_at_a_time_is_the_frame_on_screen(made, frame: int) -> None:
    root, clip = made

    still = clip_still(root, clip, pick=PICK_AT, at_seconds=frame / FPS, fps=FPS)

    assert still.source == SOURCE_DECODED and still.seconds == pytest.approx(frame / FPS)
    assert _frame_of(_level(still.path)) == frame


def test_a_time_without_a_frame_rate_still_finds_the_frame(made) -> None:
    root, clip = made

    still = clip_still(root, clip, pick=PICK_AT, at_seconds=0.5)

    assert _frame_of(_level(still.path)) == 5


@pytest.mark.parametrize("seconds", [None, -1.0])
def test_a_frame_that_is_not_asked_for_is_refused(made, seconds) -> None:
    root, clip = made

    with pytest.raises(ClipFrameError) as refused:
        clip_still(root, clip, pick=PICK_AT, at_seconds=seconds)

    assert refused.value.code == "bad_time"


def test_the_recorded_last_frame_is_used_when_the_clip_is_what_the_job_generated(
    made, tmp_path
) -> None:
    root, clip = made
    generated = [tmp_path / f"gen{n}.png" for n in range(FRAMES)]
    for n, path in enumerate(generated):
        Image.new("RGB", (64, 64), (200, 10 + n, 10)).save(
            path
        )  # unlike the video, so the source is told
    repository = _repository(clip, generated)

    still = clip_still(root, clip, pick=PICK_LAST, job_id=JOB, repository=repository)

    assert still.source == SOURCE_RECORDED and still.job_id == JOB
    assert still.sha256 == hashlib.sha256(generated[-1].read_bytes()).hexdigest()
    assert still.path.read_bytes() == generated[-1].read_bytes()


def test_a_recorded_frame_that_is_not_a_png_is_kept_as_a_lossless_png(made, tmp_path) -> None:
    root, clip = made
    frame = tmp_path / "gen.webp"
    Image.new("RGB", (64, 64), (200, 30, 10)).save(frame, lossless=True)

    still = clip_still(root, clip, job_id=JOB, repository=_repository(clip, [frame]))

    assert still.source == SOURCE_RECORDED and still.path.suffix == ".png"
    with Image.open(still.path) as image:
        assert image.format == "PNG" and image.convert("RGB").getpixel((3, 3)) == (200, 30, 10)


def test_a_smoothed_clip_is_not_what_the_job_generated_so_it_is_decoded(made, tmp_path) -> None:
    root, clip = made
    frame = tmp_path / "gen.png"
    Image.new("RGB", (64, 64), (200, 10, 10)).save(frame)
    manifest = tmp_path / "backend.json"
    manifest.write_text(json.dumps({"interpolation": {"multiplier": 2}}), encoding="utf-8")

    still = clip_still(
        root, clip, job_id=JOB, repository=_repository(clip, [frame], manifest=manifest)
    )

    assert still.source == SOURCE_DECODED
    assert _frame_of(_level(still.path)) == FRAMES - 1


def test_a_clip_that_is_not_the_jobs_primary_output_is_decoded(made, tmp_path) -> None:
    root, clip = made
    frame = tmp_path / "gen.png"
    Image.new("RGB", (64, 64), (200, 10, 10)).save(frame)
    other = tmp_path / "elsewhere.mp4"

    still = clip_still(root, clip, job_id=JOB, repository=_repository(clip, [frame], primary=other))

    assert still.source == SOURCE_DECODED


def test_a_job_with_no_recorded_frames_is_decoded(made) -> None:
    root, clip = made

    still = clip_still(root, clip, job_id=JOB, repository=_repository(clip, []))

    assert still.source == SOURCE_DECODED


def test_a_repository_that_fails_is_never_a_failure_of_the_still(made) -> None:
    root, clip = made

    def broken(_job_id: str):
        raise RuntimeError("database is locked: C:\\private\\jobs.sqlite3")

    still = clip_still(root, clip, job_id=JOB, repository=SimpleNamespace(get_job_model=broken))

    assert still.source == SOURCE_DECODED


def test_the_published_clip_is_never_changed(made) -> None:
    root, clip = made
    before = hashlib.sha256(clip.read_bytes()).hexdigest()
    listing = sorted(path.name for path in clip.parent.iterdir())

    clip_still(root, clip, pick=PICK_LAST)
    clip_still(root, clip, pick=PICK_AT, at_seconds=0.3, fps=FPS)

    assert hashlib.sha256(clip.read_bytes()).hexdigest() == before
    assert sorted(path.name for path in clip.parent.iterdir()) == listing


def test_the_still_is_kept_once_by_its_digest_where_the_phone_never_lists_it(made) -> None:
    root, clip = made

    first = clip_still(root, clip)
    mtime = first.path.stat().st_mtime_ns
    second = clip_still(root, clip)

    assert first.path == second.path == kept_path(root, first.sha256)
    assert first.sha256 == hashlib.sha256(first.path.read_bytes()).hexdigest()
    assert first.path.stat().st_mtime_ns == mtime, "a picture already there is not written again"
    relative = first.path.relative_to(root).parts
    assert relative[:2] == ("continue_frames", "follow")
    assert _is_working(relative), "a working folder: the review gateway publishes no item from it"
    assert not list(first.path.parent.glob("part-*")), "no half-written file is left"


def test_a_file_that_is_not_a_video_is_a_closed_failure_with_no_path(tmp_path) -> None:
    root = tmp_path / "output"
    junk = root / "run" / "not-a-video.mp4"
    junk.parent.mkdir(parents=True)
    junk.write_bytes(b"this is not a video at all" * 20)

    with pytest.raises(ClipFrameError) as failed:
        clip_still(root, junk)

    assert failed.value.code == "frame_unavailable"
    assert str(tmp_path) not in str(failed.value) and "junk" not in str(failed.value)
    assert not (root / "continue_frames").exists()


def test_a_missing_ffmpeg_is_a_closed_failure(made, monkeypatch) -> None:
    _root, clip = made
    monkeypatch.setattr(clip_frames, "resolve_ffmpeg_executable", lambda: None)

    with pytest.raises(ClipFrameError) as failed:
        decode_frame(clip, PICK_LAST)

    assert failed.value.code == "ffmpeg_unavailable"


def test_a_cancelled_decode_says_so(made) -> None:
    _root, clip = made
    stop = threading.Event()
    stop.set()

    with pytest.raises(ClipFrameError) as failed:
        decode_frame(clip, PICK_LAST, cancel=stop)

    assert failed.value.code in {"cancelled", "frame_unavailable"}
