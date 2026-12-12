"""PHONE-AI-ASKS: the ``assist`` section says one closed word, and the gateway takes exactly the words the PC can say."""

from __future__ import annotations

import pytest
from review_gateway.catalog_sections import NAME
from review_gateway.contract import Contract, ContractError

from src.ai_assist.status import READINESS
from src.app.phone_control.assist import UNAVAILABLE
from src.app.review_gateway_protocol import SECTION_NAME
from tests.review_gateway_service.conftest import SCHEMA_PATH


def check(name: str, body: dict) -> None:
    Contract(SCHEMA_PATH).validate(name, body)


def test_every_word_the_pc_can_say_is_taken_and_nothing_else() -> None:
    for state in READINESS:
        check("section_body_assist", {"state": state})
    for body in ({}, {"state": "asleep"}, {"state": "ready", "model": "a-model"}):
        with pytest.raises(ContractError):
            check("section_body_assist", body)


def test_every_reason_the_pc_can_give_is_taken() -> None:
    for reason in UNAVAILABLE:
        check(
            "control_result_assist",
            {"ask": "rework_advice", "for": "another_model", "unavailable": reason},
        )


def test_the_section_name_is_one_both_sides_take() -> None:
    for names in (NAME, SECTION_NAME):
        assert names.fullmatch("assist")
        assert not names.fullmatch("assist/1")
