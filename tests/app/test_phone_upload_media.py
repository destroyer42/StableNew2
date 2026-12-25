"""PHONE-UPLOAD-PC-CHECK: untrusted bytes become a clean new file or one closed refusal code, decoded only in a child."""

from __future__ import annotations

import io
import logging
import os
import struct
import subprocess
import sys
import tempfile
import zlib
from collections.abc import Iterator
from fractions import Fraction
from pathlib import Path
from typing import Any, get_args

import numpy as np
import psutil
import pytest
from PIL import Image, PngImagePlugin

from src.app import phone_upload_media as media
from src.app.phone_upload_media import CleanMedia, UploadRefused, clean_upload
from tests.helpers.motion_library_353 import FFMPEG, FFPROBE, needs_ffmpeg

SECRET = "SECRET-NAME-AND-TEXT"


@pytest.fixture(autouse=True)
def nothing_left_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Every test, also one whose child is ended, leaves no temporary file and no process."""

    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(work))
    before = {child.pid for child in psutil.Process().children(recursive=True)}
    yield
    assert list(work.iterdir()) == []
    assert {child.pid for child in psutil.Process().children(recursive=True)} <= before


def refusal(data: bytes, purpose: Any, media_type: str, target: Path, **options: Any) -> str:
    with pytest.raises(UploadRefused) as caught:
        clean_upload(data, purpose, media_type, target, **options)
    assert str(caught.value) == caught.value.code
    assert caught.value.code in get_args(media.RefusalCode)
    assert not target.exists()
    return caught.value.code


# ---------------------------------------------------------------------------------------------------------- pictures


def picture(kind: str = "PNG", size: tuple[int, int] = (320, 256), **save: Any) -> bytes:
    image = Image.new("RGB", size, "white")
    image.paste("red", (0, 0, 40, 40))  # marks the stored top left corner
    out = io.BytesIO()
    image.save(out, kind, **save)
    return out.getvalue()


def start(data: bytes, target: Path, media_type: str = "image/png") -> CleanMedia:
    return clean_upload(data, "start_picture", media_type, target)


def test_png_becomes_a_new_png_with_the_same_pixels(tmp_path: Path) -> None:
    data = picture()
    clean = start(data, tmp_path / "out" / "clean.png")
    stored = clean.path.read_bytes()
    assert clean.media_type == "image/png" and (clean.width, clean.height) == (320, 256)
    assert clean.size == len(stored) and (clean.frames, clean.fps) == (1, None)
    assert clean.sha256 == media.hashlib.sha256(stored).hexdigest()
    assert clean.source_sha256 == media.hashlib.sha256(data).hexdigest()
    with Image.open(clean.path) as new, Image.open(io.BytesIO(data)) as old:
        assert new.mode == "RGB" and new.tobytes() == old.tobytes()
    assert [entry.name for entry in clean.path.parent.iterdir()] == ["clean.png"]


def test_metadata_is_gone_and_orientation_is_applied(tmp_path: Path) -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # shown turned a quarter clockwise
    exif[0x010E] = SECRET
    data = picture("JPEG", exif=exif, comment=SECRET.encode(), icc_profile=SECRET.encode())
    assert SECRET.encode() in data
    clean = start(data, tmp_path / "a.png", "image/jpeg")
    with Image.open(clean.path) as new:
        assert new.size == (clean.width, clean.height) == (256, 320)
        red, green, _ = new.getpixel((250, 5))  # the corner moved from top left to top right
        assert red > 200 and green < 60
        assert not new.info and not new.getexif()
    text = PngImagePlugin.PngInfo()
    text.add_text("parameters", SECRET)
    clean = start(picture(pnginfo=text), tmp_path / "b.png")
    assert SECRET.encode() not in clean.path.read_bytes()


def display_p3_profile() -> bytes:
    """A minimal Display P3 matrix profile (ICC v2, D50-adapted colorants, gamma 2.2)."""

    def xyz(x: float, y: float, z: float) -> bytes:
        return b"XYZ " + bytes(4) + struct.pack(">3i", *(round(v * 65536) for v in (x, y, z)))

    curve = b"curv" + bytes(4) + struct.pack(">IH", 1, round(2.2 * 256))
    name = b"Display P3\0"
    description = b"desc" + bytes(4) + struct.pack(">I", len(name)) + name + bytes(78)
    tags = [
        (b"desc", description),
        (b"cprt", b"text" + bytes(4) + b"none\0"),
        (b"wtpt", xyz(0.9642, 1.0, 0.8249)),
        (b"rXYZ", xyz(0.51512, 0.24120, -0.00105)),
        (b"gXYZ", xyz(0.29198, 0.69225, 0.04189)),
        (b"bXYZ", xyz(0.15710, 0.06657, 0.78407)),
        (b"rTRC", curve),
        (b"gTRC", curve),
        (b"bTRC", curve),
    ]
    offset, table, body = 128 + 4 + 12 * len(tags), b"", b""
    for tag, value in tags:
        table += tag + struct.pack(">II", offset + len(body), len(value))
        body += value + bytes(-len(value) % 4)
    header = bytearray(128)
    header[0:4] = struct.pack(">I", offset + len(body))
    header[8:12] = struct.pack(">I", 0x02100000)
    header[12:24] = b"mntrRGB XYZ "
    header[36:40] = b"acsp"
    header[68:80] = struct.pack(">3i", round(0.9642 * 65536), 65536, round(0.8249 * 65536))
    return bytes(header) + struct.pack(">I", len(tags)) + table + body


@pytest.mark.parametrize(("kind", "media_type"), [("PNG", "image/png"), ("JPEG", "image/jpeg")])
def test_a_display_p3_picture_becomes_srgb(kind: str, media_type: str, tmp_path: Path) -> None:
    out = io.BytesIO()
    image = Image.new("RGB", (320, 256), (200, 80, 60))
    image.save(out, kind, icc_profile=display_p3_profile(), quality=100)
    clean = start(out.getvalue(), tmp_path / "a.png", media_type)
    with Image.open(clean.path) as new:
        red, green, blue = new.getpixel((100, 100))
        assert "icc_profile" not in new.info
    # The same colour in sRGB numbers is about (218, 67, 47); dropping the profile would leave (200, 80, 60).
    assert red > 210 and green < 74 and blue < 55


def test_bytes_after_the_picture_are_dropped(tmp_path: Path) -> None:
    clean = start(
        picture("JPEG") + picture("JPEG") + SECRET.encode(), tmp_path / "a.png", "image/jpeg"
    )
    assert SECRET.encode() not in clean.path.read_bytes()


def test_sixteen_bit_grey_and_palette_become_rgb(tmp_path: Path) -> None:
    out = io.BytesIO()
    Image.fromarray(np.full((256, 256), 32896, np.uint16)).save(out, "PNG")
    with Image.open(start(out.getvalue(), tmp_path / "grey.png").path) as new:
        assert new.mode == "RGB" and new.getpixel((0, 0)) == (128, 128, 128)
    out = io.BytesIO()
    Image.new("RGB", (256, 256), "blue").quantize(4).save(out, "PNG")
    with Image.open(start(out.getvalue(), tmp_path / "palette.png").path) as new:
        assert new.mode == "RGB" and new.getpixel((0, 0)) == (0, 0, 255)


def test_an_animated_png_is_refused(tmp_path: Path) -> None:
    frames = [Image.new("RGB", (256, 256), color) for color in ("red", "blue")]
    out = io.BytesIO()
    frames[0].save(out, "PNG", save_all=True, append_images=frames[1:])
    assert refusal(out.getvalue(), "start_picture", "image/png", tmp_path / "a") == "not_one_frame"


@pytest.mark.parametrize(
    ("size", "allowed"),
    [((256, 256), True), ((255, 256), False), ((4096, 256), True), ((256, 4097), False)],
)
def test_picture_side_caps(size: tuple[int, int], allowed: bool, tmp_path: Path) -> None:
    data = picture(size=size)
    if allowed:
        assert start(data, tmp_path / "a.png").width == size[0]
    else:
        assert refusal(data, "start_picture", "image/png", tmp_path / "a.png") == "picture_size"


def test_largest_picture_fits_the_memory_limit(tmp_path: Path) -> None:
    clean = start(picture("JPEG", (4096, 4096)), tmp_path / "a.png", "image/jpeg")
    assert (clean.width, clean.height) == (4096, 4096)


def png_with_header(width: int, height: int, rows: bytes) -> bytes:
    def chunk(name: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def test_a_picture_bomb_is_refused_on_its_header(tmp_path: Path) -> None:
    bomb = png_with_header(60_000, 60_000, bytes(50_000_000))
    assert len(bomb) < 100_000
    assert refusal(bomb, "start_picture", "image/png", tmp_path / "a") == "picture_size"


def test_byte_caps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert (media.PICTURE_BYTES, media.VIDEO_BYTES) == (16 * 1024**2, 64 * 1024**2)
    data = picture()
    monkeypatch.setattr(media, "PICTURE_BYTES", len(data))
    start(data, tmp_path / "a.png")
    assert refusal(data + b"x", "start_picture", "image/png", tmp_path / "b") == "too_many_bytes"
    monkeypatch.setattr(media, "VIDEO_BYTES", 10)
    assert refusal(b"x" * 11, "mask_video", "video/mp4", tmp_path / "b") == "too_many_bytes"


@pytest.mark.parametrize(
    ("data", "purpose", "media_type", "code"),
    [
        (picture("JPEG"), "start_picture", "image/png", "wrong_type"),
        (picture(), "start_picture", "image/jpeg", "wrong_type"),
        (picture(), "drag_video", "video/mp4", "wrong_type"),
        (b"", "start_picture", "image/png", "wrong_type"),
        (b"\0\0\0\x18ftypheic", "drag_video", "video/mp4", "wrong_type"),
        (b"\0\0\0\x18ftypisom", "drag_video", "video/quicktime", "wrong_type"),
        (picture(), "start_picture", "video/mp4", "not_allowed"),
        (picture(), "mask_video", "image/png", "not_allowed"),
        (picture("GIF"), "start_picture", "image/gif", "not_allowed"),
        (picture(), "other", "image/png", "not_allowed"),
        (picture()[:-40], "start_picture", "image/png", "unreadable"),
        (b"\x89PNG\r\n\x1a\n" + picture("JPEG"), "start_picture", "image/png", "unreadable"),
    ],
)
def test_wrong_content(
    data: bytes, purpose: str, media_type: str, code: str, tmp_path: Path
) -> None:
    assert refusal(data, purpose, media_type, tmp_path / "a") == code


# ------------------------------------------------------------------------------------------------- the child's limits


def test_every_child_gets_every_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STABLENEW_TEST_TOKEN", SECRET)
    seen: list[tuple[Any, dict[str, Any]]] = []
    real = media.run_bounded

    def record(command: Any, **options: Any) -> Any:
        seen.append((command, options))
        return real(command, **options)

    monkeypatch.setattr(media, "run_bounded", record)
    start(picture(), tmp_path / "a.png")
    ((command, options),) = seen
    assert command[:2] == [sys.executable, "-I"]
    assert options["memory_limit_mb"] == 1024 and options["below_normal"] is True
    assert 0 < options["timeout_seconds"] <= media.PICTURE_TIME_LIMIT
    assert options["max_stdout_bytes"] == media.PICTURE_RESULT_BYTES
    assert options["env"]["CUDA_VISIBLE_DEVICES"] == "-1"
    assert "STABLENEW_TEST_TOKEN" not in options["env"]


def test_the_app_process_never_decodes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = picture()

    def never(*_: Any, **__: Any) -> None:
        raise AssertionError("decoded in the app's own process")

    monkeypatch.setattr(Image, "open", never)
    monkeypatch.setattr(PngImagePlugin.PngImageFile, "__init__", never)
    monkeypatch.setattr(media.picture_worker, "_convert", never)
    start(data, tmp_path / "a.png")


def test_a_picture_child_is_ended_at_its_time_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(media, "PICTURE_TIME_LIMIT", 0.02)
    data = picture("JPEG", (4096, 4096))
    assert refusal(data, "start_picture", "image/jpeg", tmp_path / "a") == "time_limit"


@pytest.mark.skipif(os.name != "nt", reason="the job object's limit is Windows only")
def test_a_picture_child_is_stopped_at_its_memory_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = picture("JPEG", (4096, 4096))
    monkeypatch.setattr(media, "MEMORY_LIMIT_MB", 70)
    assert refusal(data, "start_picture", "image/jpeg", tmp_path / "a") == "memory_limit"


def test_output_limit_and_cancel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    code = refusal(picture(), "start_picture", "image/png", tmp_path / "a", cancel=lambda: True)
    assert code == "cancelled" and code in media.RETRYABLE
    monkeypatch.setattr(media, "PICTURE_RESULT_BYTES", 100)
    assert refusal(picture(), "start_picture", "image/png", tmp_path / "a") == "result_too_large"


def test_a_child_that_cannot_start_is_retryable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(media.sys, "executable", str(tmp_path / "missing.exe"))
    code = refusal(picture(), "start_picture", "image/png", tmp_path / "a")
    assert code == "check_unavailable" and code in media.RETRYABLE


def test_the_child_may_only_return_a_plain_png() -> None:
    plain = picture()
    assert media._plain_png_size(plain) == (320, 256)
    text = PngImagePlugin.PngInfo()
    text.add_text("a", "b")
    for bad in (picture(pnginfo=text), plain + b"x", plain[:-12], picture("JPEG"), b""):
        with pytest.raises(UploadRefused):
            media._plain_png_size(bad)


def test_destination_is_never_replaced_and_a_failed_write_is_retryable(tmp_path: Path) -> None:
    taken = tmp_path / "taken.png"
    taken.write_bytes(b"mine")
    with pytest.raises(UploadRefused) as caught:
        start(picture(), taken)
    assert caught.value.code == "destination_exists"
    assert taken.read_bytes() == b"mine"
    with pytest.raises(UploadRefused) as caught:
        start(picture(), taken / "below-a-file.png")
    assert caught.value.code in {"write_failed", "destination_exists"}


# ------------------------------------------------------------------------------------------------------------ videos


def make(tmp_path: Path, *options: str, name: str = "source.mp4") -> bytes:
    """A small real video; ``options`` are everything between the program and the output."""

    path = tmp_path / name
    subprocess.run([str(FFMPEG), "-v", "error", "-y", *options, str(path)], check=True)
    return path.read_bytes()


def moving(size: str = "128x96", rate: str = "16", seconds: str = "1") -> list[str]:
    return ["-f", "lavfi", "-i", f"testsrc2=s={size}:r={rate}:d={seconds}"]


X264 = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]


def probe(path: Path) -> dict[str, Any]:
    command = [str(FFPROBE), "-v", "error", "-show_streams", "-show_format", "-show_chapters"]
    done = subprocess.run([*command, "-of", "json", str(path)], check=True, capture_output=True)
    return media.json.loads(done.stdout)


def raw_frames(path: Path, *options: str) -> bytes:
    command = [str(FFMPEG), "-v", "error", "-i", str(path), *options, "-f", "rawvideo", "-"]
    return subprocess.run(command, check=True, capture_output=True).stdout


@needs_ffmpeg
@pytest.mark.parametrize(
    ("name", "media_type"), [("a.mp4", "video/mp4"), ("a.mov", "video/quicktime")]
)
def test_video_keeps_only_the_picture_stream(name: str, media_type: str, tmp_path: Path) -> None:
    subtitles = tmp_path / "s.srt"
    subtitles.write_text(f"1\n00:00:00,000 --> 00:00:01,000\n{SECRET}\n", encoding="utf-8")
    chapters = tmp_path / "c.txt"
    chapters.write_text(
        f";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1\nSTART=0\nEND=1\ntitle={SECRET}\n", encoding="utf-8"
    )
    data = make(
        tmp_path,
        *moving(),
        *("-f", "lavfi", "-i", "sine=d=1", "-i", str(subtitles), "-i", str(chapters)),
        *("-map", "0:v", "-map", "1:a", "-map", "2:s", "-map_chapters", "3", *X264),
        *("-c:s", "mov_text", "-timecode", "00:00:00:00"),
        *("-metadata", f"title={SECRET}", "-metadata", f"comment={SECRET}"),
        *("-metadata:s:v", f"handler_name={SECRET}", "-metadata", "location=+52.0+004.0/"),
        name=name,
    )
    assert SECRET.encode() in data
    other = "video/mp4" if media_type == "video/quicktime" else "video/quicktime"
    assert refusal(data, "drag_video", other, tmp_path / "no") == "wrong_type"

    clean = clean_upload(data, "drag_video", media_type, tmp_path / "clean.mp4")
    assert (clean.media_type, clean.width, clean.height) == ("video/mp4", 128, 96)
    assert (clean.frames, clean.fps) == (16, Fraction(16))
    assert SECRET.encode() not in clean.path.read_bytes()
    report = probe(clean.path)
    assert [stream["codec_type"] for stream in report["streams"]] == ["video"]
    assert report["chapters"] == []
    assert set(report["format"]["tags"]) <= {"major_brand", "minor_version", "compatible_brands"}
    assert report["streams"][0]["r_frame_rate"] == report["streams"][0]["avg_frame_rate"] == "16/1"


@needs_ffmpeg
def test_video_rotation_is_applied(tmp_path: Path) -> None:
    make(tmp_path, *moving(), *X264, name="flat.mp4")
    data = make(tmp_path, "-display_rotation", "90", "-i", str(tmp_path / "flat.mp4"), "-c", "copy")
    for purpose in ("drag_video", "mask_video"):
        clean = clean_upload(data, purpose, "video/mp4", tmp_path / f"{purpose}.mp4")
        assert (clean.width, clean.height) == (96, 128)
        assert "side_data_list" not in probe(clean.path)["streams"][0]


@needs_ffmpeg
@pytest.mark.parametrize("count", [0, 2])
def test_exactly_one_video_stream(count: int, tmp_path: Path) -> None:
    sources = [*moving(), *moving(), "-f", "lavfi", "-i", "sine=d=1", "-map", "2:a"]
    data = make(tmp_path, *sources, *(["-map", "0:v", "-map", "1:v", *X264] if count else []))
    assert refusal(data, "drag_video", "video/mp4", tmp_path / "a") == "not_one_video_stream"


@needs_ffmpeg
@pytest.mark.parametrize("pixels", ["yuv420p", "yuvj420p", "yuv444p", "gbrp"])
def test_mask_is_lossless_and_opencv_reads_it(pixels: str, tmp_path: Path) -> None:
    import cv2

    encoder = "libx264rgb" if pixels == "gbrp" else "libx264"
    shape = "color=black:s=128x96:r=16:d=1,drawbox=x=30:y=20:w=41:h=33:c=white:t=fill,noise=alls=9"
    options = ["-f", "lavfi", "-i", shape, "-c:v", encoder, "-pix_fmt", pixels, "-crf", "20"]
    data = make(tmp_path, *options)
    clean = clean_upload(data, "mask_video", "video/mp4", tmp_path / "mask.mp4")
    source = raw_frames(tmp_path / "source.mp4")
    assert source and raw_frames(clean.path) == source

    def read(path: Path) -> list[np.ndarray]:
        capture = cv2.VideoCapture(str(path))
        frames = []
        while True:
            more, frame = capture.read()
            if not more:
                capture.release()
                return frames
            frames.append(frame)

    stored = read(clean.path)
    assert len(stored) == clean.frames == 16
    assert all(map(np.array_equal, stored, read(tmp_path / "source.mp4")))
    assert stored[0][30, 45].min() > 200 and stored[0][5, 5].max() < 40


@needs_ffmpeg
def test_uneven_frames_become_a_constant_rate(tmp_path: Path) -> None:
    # 48 frames at 24 a second with frames 10 to 29 missing, as a screen recorder writes a pause.
    cut = ["-vf", "select='not(between(n,10,29))'", "-fps_mode", "vfr"]
    data = make(tmp_path, *moving(rate="24", seconds="2"), *cut, *X264)
    drag = clean_upload(data, "drag_video", "video/mp4", tmp_path / "a.mp4")
    mask = clean_upload(data, "mask_video", "video/mp4", tmp_path / "b.mp4")
    assert (drag.frames, drag.fps) == (mask.frames, mask.fps) == (48, Fraction(24))


@needs_ffmpeg
@pytest.mark.parametrize(
    ("size", "rate", "seconds", "code"),
    [
        ("1920x64", "16", "0.5", None),
        ("1922x64", "16", "0.5", "video_size"),
        ("64x1922", "16", "0.5", "video_size"),
        ("64x64", "60", "0.5", None),
        ("64x64", "30000/1001", "0.5", None),
        ("64x64", "61", "0.5", "video_too_fast"),
        ("64x64", "10", "30", None),
        ("64x64", "10", "30.1", "video_too_long"),
        ("64x64", "60", "30", None),
        ("64x64", "61", "30", "video_too_many_frames"),
        ("64x64", "16", "0.0625", "video_too_short"),
    ],
)
def test_video_caps(size: str, rate: str, seconds: str, code: str | None, tmp_path: Path) -> None:
    data = make(tmp_path, *moving(size, rate, seconds), *X264)
    target = tmp_path / "a.mp4"
    if code:
        assert refusal(data, "drag_video", "video/mp4", target) == code
    else:
        clean = clean_upload(data, "drag_video", "video/mp4", target)
        assert clean.fps == Fraction(rate)


@needs_ffmpeg
def test_caps_hold_when_the_header_lies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(media, "_check_header", lambda streams: "yuv420p")
    long = make(tmp_path, *moving("64x64", "61", "30"), *X264)
    assert refusal(long, "drag_video", "video/mp4", tmp_path / "a") == "video_too_many_frames"
    wide = make(tmp_path, *moving("1922x64"), *X264)
    assert refusal(wide, "drag_video", "video/mp4", tmp_path / "a") == "video_size"


@needs_ffmpeg
def test_video_bombs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    still = ["-f", "lavfi", "-i", "color=black:s=8192x8192:r=16:d=0.5"]
    large = make(tmp_path, *still, *X264)
    assert len(large) < 1_000_000  # 1.6 GB decoded
    assert refusal(large, "drag_video", "video/mp4", tmp_path / "a") == "video_size"
    many = make(tmp_path, "-f", "lavfi", "-i", "color=black:s=64x64:r=1000:d=20", *X264)
    assert refusal(many, "mask_video", "video/mp4", tmp_path / "a") == "video_too_many_frames"
    monkeypatch.setattr(media, "VIDEO_RESULT_BYTES", 20_000)
    noisy = make(tmp_path, *moving("640x480"), *X264)
    assert refusal(noisy, "mask_video", "video/mp4", tmp_path / "a") == "result_too_large"


@needs_ffmpeg
@pytest.mark.parametrize("transfer", ["smpte2084", "arib-std-b67"])
def test_an_hdr_clip_is_refused(transfer: str, tmp_path: Path) -> None:
    # The tags go on the frames: given as output options alone, ProRes writes "unknown".
    tags = f"setparams=color_primaries=bt2020:color_trc={transfer}:colorspace=bt2020nc"
    steps = ("-vf", f"{tags},format=yuv422p10le", "-c:v", "prores_ks")
    data = make(tmp_path, *moving(), *steps, name="a.mov")
    assert refusal(data, "drag_video", "video/quicktime", tmp_path / "a") == "video_hdr"


@needs_ffmpeg
def test_codec_container_and_damage(tmp_path: Path) -> None:
    ffv1 = make(tmp_path, *moving(), "-c:v", "ffv1", "-strict", "-2")
    assert refusal(ffv1, "mask_video", "video/mp4", tmp_path / "a") == "video_unsupported"
    deep = make(tmp_path, *moving(), "-c:v", "prores_ks", name="a.mov")
    assert refusal(deep, "mask_video", "video/quicktime", tmp_path / "a") == "video_unsupported"
    clean_upload(deep, "drag_video", "video/quicktime", tmp_path / "ok.mp4")
    good = make(tmp_path, *moving(), *X264)
    assert refusal(good[:400], "drag_video", "video/mp4", tmp_path / "a") == "unreadable"
    matroska = make(tmp_path, *moving(), *X264, name="a.mkv")
    disguised = b"\0\0\0\x14ftypisom\0\0\0\0isom" + matroska
    assert refusal(disguised, "drag_video", "video/mp4", tmp_path / "a") in {
        "unreadable",
        "not_one_video_stream",
    }


@needs_ffmpeg
def test_a_playlist_is_never_followed(tmp_path: Path) -> None:
    make(tmp_path, *moving(), *X264, name="other.mp4")
    playlist = f"ffconcat version 1.0\nfile '{(tmp_path / 'other.mp4').as_posix()}'\n".encode()
    for data in (playlist, b"\0\0\0\x14ftypisom\0\0\0\0isom" + playlist):
        code = refusal(data, "drag_video", "video/mp4", tmp_path / "a")
        assert code in {"wrong_type", "unreadable", "not_one_video_stream"}


@needs_ffmpeg
def test_a_video_child_is_ended_at_its_time_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = make(tmp_path, *moving("1280x720", "30", "10"), *X264)
    real = media._measure

    def then_hurry(children: Any, *args: Any) -> Any:
        timing = real(children, *args)
        children._deadline = media.time.monotonic() + 0.3  # ends the encoder while it writes
        return timing

    monkeypatch.setattr(media, "_measure", then_hurry)
    assert refusal(data, "mask_video", "video/mp4", tmp_path / "a") == "time_limit"


@needs_ffmpeg
@pytest.mark.skipif(os.name != "nt", reason="the job object's limit is Windows only")
def test_a_video_child_is_stopped_at_its_memory_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = make(tmp_path, *moving("1920x1080", "16", "0.5"), *X264)
    real = media._measure

    def then_shrink(*args: Any) -> Any:
        timing = real(*args)
        monkeypatch.setattr(media, "MEMORY_LIMIT_MB", 120)
        return timing

    monkeypatch.setattr(media, "_measure", then_shrink)
    assert refusal(data, "mask_video", "video/mp4", tmp_path / "a") == "memory_limit"


@needs_ffmpeg
def test_nothing_about_the_file_is_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    data = make(tmp_path, *moving(), *X264, "-metadata", f"title={SECRET}")
    clean_upload(data, "drag_video", "video/mp4", tmp_path / f"{SECRET}.mp4")
    refusal(data[:400], "drag_video", "video/mp4", tmp_path / f"{SECRET}-2.mp4")
    assert SECRET not in caplog.text and "moov" not in caplog.text
