"""PHONE-MOTION PM-2: the ``motions`` catalog section, the Motion Library clips the phone lists under Create > Movements.

Which clips (OD-M6): the ones cut with Harvest Motion and any clip marked Good for motion driving; a batch-converted
animation library (possibly thousands of clips) is not listed unless marked. Newest first, at most 100, and only a clip
whose file is still where the library says and still the size it was (OD-M11: the PC's content filter is not applied,
as the phone applies it nowhere). The entry names the clip, its facts and the digests of its preview and poster; never a
path, the original's file name or a note. Pure: it reads the library's records and stats files, and encodes nothing.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.app.phone_control.plan import Section
from src.app.phone_control.sections import MAX_SECTION_BYTES
from src.app.review_gateway_protocol import encode_json, scrub_text
from src.video.motion_library.models import MotionAsset
from src.video.motion_library.phone_preview import PhonePreview
from src.video.motion_library.ready_made import ready_made_assets
from src.video.motion_library.store import LibraryError, MotionLibraryStore
from src.video.motion_library.verification import (
    FILE_CHANGED,
    FILE_MISSING,
    FILE_UNREADABLE,
    quick_check,
)

#: OD-M4: movements listed.
MAX_MOTIONS = 100
MAX_NAME = 80
MAX_LABEL = 40
#: Library tags that list a clip for a form's file control (and tell the phone which list to offer it in).
FILE_TAGS = frozenset({"ttm-drag", "ttm-mask"})
_ENVELOPE_ROOM = 512
_UNUSABLE = frozenset({FILE_MISSING, FILE_CHANGED, FILE_UNREADABLE})
_NOT_IN_A_NAME = re.compile(r"[\\/\x00-\x1f\x7f-\x9f]+")


@dataclass(frozen=True, slots=True)
class Candidate:
    """A listed clip and the file it is (for the preview maker); the path never leaves the PC."""

    asset: MotionAsset
    path: Path


def is_listed(asset: MotionAsset) -> bool:
    # VIDEO-10A-PHONE: a drag video or mask the PC tagged for the Time-to-Move form is listed too.
    return (
        asset.harvest is not None
        or asset.good_for_motion is True
        or bool(set(asset.tags) & FILE_TAGS)
    )


def candidates(store: MotionLibraryStore) -> list[Candidate]:
    """Every clip that qualifies and whose file is there, newest first."""

    found: list[Candidate] = []
    for asset in reversed(store.assets()):
        if not is_listed(asset):
            continue
        try:
            path = store.asset_path(asset)
            check = quick_check(asset, path)
        except (LibraryError, OSError):
            continue
        if check.state not in _UNUSABLE:
            found.append(Candidate(asset, path))
    return found


def ready_made() -> list[Candidate]:
    """The movements the app draws itself (REFPACK-MOTION-LIB), listed before the library's clips. There is no file yet:
    the entry's digest is the movement's own, and the job draws the clip it needs."""

    return [Candidate(asset, Path()) for asset in ready_made_assets()]


def _words(value: Any, limit: int) -> str:
    return " ".join(_NOT_IN_A_NAME.sub(" ", scrub_text(value, limit)).split())


def _number(value: Any, low: float, high: float, *, whole: bool = False) -> float | int | None:
    """``value`` when it is a real number in range (``low`` excluded), else ``None``: a bad fact is left out."""

    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    if not low < value <= high:
        return None
    return int(value) if whole else round(float(value), 3)


def entry(asset: MotionAsset, preview: PhonePreview | None) -> dict[str, Any]:
    found: dict[str, Any] = {
        "id": asset.asset_id,
        "sha256": asset.sha256,
        "name": _words(asset.display_name, MAX_NAME) or "Movement",
        "harvested": asset.harvest is not None,
    }
    tagged = sorted(set(asset.tags) & FILE_TAGS)
    if tagged:
        found["tags"] = tagged
    label = _words(asset.effective_motion_label, MAX_LABEL)
    if label:
        found["label"] = label
    seconds = asset.duration_seconds
    if seconds is None and asset.frame_count and asset.fps:
        seconds = asset.frame_count / asset.fps
    facts = {
        "seconds": _number(seconds, 0, 86400),
        "fps": _number(asset.fps, 0, 1000),
        "frames": _number(asset.frame_count, 0, 10_000_000, whole=True),
        "w": _number(asset.width, 0, 100_000, whole=True),
        "h": _number(asset.height, 0, 100_000, whole=True),
    }
    found.update({name: value for name, value in facts.items() if value is not None})
    if preview is not None:
        found["preview"] = preview.preview_sha256
        if preview.poster is not None:
            found["poster"] = preview.poster_sha256
    return found


def motions_section(
    found: Sequence[Candidate], previews: Mapping[str, PhonePreview] | None = None
) -> Section:
    """The section for these clips (newest first), within 60 KiB: the oldest go first if it is over."""

    shown = previews or {}
    entries = [entry(item.asset, shown.get(item.asset.sha256)) for item in found[:MAX_MOTIONS]]
    total = len(found)
    limit = MAX_SECTION_BYTES - _ENVELOPE_ROOM
    while entries and len(encode_json(_body(entries, total))) > limit:
        entries.pop()
    return Section("motions", _body(entries, total), len(entries) < total)


def _body(entries: list[dict[str, Any]], total: int) -> dict[str, Any]:
    return {"motions": entries, "total": total, "truncated": len(entries) < total}


def digests(section: Section) -> list[str]:
    """The preview and poster digests the section names, each once, in the order listed."""

    named: dict[str, None] = {}
    for item in section.body["motions"]:
        for kind in ("preview", "poster"):
            if kind in item:
                named[item[kind]] = None
    return list(named)


__all__ = [
    "MAX_MOTIONS",
    "Candidate",
    "candidates",
    "digests",
    "entry",
    "is_listed",
    "motions_section",
    "ready_made",
]
