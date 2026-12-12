"""AI-AUTO-LOOK (SR200-7): the sync contract for the ``ai_looks`` section - closed values only, and a held-back entry
that can say nothing more."""

from __future__ import annotations

from typing import Any

import pytest
from review_gateway.catalog_sections import NAME
from review_gateway.contract import Contract, ContractError

from src.ai_assist.image_review import CATEGORIES, REGIONS, VERDICTS
from src.app.phone_control.plan import Section
from src.app.phone_control.sections import envelope
from src.app.review_gateway_protocol import SECTION_NAME, utc_now
from tests.review_gateway_service.conftest import SCHEMA_PATH

SHA = "a" * 64
SUGGESTION = {
    "sha256": SHA,
    "status": "suggestion",
    "verdict": "defective",
    "findings": [{"category": "Hands", "region": "bottom_right"}],
    "subject_count": "5_or_more",
    "looked_at": "2026-03-01T09:00:00.000Z",
}


def body(*items: dict[str, Any], truncated: bool = False) -> dict[str, Any]:
    made = envelope(Section("ai_looks", {"items": []}), utc_now())
    made["body"] = {"items": list(items)}
    made["truncated"] = truncated
    return made


def check(made: dict[str, Any]) -> None:
    Contract(SCHEMA_PATH).validate("catalog_section", made)
    Contract(SCHEMA_PATH).validate("section_body_ai_looks", made["body"])


def test_the_name_is_known_on_both_sides() -> None:
    assert NAME.fullmatch("ai_looks") and SECTION_NAME.fullmatch("ai_looks")


def test_every_state_and_every_closed_value_is_taken() -> None:
    check(body(SUGGESTION))
    check(body({"sha256": SHA, "status": "held_back"}, truncated=True))
    for reason in ("declined", "image_unreadable", "timeout", "malformed", "failed"):
        check(body({"sha256": SHA, "status": "no_suggestion", "reason": reason}))
    for verdict in VERDICTS:
        check(body({**SUGGESTION, "verdict": verdict, "findings": []}))
    for category in CATEGORIES:
        check(body({**SUGGESTION, "findings": [{"category": category, "region": REGIONS[0]}]}))
    for region in REGIONS:
        check(body({**SUGGESTION, "findings": [{"category": CATEGORIES[0], "region": region}]}))


@pytest.mark.parametrize(
    "entry",
    [
        {"sha256": SHA, "status": "held_back", "reason": "declined"},
        {"sha256": SHA, "status": "held_back", "verdict": "clean"},
        {"sha256": SHA, "status": "not_looked"},
        {"sha256": SHA, "status": "no_suggestion", "reason": "a sentence of the model's own"},
        {**SUGGESTION, "note": "free text"},
        {**SUGGESTION, "model": "qwen3-vl:8b"},
        {**SUGGESTION, "findings": [{"category": "Elbow", "region": "center"}]},
        {**SUGGESTION, "findings": [{"category": "Hands", "region": "middle"}]},
        {**SUGGESTION, "subject_count": "many"},
        {**SUGGESTION, "sha256": "outputs/picture.png"},
    ],
)
def test_anything_else_is_refused(entry: dict[str, Any]) -> None:
    with pytest.raises(ContractError):
        check(body(entry))
