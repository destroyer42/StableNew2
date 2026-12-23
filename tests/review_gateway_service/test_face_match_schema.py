"""REFPACK-FACE-SCREEN: the gateway takes a face match as a word and a number, and nothing else about a face."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from review_gateway.catalog_sections import NAME
from review_gateway.contract import Contract, ContractError

from src.app.face_match.words import NO_FACE, NO_REFERENCE_FACE, SCORED, FaceMatch
from src.app.phone_control.face_match import match_section
from src.app.phone_control.plan import Section
from src.app.phone_control.sections import envelope
from src.app.review_gateway_protocol import SECTION_NAME, utc_now
from tests.review_gateway_service.conftest import SCHEMA_PATH

SHA = "a" * 64
SCORE = {"status": "scored", "word": "fair", "score": 0.41}
CLIP = {"task_id": "set", "item_id": "one", "clip_id": "a"}


def check(items: list[dict[str, Any]], ratings: list[dict[str, Any]]) -> None:
    made = envelope(Section("face_match", {"items": []}), utc_now())
    made["body"] = {"items": items, "ratings": ratings}
    Contract(SCHEMA_PATH).validate("catalog_section", made)
    Contract(SCHEMA_PATH).validate("section_body_face_match", made["body"])


def test_the_name_is_known_on_both_sides() -> None:
    assert NAME.fullmatch("face_match") and SECTION_NAME.fullmatch("face_match")


def test_every_state_and_word_the_pc_can_send_is_taken() -> None:
    matches = [FaceMatch(SCORED, score) for score in (-1.0, 0.1, 0.4, 0.62, 1.0)]
    matches += [FaceMatch(NO_FACE), FaceMatch(NO_REFERENCE_FACE)]
    rated = SimpleNamespace(**CLIP)
    rows = SimpleNamespace(
        items=[(f"{n:064x}", match) for n, match in enumerate(matches)],
        ratings=[(rated, match) for match in matches],
    )
    made = match_section(SimpleNamespace(phone_rows=lambda: rows), 60_000)  # type: ignore[arg-type]
    assert len(made.body["items"]) == len(matches)
    check(made.body["items"], made.body["ratings"])


@pytest.mark.parametrize(
    "extra",
    [
        {"embedding": [0.1, 0.2]},
        {"reference": "ref.png"},
        {"box": [1, 2, 3, 4]},
        {"word": "same person"},
        {"status": "rejected"},
        {"score": 1.5},
    ],
)
def test_nothing_else_about_a_face_is_taken(extra: dict[str, Any]) -> None:
    with pytest.raises(ContractError):
        check([{"sha256": SHA, **SCORE, **extra}], [])
    with pytest.raises(ContractError):
        check([], [{**CLIP, **SCORE, **extra}])
