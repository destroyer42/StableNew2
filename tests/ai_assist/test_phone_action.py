"""PHONE-AI-SAY: the question that picks one phone action from a closed list, and what may be answered."""

from __future__ import annotations

import json

import pytest

from src.ai_assist import framing, validators
from src.ai_assist.contracts import (
    MAX_ACTIONS,
    MAX_ADVICE_GOAL_CHARS,
    NO_ACTION,
    SUGGESTION_SCHEMA_ID,
    AssistRequest,
    OutcomeCode,
    SuggestionKind,
)

LINES = (
    ("make_video", "Animate this picture."),
    ("fix_face", "Repair the face."),
    (NO_ACTION, "None of these."),
)


def request(**changes) -> AssistRequest:
    values = {"goal_text": "make this a slow clip", "action_lines": LINES, **changes}
    return AssistRequest("say-1", SuggestionKind.PHONE_ACTION, **values)


def answer(**fields) -> str:
    return json.dumps(
        {"schema": SUGGESTION_SCHEMA_ID, "status": "ok", "kind": "phone_action", **fields}
    )


def test_the_answer_is_limited_to_the_listed_ids_by_the_schema() -> None:
    schema = framing.build_json_schema(request())

    assert schema["properties"]["action"] == {"enum": ["make_video", "fix_face", "none"]}
    assert schema["additionalProperties"] is False and "action" in schema["required"]


def test_the_sentence_is_data_and_the_listed_actions_are_the_frame() -> None:
    prompt = framing.render_prompt(request())
    text = prompt if isinstance(prompt, str) else "\n".join(str(part) for part in prompt)

    assert "- make_video: Animate this picture." in text
    assert framing.BEGIN_MARKER in text and "make this a slow clip" in text


def test_a_listed_id_is_taken_as_it_is() -> None:
    outcome = validators.validate_output(answer(action="fix_face"), request())

    assert outcome.code is OutcomeCode.SUGGESTION
    assert outcome.suggestion is not None and outcome.suggestion.action == "fix_face"


@pytest.mark.parametrize(
    "document",
    [
        answer(action="upscale"),
        answer(action="Fix_Face"),
        answer(action="fix_face "),
        answer(action=["fix_face"]),
        answer(),
        answer(action="fix_face", positive="a barn"),
    ],
)
def test_anything_else_is_malformed_never_mapped_to_a_near_match(document: str) -> None:
    assert validators.validate_output(document, request()).code is OutcomeCode.MALFORMED


@pytest.mark.parametrize(
    "changes",
    [
        {"goal_text": ""},
        {"goal_text": "x" * (MAX_ADVICE_GOAL_CHARS + 1)},
        {"action_lines": ()},
        {"action_lines": LINES[:2]},  # no way to say "none of these"
        {"action_lines": (LINES[0], LINES[0], LINES[2])},
        {"action_lines": (("Bad Id", "x"), LINES[2])},
        {
            "action_lines": (
                *((f"a{index}", "x") for index in range(MAX_ACTIONS)),
                LINES[2],
            )
        },
        {"positive_text": "a barn"},
    ],
)
def test_a_question_without_a_closed_list_and_a_sentence_is_not_built(changes: dict) -> None:
    with pytest.raises(ValueError):
        request(**changes)


def test_another_kind_carries_no_action_list() -> None:
    with pytest.raises(ValueError):
        AssistRequest(
            "r1", SuggestionKind.PROMPT_REWRITE, positive_text="a barn", action_lines=LINES
        )


def test_the_list_is_part_of_the_questions_identity() -> None:
    assert request().digest != request(action_lines=LINES[1:]).digest
