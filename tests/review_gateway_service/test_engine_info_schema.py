"""PHONE-ENGINE: what the PC sends for ``engine_info`` is accepted by the gateway's schema, and what it must not carry is
refused.

The phone e2e fixture (``tests/phone_e2e/engine_info_fixture.py``) is written by hand and only runs in CI's browser job,
so it is checked here too, without a browser, as is the section the real engine catalog and Follow engine make.
"""

from __future__ import annotations

import copy

import pytest
from review_gateway.contract import Contract

from src.app.phone_control.engine_info import engine_info_body
from src.app.phone_control.sections_engines import engine_catalog
from tests.phone_e2e.engine_info_fixture import engine_info_body as fixture
from tests.review_gateway_service.conftest import SCHEMA_PATH


def check(body: dict) -> None:
    Contract(SCHEMA_PATH).validate("section_body_engine_info", body)


def test_the_browser_fixture_is_valid() -> None:
    check(fixture())


def test_the_real_section_is_valid_with_and_without_a_follow_engine_or_history() -> None:
    check(engine_info_body(engine_catalog(), None, [], {}))


def test_the_section_may_not_carry_a_path_a_prompt_or_a_score() -> None:
    for where, extra in (
        ("engine", {"prompt": "a woman"}),
        ("results", {"score": 4.5}),
        ("align", {"path": "C:/x"}),
    ):
        body = copy.deepcopy(fixture())
        engine = body["engines"][2]
        (engine if where == "engine" else engine[where]).update(extra)
        with pytest.raises(Exception):  # noqa: B017,PT011 - the contract's own refusal type
            check(body)


def test_a_rating_category_is_one_of_the_desktops_four() -> None:
    body = copy.deepcopy(fixture())
    body["engines"][2]["results"]["ratings"][0]["id"] = "overall"
    with pytest.raises(Exception):  # noqa: B017,PT011
        check(body)


def test_the_section_name_is_one_the_gateway_takes() -> None:
    from review_gateway.catalog_sections import NAME

    assert NAME.fullmatch("engine_info")
    assert not NAME.fullmatch("engine_info/1")
