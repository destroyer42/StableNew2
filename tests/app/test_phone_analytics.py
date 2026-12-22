"""ANALYTICS-2: the PC's Analytics page as phone sections. Every name and figure here is made up."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.analytics import catalogue_view as cv
from src.app.phone_control import sections_analytics as sa
from src.app.phone_control.sections import MAX_SECTION_BYTES, envelope
from src.app.review_gateway_protocol import encode_json, utc_now
from tests.helpers.analytics_catalogue import made_up_catalogue


PHONE_FIXTURE = Path(__file__).parents[1] / "phone_e2e" / "analytics_sections.json"


def phone_fixture() -> list[dict]:
    sections = sa.paged(made_up_catalogue(timings=50), 6_000)
    return [{"name": section.name, "body": dict(section.body)} for section in sections]


def _joined(sections):
    lists = {}
    for section in sections[:-1]:
        for part in section.body["lists"]:
            lists.setdefault(part["name"], []).extend(part["rows"])
    return lists


@pytest.mark.parametrize("limit", [2_000, MAX_SECTION_BYTES - 512])
def test_the_pages_hold_the_desktops_rows_in_its_order(limit: int) -> None:
    doc = made_up_catalogue(timings=60)
    sections = sa.paged(doc, limit)
    lists = _joined(sections)

    assert [name for name, _area in lists["sections"]] == list(cv.SECTIONS)
    assert [line for (line,) in lists["overview"]] == cv.overview_lines(doc)
    assert [bar[0] for bar in lists["bars/image"]] == [
        bar.label for bar in cv.bar_chart(doc, "image").bars
    ]
    assert len(lists["tests"]) == len(cv.tests_table(doc).rows)
    head = sections[-1]
    assert (head.name, head.body["pages"]) == ("analytics", len(sections) - 1)
    assert {section.body["copy"] for section in sections} == {head.body["copy"]}
    for section in sections[:-1]:
        assert len(encode_json(section.body)) <= limit
        assert len(encode_json(envelope(section, utc_now()))) <= MAX_SECTION_BYTES
    assert (len(sections) > 5) == (limit == 2_000)


@pytest.mark.parametrize(
    "content", [None, "{", json.dumps({"schema": "model_catalogue_v1", "version": 99})]
)
def test_an_unreadable_file_is_a_message_without_a_path(tmp_path, content) -> None:
    path = tmp_path / "model_catalogue_v1.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")

    (head,) = sa.build(50_000, path)

    assert head.body["pages"] == 0
    assert head.body["message"] and tmp_path.name not in head.body["message"]


def test_the_phone_browser_tests_use_what_this_code_sends() -> None:
    """The browser tests run without the app's packages, so they read its sections from a file kept in step here."""

    kept = json.loads(PHONE_FIXTURE.read_text(encoding="utf-8"))
    assert kept == phone_fixture()
