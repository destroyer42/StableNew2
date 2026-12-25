"""Child process: one untrusted picture on stdin, a new plain RGB PNG on stdout.

Run only by ``phone_upload_media.py``, inside its limits: ``python -I phone_upload_picture_worker.py PNG|JPEG MIN MAX``.
It imports nothing from the app and answers with an exit code. Any decoder fault ends it with Python's own code 1, which the
parent reads as "unreadable"; the parent never reads or logs the text of that fault.
"""

from __future__ import annotations

import io
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL.Image import Image as Picture

EXIT_NOT_ONE_FRAME = 11
EXIT_SIZE = 12
EXIT_MEMORY = 13


def _to_srgb(image: Picture, profile: bytes) -> Picture:
    """``image`` (RGB) in sRGB, from the RGB profile it came with (a phone's Display P3, say). The pixels stay as
    they are for a profile that cannot be used."""

    from PIL import ImageCms

    try:
        source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
        if source.profile.xcolor_space.strip() != "RGB":
            return image
        return ImageCms.profileToProfile(image, source, ImageCms.createProfile("sRGB"))
    except (ImageCms.PyCMSError, OSError, ValueError, TypeError):
        return image


def _convert(data: bytes, kind: str, smallest: int, largest: int) -> bytes | int:
    from PIL import Image, ImageOps
    from PIL.JpegImagePlugin import JpegImageFile
    from PIL.PngImagePlugin import PngImageFile

    # The plugin class itself, not Image.open: no other decoder can be picked. A JPEG is read as its main picture; the
    # extra pictures phones append to one (gain map, preview) are not looked at.
    image: Image.Image = (PngImageFile if kind == "PNG" else JpegImageFile)(io.BytesIO(data))
    if kind == "PNG" and getattr(image, "n_frames", 1) != 1:
        return EXIT_NOT_ONE_FRAME
    # From the header, before any pixel is decoded.
    if min(image.size) < smallest or max(image.size) > largest:
        return EXIT_SIZE
    image.load()
    image = ImageOps.exif_transpose(image)
    if image.mode.startswith("I"):  # 16-bit grey: convert() alone would clip it to white
        image = image.convert("I").point(lambda value: value * (1 / 257)).convert("L")
    profile = image.info.get("icc_profile")
    image = image.convert("RGB")
    if profile:
        image = _to_srgb(image, profile)
    if min(image.size) < smallest or max(image.size) > largest:
        return EXIT_SIZE
    # Pixels only: a new image has no info, EXIF, profile or text to carry over.
    clean = Image.new("RGB", image.size)
    clean.paste(image)
    out = io.BytesIO()
    clean.save(out, "PNG")
    return out.getvalue()


def main() -> int:
    kind, smallest, largest = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    try:
        result = _convert(sys.stdin.buffer.read(), kind, smallest, largest)
    except MemoryError:
        return EXIT_MEMORY
    if isinstance(result, int):
        return result
    sys.stdout.buffer.write(result)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
