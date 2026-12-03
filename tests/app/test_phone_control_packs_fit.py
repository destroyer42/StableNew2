"""The ``packs`` and ``pack/<id>`` sections are fitted in one pass, byte for byte as the earlier search that dropped one
pack at a time and encoded every page again for every row (it took over ten seconds on 90 packs, beside Tk)."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from src.app.phone_control import sections_packs as sp
from src.app.review_gateway_protocol import encode_json
from src.pipeline.prompt_pack_parser import PackRow
from src.utils.prompt_packs import PromptPackInfo

WORDS = (
    "mist",
    "oak,",
    "light",
    "café",
    "🌲",
    r"\(sharp\)",
    r"C:\Users\someone\refs\door.png",
    "  ",
)


def _row(positive: str, negative: str = "", quality: str = "") -> PackRow:
    return PackRow((), quality, positive, (), (), tuple(filter(None, negative.split(","))))


def _pack(number: int, rows: list[PackRow]) -> sp.Pack:
    name = f"pack {number}"
    return sp.Pack(sp.pack_id(name), name, PromptPackInfo(name, Path(name)), "d" * 64, tuple(rows))


def _mixed(seed: int, packs: int, rows: tuple[int, int], words: tuple[int, int]) -> list[sp.Pack]:
    pick = random.Random(seed)

    def text() -> str:
        return " ".join(pick.choice(WORDS) for _ in range(pick.randint(*words)))

    return [
        _pack(
            number,
            [
                _row(text(), pick.choice(["", "blurry,low"]), text()[:20])
                for _ in range(pick.randint(*rows))
            ],
        )
        for number in range(packs)
    ]


FIXTURES = {
    "none": lambda: [],
    "one small": lambda: [_pack(1, [_row("misty path", "blurry"), _row("")])],
    "previews shorten": lambda: _mixed(1, 12, (3, 8), (40, 90)),
    "rows are cut": lambda: _mixed(2, 6, (60, 230), (0, 6)),
    "packs go": lambda: _mixed(3, 45, (15, 25), (5, 40)),
    # Rows a little shorter than a 60 character preview: the "cut" mark makes the empty preview the longer one.
    "short rows over budget": lambda: [_pack(n, [_row("ab")] * 30) for n in range(56)],
    "empty rows over budget": lambda: [_pack(n, [_row("")] * 200) for n in range(40)],
    "many pages": lambda: _mixed(4, 3, (150, 210), (200, 900)),
    "a row larger than a page": lambda: [
        _pack(1, [_row("a"), _row("🌲" * 6000, "🌲" * 3000), _row("b")])
    ],
}


def _old_pack_pages(pack: sp.Pack) -> list[list[dict]]:
    pages: list[list[dict]] = [[]]
    for index, row in enumerate(pack.rows[: sp.MAX_ROWS], 1):
        entry = sp.page_row(index, row, sp.row_words(row))
        trial = pages[-1] + [entry]
        if pages[-1] and len(encode_json(sp._page_body(pack, trial, 1, 1))) > sp._BODY_BYTES:
            if len(pages) >= sp.MAX_PAGES:
                break
            pages.append([entry])
        else:
            pages[-1] = trial
    return pages


def _old_listing(packs, preview: int, rows: int) -> dict:
    listed = []
    for pack, pages in packs:
        shown = []
        for index, row in enumerate(pack.rows[:rows], 1):
            positive, negative = sp.row_words(row)
            text, cut = sp._shown(positive, preview)
            entry = {
                "index": index,
                "label": sp._label(positive, f"Row {index}"),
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


def _old_packs_section(packs) -> sp.Section:
    kept = list(packs)
    full = all(len(pack.rows) <= sp.MAX_ROWS for pack, _pages in kept)
    while True:
        for rows in (sp.MAX_ROWS, 50, 20):
            for preview in sp._PREVIEW_STEPS:
                body = _old_listing(kept, preview, rows)
                if len(encode_json(body)) <= sp._BODY_BYTES:
                    whole = full and preview == sp.PREVIEW_CHARS and rows == sp.MAX_ROWS
                    return sp.Section("packs", body, not whole or len(kept) < len(packs))
        if not kept:
            return sp.Section("packs", {"packs": []}, bool(packs))
        kept.pop()


def _bytes(section: sp.Section) -> tuple[str, bytes, bool]:
    return section.name, encode_json(section.body), section.truncated


@pytest.mark.parametrize("fixture", FIXTURES)
def test_the_sections_are_byte_for_byte_the_earlier_ones(fixture):
    packs = FIXTURES[fixture]()
    pages = [sp.pack_pages(pack) for pack in packs]
    assert pages == [_old_pack_pages(pack) for pack in packs]
    listed = [(pack, len(found)) for pack, found in zip(packs, pages, strict=True)]

    assert _bytes(sp.packs_section(listed)) == _bytes(_old_packs_section(listed))


@pytest.mark.parametrize("room", [150, 400, 1000, 5000])
def test_a_tight_section_drops_the_same_packs_and_pages(monkeypatch, room):
    monkeypatch.setattr(sp, "_BODY_BYTES", room)
    monkeypatch.setattr(sp, "MAX_PAGES", 3)
    packs = _mixed(5, 8, (1, 9), (0, 30))
    pages = [sp.pack_pages(pack) for pack in packs]
    assert pages == [_old_pack_pages(pack) for pack in packs]
    listed = [(pack, len(found)) for pack, found in zip(packs, pages, strict=True)]

    assert _bytes(sp.packs_section(listed)) == _bytes(_old_packs_section(listed))


def test_a_build_works_out_each_rows_words_once(monkeypatch):
    packs = _mixed(3, 45, (15, 25), (5, 40))
    calls: list[PackRow] = []
    words = sp.row_words
    monkeypatch.setattr(sp, "row_words", lambda row: calls.append(row) or words(row))

    listed = [(pack, len(sp.pack_pages(pack))) for pack in packs]
    section = sp.packs_section(listed)

    assert section.truncated and len(section.body["packs"]) < len(packs)
    assert len(calls) == sum(len(pack.rows) for pack in packs)
