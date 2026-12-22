"""PHONE-UPLOAD: does an upload look like what it says it is? Structure only, with bounded reads and no decoder.

A filter, not proof of type: the PC decodes the file in a bounded child and decides (``src/app/phone_upload_media.py``,
whose refusal codes these are). Nothing here parses more than a PNG or JPEG header and the top-level boxes of an MP4.
"""

from __future__ import annotations

import struct
import zlib
from typing import BinaryIO

PICTURE_MIN_SIDE = 256
PICTURE_MAX_SIDE = 4096
#: JPEG segments before the picture size, and top-level MP4 boxes: far more than a real file has.
MAX_PARTS = 1000

_PNG = bytes.fromhex("89504e470d0a1a0a")
#: Start-of-frame markers: C0 to CF without the tables C4, C8 and CC.
_FRAMES = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
_STILL_BRANDS = frozenset(
    {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1", b"avif", b"avis"}
)


class BadUpload(Exception):
    """``code`` is the whole message; it is safe to log and to show."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def check(stream: BinaryIO, size: int, media_type: str) -> None:
    """Raise ``BadUpload`` unless the ``size`` bytes of ``stream`` have the structure of ``media_type``."""

    if media_type == "image/png":
        _side_limits(*_png_size(stream))
    elif media_type == "image/jpeg":
        _side_limits(*_jpeg_size(stream))
    else:
        _boxes(stream, size, quicktime=media_type == "video/quicktime")


def _side_limits(width: int, height: int) -> None:
    if min(width, height) < PICTURE_MIN_SIDE or max(width, height) > PICTURE_MAX_SIDE:
        raise BadUpload("picture_size")


def _exactly(stream: BinaryIO, count: int) -> bytes:
    data = stream.read(count)
    if len(data) != count:
        raise BadUpload("unreadable")
    return data


def _png_size(stream: BinaryIO) -> tuple[int, int]:
    if stream.read(8) != _PNG:
        raise BadUpload("wrong_type")
    header = _exactly(
        stream, 25
    )  # the first chunk is always IHDR: length, name, 13 bytes, checksum
    length, name = struct.unpack(">I4s", header[:8])
    if length != 13 or name != b"IHDR" or zlib.crc32(header[4:21]) != int.from_bytes(header[21:]):
        raise BadUpload("unreadable")
    width, height = struct.unpack(">II", header[8:16])
    return width, height


def _jpeg_size(stream: BinaryIO) -> tuple[int, int]:
    if stream.read(2) != b"\xff\xd8":
        raise BadUpload("wrong_type")
    for _part in range(MAX_PARTS):
        lead, marker = _exactly(stream, 2)
        if lead != 0xFF:
            raise BadUpload("unreadable")
        if marker == 0xFF:  # a fill byte: the marker is still to come
            stream.seek(-1, 1)
            continue
        if marker in (0x00, 0x01, 0xDA) or 0xD0 <= marker <= 0xD9:
            raise BadUpload("unreadable")  # picture data, or an end, before any size
        length = int.from_bytes(_exactly(stream, 2))
        if marker in _FRAMES:
            if length < 8:
                raise BadUpload("unreadable")
            _precision, height, width = struct.unpack(">BHH", _exactly(stream, 5))
            return width, height
        if length < 2:
            raise BadUpload("unreadable")
        stream.seek(length - 2, 1)
    raise BadUpload("unreadable")


def _boxes(stream: BinaryIO, total: int, *, quicktime: bool) -> None:
    """Walk the top-level boxes: ``ftyp`` first with a fitting brand, one ``moov``, and every box inside the file."""

    at = movies = 0
    for part in range(MAX_PARTS):
        if at == total:
            break
        stream.seek(at)
        header = stream.read(16)
        if part == 0:
            brand = header[8:12]
            if header[4:8] != b"ftyp" or brand in _STILL_BRANDS:
                raise BadUpload("wrong_type")
            if (brand == b"qt  ") != quicktime:
                raise BadUpload("wrong_type")
        if len(header) < 8:
            raise BadUpload("unreadable")
        length, smallest = int.from_bytes(header[:4]), 8
        if length == 1:  # a 64-bit length follows the name
            length, smallest = int.from_bytes(header[8:16]), 16
        elif length == 0:  # to the end of the file
            length = total - at
        if not smallest <= length <= total - at:
            raise BadUpload("unreadable")
        movies += header[4:8] == b"moov"
        at += length
    if at != total or movies != 1:
        raise BadUpload("unreadable")
