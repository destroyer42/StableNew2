"""CLIP-REVIEW CR-4: a frame the owner chose from a clip, kept as a new picture (``review.clip_frames.keep_frame``).

Real FFmpeg on clips of a few KB (ten solid grey frames at ten frames a second, so a frame is told from its neighbours by
its grey), and a stub for the job repository. Nothing here touches Comfy, a GPU or the network.
"""

from __future__ import annotations

import hashlib
import json
import threading
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from src.pipeline.video import resolve_ffmpeg_executable
from src.review.clip_frames import (
    LINEAGE_KEY,
    SOURCE_DECODED,
    SOURCE_RECORDED,
    STILLS_FOLDER,
    ClipFrameError,
    frame_number,
    frame_path,
    keep_frame,
    read_lineage,
    usable_recorded_frame,
)
from src.video.container_metadata import resolve_ffprobe_executable
from tests.review.test_clip_frames import (
    FPS,
    FRAMES,
    JOB,
    _clip,
    _frame_of,
    _level,
    _repository,
)

RATE = Fraction(FPS)
SHA = "ab" * 32
# The hosted runner has no FFmpeg (the CI-parity gate hides it too): what decodes a real clip is skipped there.
NO_FFMPEG = resolve_ffmpeg_executable() is None or resolve_ffprobe_executable() is None
needs_ffmpeg = pytest.mark.skipif(NO_FFMPEG, reason="FFmpeg/FFprobe are not installed")


@pytest.fixture
def made(tmp_path: Path) -> tuple[Path, Path, str]:
    """``(the Output root, the clip, the clip's SHA-256)``."""

    if NO_FFMPEG:
        pytest.skip("FFmpeg/FFprobe are not installed")
    root = tmp_path / "output"
    clip = _clip(root / "run")
    return root, clip, hashlib.sha256(clip.read_bytes()).hexdigest()


def _generated(folder: Path, *, count: int = FRAMES, workflow: bool = False) -> list[Path]:
    """The frames a job recorded: a colour the video does not have, so the source of a picture can be told."""

    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for n in range(count):
        path = folder / f"gen_{n:05d}_.png"
        info = PngInfo()
        if workflow:
            info.add_text("workflow", json.dumps({"private": "C:/models/secret.safetensors"}))
        Image.new("RGB", (64, 64), (200, 10 + n, 10)).save(path, pnginfo=info)
        paths.append(path)
    return paths


# -- which frame -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "seconds, frame",
    [
        (0, 0),
        (0.04, 0),
        (0.05, 1),  # the nearest frame, a tie to the later one
        (0.34, 3),
        (0.36, 4),
        (0.9, 9),
        (1.0, 9),  # paused where the clip stopped: its last frame
    ],
)
def test_a_paused_time_is_rounded_to_the_nearest_frame(seconds: float, frame: int) -> None:
    assert frame_number(seconds, RATE, FRAMES) == frame


@pytest.mark.parametrize("seconds, code", [(1.2, "time_outside"), (-0.1, "bad_time")])
def test_a_time_outside_the_clip_is_refused_by_code(seconds: float, code: str) -> None:
    with pytest.raises(ClipFrameError) as refused:
        frame_number(seconds, RATE, FRAMES)

    assert refused.value.code == code


def test_a_fractional_frame_rate_is_exact() -> None:
    rate = Fraction(30000, 1001)  # 29.97: 30 frames last 1.001 s

    assert frame_number(1.0, rate, 30) == 30 - 1
    assert frame_number(0.5, rate, 30) == 15


# -- the picture and its lineage -------------------------------------------------------------------------------------


