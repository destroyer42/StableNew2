"""``image_size`` is read on the Tk thread when a source is shown: it answers from the file's header, without decoding
the pixels (Pillow's PNG ``getexif`` does, which stalled the window for seconds), and answers what decoding would."""

from __future__ import annotations

import io
import struct
import zlib

import pytest
from PIL import Image, PngImagePlugin

from src.video.workflow_warnings import image_size

ORIENTATION = 0x0112
XMP = '<x:xmpmeta><rdf:Description tiff:Orientation="6"/></x:xmpmeta>'


def _exif(orientation: int) -> bytes:
    exif = Image.Exif()
    exif[ORIENTATION] = orientation
    return exif.tobytes().removeprefix(b"Exif\x00\x00")


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def _text(keyword: str, value: str) -> bytes:
    return _chunk(b"tEXt", keyword.encode() + b"\x00" + value.encode())


def _raw_profile(orientation: int) -> str:
    data = b"Exif\x00\x00" + _exif(orientation)
    return f"\nexif\n{len(data):8d}\n{data.hex()}\n"


def _png(before: bytes = b"", after: bytes = b"") -> bytes:
    """A 40 x 24 PNG with extra chunks right after its header, or right before its end."""

    out = io.BytesIO()
    info = PngImagePlugin.PngInfo()
    info.add_text("parameters", "a prompt")
    Image.new("RGB", (40, 24), "navy").save(out, "PNG", pnginfo=info)
    data = out.getvalue()
    return data[:33] + before + data[33:-12] + after + data[-12:]


PNGS = {
    "plain": (_png(), (40, 24)),
    "text after the pixels": (_png(after=_text("parameters", "late")), (40, 24)),
    "exif first": (_png(before=_chunk(b"eXIf", _exif(6))), (24, 40)),
    "exif last": (_png(after=_chunk(b"eXIf", _exif(6))), (24, 40)),
    "upside down": (_png(before=_chunk(b"eXIf", _exif(3))), (40, 24)),
    "xmp first": (_png(before=_text("XML:com.adobe.xmp", XMP)), (24, 40)),
    "xmp last": (_png(after=_text("XML:com.adobe.xmp", XMP)), (24, 40)),
    "raw profile first": (_png(before=_text("Raw profile type exif", _raw_profile(8))), (24, 40)),
    "raw profile last": (_png(after=_text("Raw profile type exif", _raw_profile(8))), (24, 40)),
    "cut short": (_png()[:60], None),
}


def _decoded(path) -> tuple[int, int] | None:
    """The size as it was read before: from Pillow's own ``getexif``, whatever that has to load."""

    try:
        with Image.open(path) as image:
            width, height = image.size
            if int(image.getexif().get(ORIENTATION, 1) or 1) >= 5:
                width, height = height, width
    except (OSError, ValueError, SyntaxError):
        return None
    return width, height


@pytest.mark.parametrize("name", PNGS)
def test_a_png_is_measured_as_decoding_it_would(tmp_path, name):
    data, expected = PNGS[name]
    path = tmp_path / "source.png"
    path.write_bytes(data)

    assert image_size(str(path)) == _decoded(path) == expected


@pytest.mark.parametrize("name", ["plain", "text after the pixels", "exif first", "xmp first"])
def test_an_ordinary_png_is_measured_without_decoding_its_pixels(tmp_path, monkeypatch, name):
    data, expected = PNGS[name]
    path = tmp_path / "source.png"
    path.write_bytes(data)

    def decode(_self):
        raise AssertionError("the pixels were decoded")

    monkeypatch.setattr(PngImagePlugin.PngImageFile, "load", decode)

    assert image_size(str(path)) == expected


def test_a_turned_jpeg_is_measured_turned(tmp_path):
    path = tmp_path / "source.jpg"
    Image.new("RGB", (40, 24)).save(path, "JPEG", exif=b"Exif\x00\x00" + _exif(6))

    assert image_size(str(path)) == _decoded(path) == (24, 40)
