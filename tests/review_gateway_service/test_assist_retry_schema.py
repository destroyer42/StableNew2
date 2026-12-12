"""PHONE-AI-RETRY: the retry is one closed word each way, and the gateway takes nothing else, least of all a model."""

from __future__ import annotations

import pytest
from review_gateway.contract import Contract, ContractError
from review_gateway.sync_app import FEATURES

from src.app.phone_control.assist import RETRY
from src.app.review_gateway_protocol import CONTROL_PARAMS
from src.app.review_gateway_sync import ASSIST_RETRY_FEATURE
from tests.review_gateway_service.conftest import SCHEMA_PATH

ASK = {"ask": "rework_advice", "for": "another_model"}
REFUSED = {**ASK, "unavailable": "refused"}


def check(name: str, body: dict) -> None:
    Contract(SCHEMA_PATH).validate(name, body)


def test_the_gateway_names_the_feature_the_pc_looks_for() -> None:
    assert ASSIST_RETRY_FEATURE in FEATURES
    assert "retry" in CONTROL_PARAMS["assist"]


def test_the_ask_and_the_offer_are_the_one_word() -> None:
    params = {"step": "prepare", **ASK}
    for name, body in (("control_params_assist", params), ("control_result_assist", REFUSED)):
        check(name, {**body, "retry": RETRY})
        for other in ("huihui_ai/qwen3.5-abliterated:4B", "local", "", True):
            with pytest.raises(ContractError):
                check(name, {**body, "retry": other})
