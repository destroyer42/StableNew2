"""Save one row's own words for one model family in a pack file, touching nothing else (PACK-MODEL-FIRST PMF-5).

The phone's counterpart of the PC editor's save (``SectionDraft``): the same document, the same backup before a pack's
first section and the same atomic write, so both give the same file. The caller names the file's fingerprint; a file
that is no longer that version is refused before anything is written.
"""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

from src.promptpacks.model_sections import SECTIONS_FIELD, backup_before_first_section
from src.promptpacks.storage import (
    load_prompt_pack_document,
    prompt_pack_rows,
    save_prompt_pack_document,
)


class PackChanged(ValueError):
    """The file is not the version the caller saw."""


class RowGone(ValueError):
    """The pack has no such row, or the change would leave the row without anything in it."""


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _is_row(slot: Mapping[str, Any]) -> bool:
    """Whether the compiler makes a row of this slot (``prompt_pack_rows`` leaves the empty ones out)."""

    return bool(prompt_pack_rows({"pack_data": {"slots": [dict(slot)]}}))


def write_row_words(
    path: Path,
    digest: str,
    row: int,
    family: str,
    own: Mapping[str, str],
    use_basic: Collection[str] = (),
) -> str:
    """Set ``own`` parts and drop ``use_basic`` parts of row ``row`` (from 1); returns the file's new fingerprint."""

    if file_digest(path) != digest:
        raise PackChanged("pack_changed")
    on_disk = load_prompt_pack_document(path)
    document = load_prompt_pack_document(path)
    slots = [slot for slot in document["pack_data"].get("slots", []) if _is_row(slot)]
    if not 1 <= row <= len(slots):
        raise RowGone("row_gone")
    slot = slots[row - 1]
    stored = slot.get(SECTIONS_FIELD)
    sections = dict(stored) if isinstance(stored, Mapping) else {}
    found = sections.get(family)
    section = {
        **{
            k: v
            for k, v in (found.items() if isinstance(found, Mapping) else ())
            if k not in use_basic
        },
        **own,
    }
    if section:
        sections[family] = section
    else:
        sections.pop(family, None)
    if sections:
        slot[SECTIONS_FIELD] = sections
    else:
        slot.pop(SECTIONS_FIELD, None)
    if not _is_row(slot):
        raise RowGone("row_empty")
    if file_digest(path) != digest:  # nothing was written yet
        raise PackChanged("pack_changed")
    backup_before_first_section(path, on_disk)
    save_prompt_pack_document(path, document)
    return file_digest(path)


__all__ = ["PackChanged", "RowGone", "file_digest", "write_row_words"]
