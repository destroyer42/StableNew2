"""PHONE-CONTROL P3 (CTL-PACKS): the ``packs`` and ``pack/<id>[/<page>]`` catalog sections (design 5.1).

The packs are the ones the Operator Site offers (``SitePackCatalog``: the JSON packs in the PC's pack folder, read on
the Tk thread). A pack's rows are the pack builder's own (``prompt_pack_rows``), so row N here is the row the compiler
makes for N. The phone is shown and may edit a row's **words** only: its LoRAs, embeddings and conditioning stay as the
pack has them and are counted, never named.

``packs`` lists every pack with a short start of each row; ``pack/<id>`` (then ``pack/<id>/2`` and so on) holds the
rows in full, so the pack screen also works while the PC is away. Ids are the first 16 hex of the SHA-256 of the pack's
name; the digest is the pack file's SHA-256, which a request names so an edited pack is never run by mistake. Drive and
share paths in a prompt are reduced to their last part; labels hold no ``/`` or ``\\``. Nothing here writes a pack.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import Any

from src.app.phone_control.plan import ControlContext, Section, SectionSource
from src.app.review_gateway_protocol import encode_json
from src.app.site_pack_catalog import pack_digest
from src.pipeline.prompt_pack_parser import PackRow
from src.promptpacks.storage import load_prompt_pack_document, prompt_pack_rows
from src.utils.prompt_packs import PromptPackInfo

log = logging.getLogger(__name__)

#: Design 5.1 bounds: packs listed, rows per pack, and the row text each section carries.
MAX_PACKS = 100
MAX_ROWS = 200
PREVIEW_CHARS = 1000
LIMITS = {"positive": 4000, "negative": 2000}
MAX_PAGES = 999
LABEL_CHARS = 60
#: A section's room for its body inside the 60 KiB document (``sections.MAX_SECTION_BYTES``).
_BODY_BYTES = 60 * 1024 - 1024
#: The previews are cut to these, in turn, until the ``packs`` section fits.
_PREVIEW_STEPS = (PREVIEW_CHARS, 400, 160, 60, 0)
#: A drive or share path inside a prompt; a prompt's own ``\\(`` escapes are not paths and stay.
_PATH = re.compile(r"(?<!\w)[A-Za-z]:[\\/][^\s,;\"'()]*|\\\\[^\s,;\"'()\\]+\\[^\s,;\"'()]*")
_LABEL_CUT = re.compile(r"[\\/\x00-\x1f\x7f]")


def pack_id(name: str) -> str:
    """A pack's opaque id: never its name or path (as RG-140 model ids)."""

    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]


def plain(text: str) -> str:
    """Prompt text as the phone sees it: one line, no drive or share path."""

    reduced = _PATH.sub(lambda found: PureWindowsPath(found.group(0)).name, text)
    return " ".join(reduced.split())


def row_words(row: PackRow) -> tuple[str, str]:
    """``(positive words, negative words)`` of a row, without its LoRA and embedding references."""

    positive = " ".join(part for part in (row.quality_line, row.subject_template) if part)
    return plain(positive), plain(", ".join(row.negative_phrases))


def _label(text: str, fallback: str) -> str:
    words = _LABEL_CUT.sub(" ", text)
    words = " ".join(words.split())
    if len(words) > LABEL_CHARS:
        words = words[: LABEL_CHARS - 1].rsplit(" ", 1)[0].rstrip(",;") + "…"
    return words or fallback


@dataclass(frozen=True)
class Pack:
    """One visible pack as it is on disk now."""

    id: str
    label: str
    info: PromptPackInfo
    digest: str
    rows: tuple[PackRow, ...]


def read_pack(info: PromptPackInfo) -> Pack | None:
    """The pack's rows, or ``None`` when it cannot be read whole (changed while reading, too large, invalid)."""

    try:
        digest = pack_digest(info.path)
        rows = tuple(prompt_pack_rows(load_prompt_pack_document(info.path)))
        if pack_digest(info.path) != digest or not rows:
            return None
    except (OSError, ValueError, TypeError, KeyError) as error:
        log.debug("A pack was left out of the phone's list (%s)", type(error).__name__)
        return None
    return Pack(pack_id(info.name), _label(info.name, "Pack"), info, digest, rows)


def visible_packs(context: ControlContext) -> list[Pack]:
    """The packs the Operator Site offers, by name; the first ``MAX_PACKS``."""

    if context.host is None:
        return []
    listed = sorted(context.host.packs().packs.values(), key=lambda info: info.name.casefold())
    found: dict[str, Pack] = {}
    for info in listed:
        pack = read_pack(info)
        if pack is not None and pack.id not in found:
            found[pack.id] = pack
        if len(found) >= MAX_PACKS:
            break
    return list(found.values())


