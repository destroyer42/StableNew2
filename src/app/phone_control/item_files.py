"""The PC file of an item a control names, re-hashed now (shared by ``lane_op`` and ``clip_batch``).

A control that is about many items (``lane_op`` Rate these N, ``clip_batch``) is handed no file: it resolves each item
itself, exactly as an item action's file is resolved before it is compiled (``RecordApplier._checked``): through the
publish ledger, then re-hashed under the output root. Closed ``ActionRefused`` codes only; never a path.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.app.phone_control.plan import ActionRefused
from src.app.site_media_files import SiteOutputError, checked_digest, inside, open_scoped
from src.app.site_video_playback import VIDEO_LIMIT

HASH_LIMIT = max(VIDEO_LIMIT, 64 * 1024 * 1024)


def resolve_item(ledger: Any, root: Path, library_id: str, sha256: str) -> tuple[Path, str]:
    """``(the PC file, its SHA-256)`` of one item, re-hashed now.

    ``choice_unavailable``: the item is not published (any more), has another digest than the phone named, or its file
    cannot be read inside the root. ``source_changed``: the file's bytes are no longer what the item was published as.
    """

    published = ledger.published(library_id)
    if published is None or published["state"] != "published" or published["sha256"] != sha256:
        raise ActionRefused("choice_unavailable")
    file_sha = ledger.file_digest(library_id, sha256)
    path = root / str(published["rel_path"])
    try:
        inside(root, path)
        with open_scoped(root, path) as stream:
            current = checked_digest(stream, size_limit=HASH_LIMIT)
    except (SiteOutputError, OSError) as error:
        raise ActionRefused("choice_unavailable") from error
    if current != file_sha:
        raise ActionRefused("source_changed")
    return path, file_sha


__all__ = ["HASH_LIMIT", "resolve_item"]
