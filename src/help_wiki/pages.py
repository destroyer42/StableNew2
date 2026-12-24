"""Reads ``help/<area>/*.md``: a YAML header and an optional longer text, as plain data both screens can draw.

A page that cannot be read is logged and left out, so a mistake in a text never stops the app. The strict check against
``docs/schemas/stablenew.help-page.v1.json`` is ``src/help_wiki/checks.py`` (tests and ``tools/help_wiki.py``).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from src.help_wiki.facts import fact_line

logger = logging.getLogger(__name__)

HELP_DIR = Path(__file__).resolve().parents[2] / "help"
#: What a hover and the phone's sheet say, in this order; the fact line comes last.
SHORT_FIELDS = ("what", "when", "good", "cost", "watch_out")
REQUIRED = ("id", "name", "what", "when", "cost", "where", "checked")
SETTING_REQUIRED = ("id", "name", "what")
#: A draft is an old text moved here unchanged, whole in ``what``; it may be long and lack the other fields.
DRAFT_REQUIRED = ("id", "name", "what", "where", "checked")

#: A stretch of text: ``("text", words)``, ``("bold", words)`` or ``("link", words, address)``.
Span = tuple[str, ...]
#: ``("heading" | "paragraph" | "item", spans)``.
Block = tuple[str, tuple[Span, ...]]

_INLINE = re.compile(r"\*\*(?P<bold>[^*]+)\*\*|\[(?P<words>[^\]]+)\]\((?P<url>https://[^)\s]+)\)")
_NOT_ALLOWED = ("#", ">", "|", "```", "* ", "<")


class HelpPageError(ValueError):
    """The file is not a help page; the text says why."""


@dataclass(frozen=True)
class HelpEntry:
    """One thing with a help id: a page, or a small setting on it."""

    id: str
    name: str
    #: The short text, one paragraph each: exactly what the PC hover and the phone sheet show.
    lines: tuple[str, ...]
    page_id: str


@dataclass(frozen=True)
class HelpPage:
    #: The header as written.
    header: Mapping[str, Any]
    blocks: tuple[Block, ...]
    path: Path
    entry: HelpEntry
    settings: tuple[HelpEntry, ...]

    @property
    def id(self) -> str:
        return self.entry.id


def _spans(text: str) -> tuple[Span, ...]:
    found: list[Span] = []
    at = 0
    for match in _INLINE.finditer(text):
        if match.start() > at:
            found.append(("text", text[at : match.start()]))
        if match["bold"]:
            found.append(("bold", match["bold"]))
        else:
            found.append(("link", match["words"], match["url"]))
        at = match.end()
    if at < len(text):
        found.append(("text", text[at:]))
    return tuple(found)


def _blocks(body: str) -> tuple[Block, ...]:
    """``##`` headings, paragraphs and ``-`` lists. Lines that belong together are joined with a space."""

    found: list[tuple[str, str]] = []
    joining = False
    for raw in body.splitlines():
        line = raw.strip()
        if not line:
            joining = False
        elif line.startswith("## "):
            found.append(("heading", line[3:].strip()))
            joining = False
        elif line.startswith("- "):
            found.append(("item", line[2:].strip()))
            joining = True
        elif line.startswith(_NOT_ALLOWED):
            raise HelpPageError(f"only ## headings, paragraphs and - lists: {line[:30]!r}")
        elif joining:
            kind, text = found[-1]
            found[-1] = (kind, f"{text} {line}")
        else:
            found.append(("paragraph", line))
            joining = True
    return tuple((kind, _spans(text)) for kind, text in found)


def split_header(text: str) -> tuple[dict[str, Any], str]:
    """The header's fields and the text below it."""

    parts = text.replace("\r\n", "\n").split("---\n", 2)
    if len(parts) != 3 or parts[0].strip():
        raise HelpPageError("the file must start with a header between two --- lines")
    try:
        header = yaml.safe_load(parts[1])
    except yaml.YAMLError as exc:
        raise HelpPageError(f"the header is not valid YAML: {exc}") from exc
    if not isinstance(header, dict):
        raise HelpPageError("the header is not a list of fields")
    return header, parts[2]


