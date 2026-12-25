"""A phone catalog source that is slow to build says so once a build, so the next such hog is seen in the log."""

from __future__ import annotations

import logging

import pytest

from src.app.phone_control.plan import Section, SectionSource
from src.app.phone_control.sections import SectionPublisher
from src.utils import part_times


class Client:
    features = ()

    def send_catalog_section(self, name, payload) -> bool:
        return True


def _fails():
    raise OSError("unreadable")


def _warnings(caplog, source: SectionSource, seconds: float) -> list[dict]:
    ticks = iter((100.0, 100.0 + seconds))
    publisher = SectionPublisher((source,), timer=lambda: next(ticks))
    with caplog.at_level(logging.WARNING, logger="src.app.phone_control.sections"):
        publisher.step(Client(), 0.0)
    return [
        record.json_payload
        for record in caplog.records
        if getattr(record, "json_payload", {}).get("event") == "phone_section_slow"
    ]


@pytest.mark.parametrize(("seconds", "expected"), [(0.5, 0), (1.99, 0), (2.0, 1), (12.6, 1)])
def test_a_slow_build_is_warned_about_by_the_name_of_its_section(caplog, seconds, expected):
    source = SectionSource(
        lambda: (Section("packs", {"packs": []}), Section("pack/abc", {"rows": []}))
    )

    found = _warnings(caplog, source, seconds)

    assert len(found) == expected
    for payload in found:
        assert (payload["section_source"], payload["seconds"]) == ("packs", round(seconds, 1))


def test_a_slow_build_that_fails_is_named_by_its_module(caplog):
    found = _warnings(caplog, SectionSource(_fails), 5.0)

    assert [payload["section_source"] for payload in found] == [__name__]


def test_a_slow_build_names_the_parts_its_source_timed(caplog):
    def build():
        part_times.add("planner", 2.51)
        part_times.add("planner", 1.0)
        part_times.add("journal", 0.2)
        return (Section("learned", {}),)

    found = _warnings(caplog, SectionSource(build), 4.0)

    assert found[0]["parts"] == {"planner": 3.5, "journal": 0.2}


def test_a_source_without_timed_parts_is_logged_as_before(caplog):
    found = _warnings(caplog, SectionSource(lambda: (Section("packs", {}),)), 4.0)

    assert "parts" not in found[0]
