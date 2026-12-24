"""BACKEND-STATUS-PHONE: what the PC sends for ``backend_status`` is accepted by the gateway's schema, and what it must
not carry is refused."""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest
from review_gateway.contract import Contract

from src.app.phone_control.sections_backends import BackendSection
from src.controller.backend_status import BackendStatusSource
from tests.review_gateway_service.conftest import SCHEMA_PATH

BODY = {
    "engines": [
        {
            "id": "forge",
            "name": "Forge",
            "state": "not running",
            "problem": False,
            "seen_at": "2026-12-23T10:00:00Z",
        }
    ],
    "saved_model_list": {},
}


def check(body: dict) -> None:
    Contract(SCHEMA_PATH).validate("section_body_backend_status", body)


def test_the_real_section_is_valid() -> None:
    app = SimpleNamespace(
        backend_status_source=BackendStatusSource(comfy_manager_getter=lambda: None)
    )

    (section,) = BackendSection(app).sections()

    check(dict(section.body))
    check(BODY)


def test_the_section_may_not_carry_a_reason_or_a_model_name() -> None:
    for extra in ({"detail": "C:/x failed"}, {"model": "a"}):
        body = copy.deepcopy(BODY)
        body["engines"][0].update(extra)
        with pytest.raises(Exception):  # noqa: B017,PT011 - the contract's own refusal type
            check(body)


def test_the_section_name_is_one_the_gateway_takes() -> None:
    from review_gateway.catalog_sections import NAME

    assert NAME.fullmatch("backend_status")