def _entry(data: Any, required: tuple[str, ...], page_id: str, *, draft: bool) -> HelpEntry:
    if not isinstance(data, dict):
        raise HelpPageError("a setting is not a list of fields")
    for key in required:
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise HelpPageError(f"{data.get('id') or 'the page'}: {key} is missing or is not text")
    lines = [str(data[key]).strip() for key in SHORT_FIELDS if data.get(key)]
    known = "" if draft else fact_line(data)
    return HelpEntry(data["id"], data["name"], (*lines, known) if known else tuple(lines), page_id)


def parse_page(text: str, path: Path) -> HelpPage:
    header, body = split_header(text)
    draft = header.get("draft") is True
    required = DRAFT_REQUIRED if draft else REQUIRED
    entry = _entry(header, required, str(header.get("id")), draft=draft)
    rows = header.get("settings") or []
    if not isinstance(rows, list):
        raise HelpPageError("settings is not a list")
    settings = tuple(_entry(row, SETTING_REQUIRED, entry.id, draft=draft) for row in rows)
    return HelpPage(header, _blocks(body), path, entry, settings)


def page_files(root: Path = HELP_DIR) -> list[Path]:
    return sorted(root.glob("*/*.md"))


def load_pages(root: Path = HELP_DIR) -> dict[str, HelpPage]:
    """Every readable page by its id. A broken file or a second use of an id is logged and left out."""

    pages: dict[str, HelpPage] = {}
    taken: set[str] = set()
    for path in page_files(root):
        try:
            page = parse_page(path.read_text(encoding="utf-8"), path)
            ids = [page.id, *(row.id for row in page.settings)]
            if len(set(ids)) != len(ids) or taken & set(ids):
                raise HelpPageError("an id is used twice")
        except (HelpPageError, OSError, UnicodeError) as exc:
            logger.warning("Help page left out: %s: %s", path.name, exc)
            continue
        taken.update(ids)
        pages[page.id] = page
    return pages


@lru_cache(maxsize=1)
def _library() -> tuple[dict[str, HelpPage], dict[str, HelpEntry]]:
    pages = load_pages()
    entries = {row.id: row for page in pages.values() for row in (page.entry, *page.settings)}
    return pages, entries


def get(help_id: str) -> HelpEntry | None:
    """The words for a page or a setting, or ``None`` for an id no page has."""

    return _library()[1].get(help_id)


def all_pages() -> list[HelpPage]:
    """Every readable page."""

    return list(_library()[0].values())


def page_of(help_id: str) -> HelpPage | None:
    """The whole page an id belongs to."""

    entry = get(help_id)
    return _library()[0].get(entry.page_id) if entry else None


def find(words: str) -> list[HelpEntry]:
    """Entries that hold every word in their name, other names or first line; a match in the name comes first."""

    wanted = words.lower().split()
    if not wanted:
        return []
    found: list[tuple[bool, str, HelpEntry]] = []
    for page in _library()[0].values():
        rows = [page.header, *(page.header.get("settings") or [])]
        for entry, data in zip((page.entry, *page.settings), rows, strict=True):
            name = entry.name.lower()
            aliases = " ".join(map(str, data.get("aliases") or []))
            text = f"{name} {aliases} {data['what']}".lower()
            if all(word in text for word in wanted):
                found.append((not all(word in name for word in wanted), entry.name, entry))
    return [entry for _later, _name, entry in sorted(found, key=lambda row: row[:2])]


def as_dict(help_id: str) -> dict[str, Any] | None:
    """An entry as plain data, with its page and date, for a caller that is not a screen."""

    entry, page = get(help_id), page_of(help_id)
    if entry is None or page is None:
        return None
    return {
        "id": entry.id,
        "name": entry.name,
        "lines": list(entry.lines),
        "page": entry.page_id,
        "checked": page.header["checked"],
    }
