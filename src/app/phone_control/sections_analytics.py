"""ANALYTICS-2: the ``analytics`` sections, the PC's Analytics page for the phone.

Every figure, word and order comes from ``src.analytics.catalogue_view``, which the desktop tab draws from too. The page
is sent as named lists of plain rows, split over ``analytics/<n>`` so each fits a section; ``analytics`` says which copy
is there and how many pages it has. The catalogue file is private: it is read here and sent to the owner's own gateway
only. Read-only, and read again only when the file changed.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from typing import Any, Final

from src.analytics import catalogue_refresh
from src.analytics import catalogue_view as cv
from src.analytics import model_catalogue as mc
from src.app.phone_control.plan import Section, SectionSource
from src.app.review_gateway_protocol import encode_json
from src.utils import review_gateway_flags as gateway_flags
from src.utils.file_cache import FileCache

FEATURE: Final = gateway_flags.ANALYTICS
SECTION: Final = "analytics"
_MAX_PAGES: Final = 200
_MAX_TEXT: Final = 8000
#: Said on the phone instead of the desktop's message, which names a folder of this PC.
_MESSAGES: Final = {
    "missing": "No model catalogue yet. Create it on the PC.",
    "newer": "This catalogue is newer than the PC's app. Update the app.",
}
_BROKEN: Final = "The PC could not read its model catalogue. Create it again on the PC."
_FILES = FileCache()

Row = list[Any]


def _number(value: Any) -> float | int | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _table(view: cv.TableView) -> list[Row]:
    """A row's cells as shown, then the raw figure of each numeric column, which sorting uses."""

    numeric = [c.key for c in view.columns if c.numeric]
    return [
        [row[c.key] for c in view.columns] + [_number(row["_raw"].get(key)) for key in numeric]
        for row in view.rows
    ]


def _bar(bar: cv.BarRow) -> Row:
    figure = f"{cv.seconds_text(bar.seconds)} {bar.warm_cold}, {bar.host}"
    details = "\n".join(bar.details)
    drawn = [bar.label, bar.seconds, bar.low, bar.high, bar.warm_cold, bar.host]
    return [*drawn, figure, details, bar.model_id, bar.find]


def page_lists(doc: dict[str, Any], note: str = "") -> Iterator[tuple[str, list[Row]]]:
    """The whole page as ``(name, rows)``."""

    words = {
        "status": f"{cv.status_text(doc)} {note}".strip(),
        "bars": cv.BARS_NOTE,
        "key": cv.matrix_key(),
        "tests": cv.TESTS_NOTE,
        "unmatched": cv.UNMATCHED_NOTE,
        "no_bars": cv.NO_BARS,
        "no_cells": cv.NO_CELLS,
    }
    yield "words", [[key, text] for key, text in words.items()]
    yield "sections", [[name, cv.AREA_OF_SECTION.get(name, "")] for name in cv.SECTIONS]
    yield "areas", [[area, cv.AREA_LABEL[area]] for area in mc.AREAS]
    yield "warm_cold", [[name] for name in mc.WARM_COLD]
    yield "overview", [[line] for line in cv.overview_lines(doc)]
    for name in ("models", "ratings", "timings", "tests", "gaps", "unmatched"):
        columns = cv.table_for(mc.empty_catalogue(), name).columns
        yield f"columns/{name}", [[c.key, c.label, int(c.numeric)] for c in columns]
    for area in mc.AREAS:
        yield f"hosts/{area}", [[host] for host in cv.host_options(doc, area)]
        yield f"names/{area}", [[m["id"], m["name"]] for m in doc["models"] if m["area"] == area]
        yield f"bars/{area}", [_bar(bar) for bar in cv.bar_chart(doc, area).bars]
        for name in ("models", "ratings", "timings"):
            yield f"{name}/{area}", _table(cv.table_for(doc, name, area=area))
        cells = cv.matrix(doc, area).cells
        yield (
            f"cells/{area}",
            [[*names, c.state, c.letter, c.detail, c.find] for names, c in cells.items()],
        )
    yield "tests", _table(cv.tests_table(doc))
    yield "gaps", _table(cv.table_for(doc, "gaps"))
    yield "unmatched", _table(cv.table_for(doc, "unmatched"))


def _plain(row: Row) -> Row:
    return [cell[:_MAX_TEXT] if isinstance(cell, str) else cell for cell in row]


def _unreadable(message: str) -> tuple[Section, ...]:
    return (Section(SECTION, {"copy": "", "pages": 0, "message": message}),)


def paged(doc: dict[str, Any], limit: int, note: str = "") -> tuple[Section, ...]:
    """The pages and their head, each body at most ``limit`` bytes."""

    lists = [(name, [_plain(row) for row in rows]) for name, rows in page_lists(doc, note)]
    copy = hashlib.sha256(json.dumps(lists).encode()).hexdigest()[:16]
    pages: list[list[dict[str, Any]]] = [[]]
    room = 128  # the body around the lists, and the name and brackets of one list
    used = room
    for name, rows in lists:
        part: list[Row] = []
        used += room
        pages[-1].append({"name": name, "rows": part})
        for row in rows:
            size = len(encode_json({"r": row}))
            if used + size > limit:
                part = []
                pages.append([{"name": name, "rows": part}])
                used = 2 * room
            part.append(row)
            used += size
    if len(pages) > _MAX_PAGES:
        return _unreadable(_BROKEN)
    # The head last: a phone told of a new copy then finds its pages.
    return (
        *(
            Section(f"{SECTION}/{n}", {"copy": copy, "lists": found})
            for n, found in enumerate(pages)
        ),
        Section(SECTION, {"copy": copy, "pages": len(pages)}),
    )


def build(limit: int, path: Path | None = None) -> tuple[Section, ...]:
    source = path if path is not None else mc.default_catalogue_path()
    # The phone's page follows the source folder too, without the PC's tab ever being opened.
    note = catalogue_refresh.refresh_if_stale(source) if path is None else ""

    def load() -> tuple[Section, ...]:
        result = mc.load_catalogue(source)
        if result.doc is None:
            return _unreadable(f"{_MESSAGES.get(result.status, _BROKEN)} {note}".strip())
        return paged(result.doc, limit, note)

    return _FILES.read(source, load, (limit, note))


def section_sources(limit: int) -> tuple[SectionSource, ...]:
    return (SectionSource(partial(build, limit), build_every=60.0, feature=FEATURE),)


__all__ = ["FEATURE", "SECTION", "build", "page_lists", "paged", "section_sources"]