def find_pack(context: ControlContext, wanted: str) -> Pack | None:
    return next((pack for pack in visible_packs(context) if pack.id == wanted), None)


def _shown(text: str, limit: int) -> tuple[str, bool]:
    return text[:limit].rstrip(), len(text) > limit


def page_row(index: int, row: PackRow) -> dict[str, Any]:
    """One row in full (as far as the bounds allow), numbered from 1."""

    positive, negative = row_words(row)
    shown_positive, cut_positive = _shown(positive, LIMITS["positive"])
    shown_negative, cut_negative = _shown(negative, LIMITS["negative"])
    found: dict[str, Any] = {
        "index": index,
        "positive": shown_positive,
        "negative": shown_negative,
        "loras": len(row.lora_tags),
        "embeddings": len(row.embeddings) + len(row.negative_embeddings),
    }
    if cut_positive or cut_negative:
        found["cut"] = True
    return found


def pack_pages(pack: Pack) -> list[list[dict[str, Any]]]:
    """The rows in pages that each fit one section."""

    pages: list[list[dict[str, Any]]] = [[]]
    for index, row in enumerate(pack.rows[:MAX_ROWS], 1):
        entry = page_row(index, row)
        trial = pages[-1] + [entry]
        if pages[-1] and len(encode_json(_page_body(pack, trial, 1, 1))) > _BODY_BYTES:
            if len(pages) >= MAX_PAGES:
                break
            pages.append([entry])
        else:
            pages[-1] = trial
    return pages


def page_name(pack: str, page: int) -> str:
    return f"pack/{pack}" if page == 1 else f"pack/{pack}/{page}"


def _page_body(pack: Pack, rows: list[dict[str, Any]], page: int, pages: int) -> dict[str, Any]:
    return {"pack": pack.id, "digest": pack.digest, "page": page, "pages": pages, "rows": rows}


def page_sections(pack: Pack, pages: list[list[dict[str, Any]]]) -> list[Section]:
    total = len(pages)
    truncated = len(pack.rows) > sum(len(rows) for rows in pages)
    return [
        Section(page_name(pack.id, number), _page_body(pack, rows, number, total), truncated)
        for number, rows in enumerate(pages, 1)
    ]


def _listing(packs: Sequence[tuple[Pack, int]], preview: int, rows: int) -> dict[str, Any]:
    listed = []
    for pack, pages in packs:
        shown = []
        for index, row in enumerate(pack.rows[:rows], 1):
            positive, negative = row_words(row)
            text, cut = _shown(positive, preview)
            entry: dict[str, Any] = {
                "index": index,
                "label": _label(positive, f"Row {index}"),
                "positive": text,
                "has_negative": bool(negative),
            }
            if cut:
                entry["cut"] = True
            shown.append(entry)
        listed.append(
            {
                "id": pack.id,
                "label": pack.label,
                "digest": pack.digest,
                "row_count": len(pack.rows),
                "pages": pages,
                "rows": shown,
            }
        )
    return {"packs": listed}


def packs_section(packs: Sequence[tuple[Pack, int]]) -> Section:
    """Every pack with the start of each row, fitted into one section: previews shorten first, then fewer rows are
    listed, then packs go from the end (``truncated``)."""

    kept = list(packs)
    full = all(len(pack.rows) <= MAX_ROWS for pack, _pages in kept)
    while True:
        for rows in (MAX_ROWS, 50, 20):
            for preview in _PREVIEW_STEPS:
                body = _listing(kept, preview, rows)
                if len(encode_json(body)) <= _BODY_BYTES:
                    whole = full and preview == PREVIEW_CHARS and rows == MAX_ROWS
                    return Section("packs", body, not whole or len(kept) < len(packs))
        if not kept:
            return Section("packs", {"packs": []}, bool(packs))
        kept.pop()


def build_sections(context: ControlContext) -> list[Section]:
    """``packs`` and every pack's pages."""

    found: list[Section] = []
    listed: list[tuple[Pack, int]] = []
    for pack in visible_packs(context):
        pages = pack_pages(pack)
        found.extend(page_sections(pack, pages))
        listed.append((pack, len(pages)))
    return [packs_section(listed), *found]


def section_source(context: ControlContext) -> SectionSource:
    """Read once a minute: the pack files are small and only sent again when they change."""

    return SectionSource(lambda: build_sections(context), build_every=60.0)


__all__ = [
    "LIMITS",
    "MAX_PACKS",
    "MAX_ROWS",
    "Pack",
    "build_sections",
    "find_pack",
    "pack_id",
    "pack_pages",
    "packs_section",
    "page_name",
    "plain",
    "read_pack",
    "row_words",
    "section_source",
    "visible_packs",
]
