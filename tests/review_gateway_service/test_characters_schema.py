"""CHAR-TRAIN-2B: the ``characters`` section is accepted by the gateway's schema, and what it must not carry is refused."""

from __future__ import annotations

import copy

import pytest
from review_gateway.contract import Contract, ContractError

from tests.phone_e2e.characters_fixture import (
    angles_body,
    characters_body,
    coached_body,
    making_body,
    pictures_body,
    reference_body,
    set_body,
)
from tests.review_gateway_service.conftest import SCHEMA_PATH


def check(body: dict) -> None:
    Contract(SCHEMA_PATH).validate("section_body_characters", body)


def test_the_browser_fixture_is_valid() -> None:
    check(characters_body())
    check(coached_body())
    check(making_body())
    Contract(SCHEMA_PATH).validate("section_body_character_pictures", pictures_body())
    Contract(SCHEMA_PATH).validate("section_body_character_set", set_body())
    Contract(SCHEMA_PATH).validate(
        "section_body_character_reference", reference_body("a" * 64, "b" * 64)
    )
    Contract(SCHEMA_PATH).validate("section_body_character_angles", angles_body())


@pytest.mark.parametrize(
    "where, extra",
    [("character", {"path": "C:/x"}), ("step", {"prompt": "a woman"}), ("character", {"seed": 1})],
)
def test_the_section_may_not_carry_a_path_a_prompt_or_a_seed(where: str, extra: dict) -> None:
    body = copy.deepcopy(characters_body())
    target = body["characters"][0]
    (target if where == "character" else target["steps"][0]).update(extra)

    with pytest.raises(ContractError):
        check(body)


def test_a_step_state_outside_the_six_is_refused() -> None:
    body = copy.deepcopy(characters_body())
    body["characters"][0]["steps"][0]["state"] = "paused"

    with pytest.raises(ContractError):
        check(body)


def test_the_gateway_lists_the_feature() -> None:
    from review_gateway.phone_contract import FEATURES

    assert {"characters", "character_coach"} <= set(FEATURES)
