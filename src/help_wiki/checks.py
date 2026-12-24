"""What must be true of every help page. ``tests/help_wiki`` and ``tools/help_wiki.py`` run it; the app does not.

``jsonschema`` is a development dependency, so it is imported only when the check runs.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from src.help_wiki import gaps
from src.help_wiki.base import merge_base, sizes_at
from src.help_wiki.build import area_of, stale
from src.help_wiki.controls import ROOT
from src.help_wiki.facts import fact
from src.help_wiki.pages import (
    HELP_DIR,
    SHORT_FIELDS,
    HelpPageError,
    page_files,
    parse_page,
    split_header,
)

SCHEMA = HELP_DIR.parent / "docs/schemas/stablenew.help-page.v1.json"
#: ``help/`` is outside the documentation budget (``tools/ci/doc_budget.py`` counts ``docs/`` only). A page has a cap; all
#: pages together have a budget, which is said and never fails: useful help is not turned away for its size.
PAGE_BYTES = 4096
TOTAL_BYTES = 250 * 1024

_NUMBER = r"\d+(?:\.\d+)?"
_FIGURE = re.compile(
    rf"({_NUMBER})(?:\s*(?:to|-|–)\s*({_NUMBER}))?\s*(?:%|(?:percent|seconds?|minutes?|hours?|min|s)\b)"
)
_PRIVATE = {
    "a drive letter": re.compile(r"\b[A-Za-z]:[\\/](?!/)"),
    "a home folder": re.compile(r"(?i)/home/|[\\/]users[\\/]|~/"),
    "an e-mail address": re.compile(r"[\w.+-]+@[\w-]+\.\w+"),
    "a job id": re.compile(
        r"(?i)\b(?:[0-9a-f]{8}-[0-9a-f]{4}-|[0-9a-f]{16,}\b|job[-_][0-9a-f]{6,})"
    ),
}


def _rows(header: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [header, *(header.get("settings") or [])]


def _unmeasured(header: Mapping[str, Any], body: str) -> list[str]:
    """The times and percentages the page states that no ``measured`` row holds."""

    text = "\n".join(str(row.get(key) or "") for row in _rows(header) for key in SHORT_FIELDS)
    stated = {number for pair in _FIGURE.findall(f"{text}\n{body}") for number in pair if number}
    known = {
        number
        for row in _rows(header)
        for one in row.get("measured") or []
        for number in re.findall(_NUMBER, one["value"])
    }
    return sorted(stated - known)


def _range_problems(row: Mapping[str, Any]) -> Iterator[str]:
    name = row.get("facts")
    found = fact(name) if name else None
    if name and found is None:
        yield f"{row['id']}: no fact is called {name}"
    given = row.get("good_range")
    if not given:
        return
    if found is None or found.low is None or found.high is None:
        yield f"{row['id']}: good_range needs a fact with a range"
    elif not found.low <= given[0] <= given[1] <= found.high:
        yield f"{row['id']}: good_range {given} is outside {found.low:g} to {found.high:g}"


def problems(root: Path = HELP_DIR) -> list[str]:
    """Everything wrong with the pages under ``root``; empty when they may be merged."""

    from jsonschema import Draft202012Validator

    validator = Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
    found: list[str] = []
    ids: Counter[str] = Counter()
    related: list[tuple[str, str]] = []
    for path in page_files(root):
        name = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        size = len(text.encode("utf-8"))
        if size > PAGE_BYTES:
            found.append(f"{name}: {size} bytes; a page has at most {PAGE_BYTES}")
        found += [f"{name}: holds {what}" for what, form in _PRIVATE.items() if form.search(text)]
        try:
            header, body = split_header(text)
            broken = [
                f"{name}: {'.'.join(map(str, error.absolute_path)) or 'page'}: {error.message[:200]}"
                for error in validator.iter_errors(header)
            ]
            if not broken:
                parse_page(text, path)
        except HelpPageError as exc:
            broken = [f"{name}: {exc}"]
        if broken:
            found += broken
            continue
        area = area_of(header["id"])
        if path.parent.name != area:
            found.append(f"{name}: {header['id']} belongs in help/{area}/")
        ids.update(row["id"] for row in _rows(header))
        related += [(name, other) for other in header.get("related") or []]
        found += [f"{name}: {one}" for row in _rows(header) for one in _range_problems(row)]
        found += [
            f"{name}: a time or percentage says {number}, which no measured row holds"
            for number in ([] if header.get("draft") else _unmeasured(header, body))
        ]
    found += [f"the id {one} is used {count} times" for one, count in ids.items() if count > 1]
    found += [
        f"{name}: related {other} does not exist" for name, other in related if not ids[other]
    ]
    return found


def size_note(root: Path = ROOT) -> str:
    """What to say when the pages together are over their budget: the size, and what grew since the merge base."""

    now = {
        path.relative_to(root).as_posix(): len(path.read_bytes().replace(b"\r\n", b"\n"))
        for path in page_files(root / "help")
    }
    total = sum(now.values())
    if total <= TOTAL_BYTES:
        return ""
    commit = merge_base(root)
    before = sizes_at(root, commit, "help") if commit else {}
    grew = {name: size - before.get(name, 0) for name, size in now.items()} if commit else {}
    largest = sorted(grew.items(), key=lambda one: -one[1])[:10]
    rows = [f"{name} +{more}" for name, more in largest if more > 0]
    said = f"note: the help pages are {total} bytes together, over their budget of {TOTAL_BYTES}; this fails nothing"
    return f"{said}. Grown here: {', '.join(rows)}" if rows else said


def all_problems() -> list[str]:
    """The pages of this checkout, the files built from them, and the settings and features that need a page."""

    old = [f"{name} is not a fresh build: run python tools/help_wiki.py build" for name in stale()]
    return problems() + old + gaps.problems()
