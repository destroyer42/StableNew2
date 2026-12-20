"""VIDEO-10A-PHONE-2: the Motion Library items a form's file control may take instead of a typed path.

The phone picks the same items (``sections_motions``); a clip tagged ``ttm-drag`` is a drag video, ``ttm-mask`` a mask.
Pure: reads library records and stats files; never Tk.
"""

from __future__ import annotations

from typing import Any, Final

from src.video.motion_library.store import LibraryError
from src.video.motion_library.verification import (
    FILE_CHANGED,
    FILE_MISSING,
    FILE_UNREADABLE,
    quick_check,
)

#: File control name -> the library tag that lists a clip for it.
TAG_FOR_CONTROL: Final[dict[str, str]] = {"ttm_video": "ttm-drag", "ttm_mask": "ttm-mask"}
_UNUSABLE = frozenset({FILE_MISSING, FILE_CHANGED, FILE_UNREADABLE})


def library_choices(store: Any, control_name: str) -> list[tuple[str, str]]:
    """``[(name, path)]`` of the usable clips tagged for ``control_name``, newest first."""

    tag = TAG_FOR_CONTROL.get(control_name)
    if tag is None:
        return []
    found: list[tuple[str, str]] = []
    for asset in reversed(store.assets()):
        if tag not in asset.tags:
            continue
        try:
            path = store.asset_path(asset)
            if quick_check(asset, path).state in _UNUSABLE:
                continue
        except (LibraryError, OSError):
            continue
        found.append((str(asset.display_name or asset.asset_id), str(path)))
    return found


__all__ = ["TAG_FOR_CONTROL", "library_choices"]
