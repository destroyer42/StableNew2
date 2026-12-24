"""PHONE-END-PICTURE: "End on this picture" for Make a clip and Continue a clip.

The engines are the PC's own "Start & end image" ones (``EngineCatalog.ending``). The phone names the end picture as it
names a start picture: a published item's id and SHA-256 (``end_library_id``, ``end_sha256``), never a path. It is found
and hashed again here, and frozen by the PC form's own ``end_anchor_path``, so equal choices give the PC's job
(``tests/gui_v2/test_phone_clip_parity.py``). As on the PC, a continued clip that ends on a picture is a clip of its own
from the chosen frame, outside any Storyboard. Every refusal says why in plain words. Worker-safe; never Tk.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from PIL import Image

from src.app.phone_control.descriptors import setting_set
from src.app.phone_control.item_files import resolve_item
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.utils import review_gateway_flags as gateway_flags

ID_KEY: Final = "end_library_id"
SHA_KEY: Final = "end_sha256"
#: The engine entry's ``supports`` token: the clip form then asks for the end picture.
SUPPORTS_TOKEN: Final = "end_picture"
#: The gateway flag: only a page that asks for the end picture is offered these engines.
END_FEATURE: Final = gateway_flags.CLIP_END_PICTURE
SHOWN: Final = "the picture you chose"

NEEDED: Final = (
    "This engine ends the clip on a picture: choose the end picture. Nothing was queued."
)
NO_END: Final = (
    "This engine cannot end on a picture. Choose a start and end image engine. Nothing was queued."
)
GONE: Final = "The end picture is not on the PC any more. Choose another. Nothing was queued."
CHANGED: Final = (
    "The end picture changed on the PC since you chose it. Choose it again. Nothing was queued."
)
ONE_CLIP: Final = (
    "A clip that ends on a picture is made one at a time, not for many at once. Nothing was queued."
)
NOT_A_PICTURE: Final = "The clip can only end on a picture. Choose another. Nothing was queued."
UNREADABLE: Final = "The end picture cannot be read. Choose another. Nothing was queued."
_SUFFIXES: Final = frozenset({".png", ".jpg", ".jpeg", ".webp"})


def refused(action: str, version: int, why: str) -> ActionRefused:
    return ActionRefused(
        "setting_invalid",
        settings=setting_set(action, [], version=version, action=action, hint=why),
    )


def split(asked: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(the other settings, the end picture's id and digest)``."""

    picked = {key: asked[key] for key in (ID_KEY, SHA_KEY) if key in asked}
    return {key: value for key, value in asked.items() if key not in picked}, picked


def resolve(
    context: ControlContext, picked: Mapping[str, Any], *, action: str, version: int
) -> tuple[Path, str]:
    """``(the end picture's file, its SHA-256)``, found and hashed again; refused in plain words when it is not fit."""

    item, digest = picked.get(ID_KEY), picked.get(SHA_KEY)
    if not (isinstance(item, str) and item and isinstance(digest, str) and digest):
        raise refused(action, version, NEEDED)
    if context.ledger is None or context.output_root is None:
        raise ActionRefused("video_unavailable")
    try:
        path, current = resolve_item(context.ledger, context.output_root, item, digest)
    except ActionRefused as error:
        why = CHANGED if error.detail == "source_changed" else GONE
        raise refused(action, version, why) from error
    if path.suffix.lower() not in _SUFFIXES:
        raise refused(action, version, NOT_A_PICTURE)
    try:
        with Image.open(path) as image:
            image.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
        raise refused(action, version, UNREADABLE) from error
    return path, current


__all__ = ["END_FEATURE", "ID_KEY", "SHA_KEY", "SUPPORTS_TOKEN", "refused", "resolve", "split"]
