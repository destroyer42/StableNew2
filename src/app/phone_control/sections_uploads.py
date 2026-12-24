"""PHONE-UPLOAD: the ``uploads`` section - what this PC takes from a phone, with the file checker's own limits.

The gateway refuses every upload until this section is there. The two video purposes need a Motion Library folder.
"""

from __future__ import annotations

from typing import Any

from src.app import phone_upload_media as media
from src.app.phone_control.plan import Section, SectionSource
from src.utils import review_gateway_flags as gateway_flags
from src.video.motion_library.config import load_library_root

FEATURE = gateway_flags.PHONE_UPLOAD
SECTION = "uploads"
#: What each purpose takes; the checker holds the bytes to it.
MEDIA_TYPES: dict[str, tuple[str, ...]] = {
    "start_picture": ("image/png", "image/jpeg"),
    "drag_video": ("video/mp4", "video/quicktime"),
    "mask_video": ("video/mp4", "video/quicktime"),
}


def max_bytes(purpose: str) -> int:
    return media.PICTURE_BYTES if purpose == "start_picture" else media.VIDEO_BYTES


def section(*, videos: bool) -> Section:
    purposes: list[dict[str, Any]] = []
    for purpose, types in MEDIA_TYPES.items():
        entry = {
            "purpose": purpose,
            "media_types": list(types),
            "max_bytes": max_bytes(purpose),
        }
        if purpose == "start_picture":
            entry |= {"min_side": media.PICTURE_MIN_SIDE, "max_side": media.PICTURE_MAX_SIDE}
        elif videos:
            entry |= {
                "max_side": media.VIDEO_LONG_SIDE,
                "max_seconds": media.VIDEO_SECONDS,
                "max_fps": media.VIDEO_FPS,
                "max_frames": media.VIDEO_FRAMES,
            }
        else:
            continue
        purposes.append(entry)
    return Section(SECTION, {"purposes": purposes})


def section_sources() -> tuple[SectionSource, ...]:
    return (
        SectionSource(
            lambda: (section(videos=bool(load_library_root())),), build_every=60.0, feature=FEATURE
        ),
    )


__all__ = ["FEATURE", "MEDIA_TYPES", "max_bytes", "section", "section_sources"]