def test_a_frame_is_kept_as_a_new_png_that_says_where_it_came_from(made) -> None:
    root, clip, sha = made

    kept = keep_frame(root, clip, artifact_sha256=sha, frame=3, rate=RATE, job_id=JOB)

    assert kept.written and kept.source == SOURCE_DECODED
    assert kept.path == frame_path(root, sha, 3)
    assert kept.path.relative_to(root).as_posix() == f"{STILLS_FOLDER}/{sha[:16]}_frame000003.png"
    assert _frame_of(_level(kept.path)) == 3
    assert (kept.width, kept.height) == (64, 64)
    assert read_lineage(kept.path) == {
        "v": 1,
        "job_id": JOB,
        "artifact_sha256": sha,
        "frame": 3,
        "source": SOURCE_DECODED,
    }
    assert kept.lineage.job_id == JOB and kept.lineage.frame == 3
    with Image.open(kept.path) as image:
        assert image.format == "PNG" and set(image.text) == {LINEAGE_KEY}
    assert not list(kept.path.parent.glob("part-*")), "no half-written file is left"


def test_the_last_frame_is_the_clips_final_one(made) -> None:
    root, clip, sha = made

    kept = keep_frame(root, clip, artifact_sha256=sha, frame=FRAMES - 1, rate=RATE, last=True)

    assert _frame_of(_level(kept.path)) == FRAMES - 1
    assert (
        read_lineage(kept.path)["job_id"] == ""
    )  # no job is claimed that the evidence cannot prove


def test_asking_again_finds_the_picture_and_writes_nothing(made) -> None:
    root, clip, sha = made

    first = keep_frame(root, clip, artifact_sha256=sha, frame=4, rate=RATE, job_id=JOB)
    stamp = first.path.stat().st_mtime_ns
    second = keep_frame(root, clip, artifact_sha256=sha, frame=4, rate=RATE, job_id=JOB)
    third = keep_frame(root, clip, artifact_sha256=sha, frame=4, rate=RATE, last=False, job_id="")

    assert first.written and not second.written and not third.written
    assert first.path == second.path == third.path
    assert second.source == first.source and (second.width, second.height) == (64, 64)
    assert first.path.stat().st_mtime_ns == stamp
    assert [path.name for path in first.path.parent.iterdir()] == [first.path.name], (
        "one file per frame"
    )
    assert keep_frame(root, clip, artifact_sha256=sha, frame=5, rate=RATE).path != first.path


def test_the_clip_is_never_changed(made) -> None:
    root, clip, sha = made
    listing = sorted(path.name for path in clip.parent.iterdir())

    keep_frame(root, clip, artifact_sha256=sha, frame=2, rate=RATE)
    keep_frame(root, clip, artifact_sha256=sha, frame=FRAMES - 1, rate=RATE, last=True)

    assert hashlib.sha256(clip.read_bytes()).hexdigest() == sha
    assert sorted(path.name for path in clip.parent.iterdir()) == listing


# -- the recorded frame ----------------------------------------------------------------------------------------------


def test_the_recorded_frame_is_used_when_the_clip_is_what_the_job_generated(made, tmp_path) -> None:
    root, clip, sha = made
    generated = _generated(tmp_path / "gen")
    repository = _repository(clip, generated)

    recorded = usable_recorded_frame(repository, JOB, clip, 6, FRAMES)
    kept = keep_frame(
        root, clip, artifact_sha256=sha, frame=6, rate=RATE, job_id=JOB, recorded=recorded
    )

    assert recorded == generated[6]
    assert kept.source == SOURCE_RECORDED
    with Image.open(kept.path) as image:
        assert image.convert("RGB").getpixel((5, 5)) == (
            200,
            16,
            10,
        )  # the generated pixels, not the video's
    assert read_lineage(kept.path)["source"] == SOURCE_RECORDED


def test_an_engines_embedded_workflow_is_not_carried_into_the_picture(made, tmp_path) -> None:
    root, clip, sha = made
    generated = _generated(tmp_path / "gen", workflow=True)
    with Image.open(generated[2]) as image:
        assert "workflow" in image.text  # the recorded frame has it

    kept = keep_frame(
        root, clip, artifact_sha256=sha, frame=2, rate=RATE, job_id=JOB, recorded=generated[2]
    )

    with Image.open(kept.path) as image:
        assert set(image.text) == {LINEAGE_KEY}
    assert "secret" not in kept.path.read_bytes().decode("latin-1")


