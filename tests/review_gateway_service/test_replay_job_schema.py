"""PHONE-RERUN: what the PC sends for ``replay_job`` is accepted by the gateway's schema.

The phone e2e fixtures (``tests/phone_e2e/test_phone_replay_job.py``) are written by hand and only run in CI's browser
job, so this checks the real descriptor set, as the PC publishes it and as a receipt carries it, without a browser.
"""

from __future__ import annotations

from review_gateway.contract import Contract

from src.app.phone_control.replay_job import _descriptor_set
from tests.review_gateway_service.conftest import SCHEMA_PATH


def test_the_settings_section_set_is_valid() -> None:
    Contract(SCHEMA_PATH).validate("section_body_settings", {"sets": [_descriptor_set()]})


def test_a_receipt_carries_the_set_without_its_target() -> None:
    form = _descriptor_set(values={"steps": 30, "cfg": 7.0}, seed=1234)
    receipt = {key: value for key, value in form.items() if key != "target"}
    Contract(SCHEMA_PATH).validate("action_settings", receipt)


def test_the_replay_section_body_is_valid() -> None:
    body = {"actions": ["replay_job"], "variation": ["steps", "cfg", "seed"]}
    Contract(SCHEMA_PATH).validate("section_body_replay", body)