def test_a_frame_the_clean_up_recycled_is_decoded_instead(made, tmp_path) -> None:
    _root, clip, _sha = made
    generated = _generated(tmp_path / "gen")
    generated[4].unlink()  # the 7-day clean-up keeps a clip's first and last frames only

    repository = _repository(clip, generated)

    assert usable_recorded_frame(repository, JOB, clip, 4, FRAMES) is None
    assert usable_recorded_frame(repository, JOB, clip, 0, FRAMES) == generated[0]
    assert usable_recorded_frame(repository, JOB, clip, FRAMES - 1, FRAMES) == generated[-1]


def test_recorded_frames_that_are_not_the_clips_are_never_used(made, tmp_path) -> None:
    _root, clip, _sha = made
    manifest = tmp_path / "backend.json"
    manifest.write_text(json.dumps({"interpolation": {"multiplier": 2}}), encoding="utf-8")

    smoothed = _repository(clip, _generated(tmp_path / "a"), manifest=manifest)
    shorter = _repository(clip, _generated(tmp_path / "b", count=FRAMES - 3))
    elsewhere = _repository(clip, _generated(tmp_path / "c"), primary=tmp_path / "other.mp4")

    for repository in (smoothed, shorter, elsewhere):
        assert usable_recorded_frame(repository, JOB, clip, 3, FRAMES) is None
    assert usable_recorded_frame(shorter, "another-job", clip, 3, FRAMES) is None
    assert usable_recorded_frame(None, JOB, clip, 3, FRAMES) is None
    assert usable_recorded_frame(shorter, "", clip, 3, FRAMES) is None


def test_a_repository_that_fails_is_a_decode_never_a_failure(made) -> None:
    _root, clip, _sha = made

    def broken(_job_id: str):
        raise RuntimeError("database is locked: C:\\private\\jobs.sqlite3")

    assert (
        usable_recorded_frame(SimpleNamespace(get_job_model=broken), JOB, clip, 3, FRAMES) is None
    )


# -- what goes wrong ----------------------------------------------------------------------------------------------


@needs_ffmpeg
def test_a_file_that_is_not_a_video_is_a_closed_failure_that_leaves_nothing(tmp_path) -> None:
    root = tmp_path / "output"
    junk = root / "run" / "not-a-video.mp4"
    junk.parent.mkdir(parents=True)
    junk.write_bytes(b"this is not a video at all" * 20)

    with pytest.raises(ClipFrameError) as failed:
        keep_frame(root, junk, artifact_sha256=SHA, frame=1, rate=RATE)

    assert failed.value.code == "frame_unavailable"
    assert str(tmp_path) not in str(failed.value)
    assert not frame_path(root, SHA, 1).exists()


def test_a_cancelled_extraction_leaves_nothing(made) -> None:
    root, clip, sha = made
    stop = threading.Event()
    stop.set()

    with pytest.raises(ClipFrameError) as failed:
        keep_frame(root, clip, artifact_sha256=sha, frame=3, rate=RATE, cancel=stop)

    assert failed.value.code in {"cancelled", "frame_unavailable"}
    assert not frame_path(root, sha, 3).exists()


def test_a_picture_that_cannot_be_read_back_is_refused_not_trusted(made) -> None:
    root, clip, sha = made
    target = frame_path(root, sha, 3)
    target.parent.mkdir(parents=True)
    target.write_bytes(b"not a png")

    with pytest.raises(ClipFrameError) as failed:
        keep_frame(root, clip, artifact_sha256=sha, frame=3, rate=RATE)

    assert failed.value.code == "frame_unavailable"


def test_a_picture_that_is_not_a_kept_frame_has_no_lineage(tmp_path) -> None:
    plain = tmp_path / "plain.png"
    Image.new("RGB", (4, 4), "red").save(plain)

    assert read_lineage(plain) is None
    assert read_lineage(tmp_path / "missing.png") is None
