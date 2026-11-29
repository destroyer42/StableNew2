"""MOTION-PROMPTS: ``motion_ideas`` asks for 1 to 3 different motion phrases for one picture, offered as options."""

from __future__ import annotations

import json

import pytest

from src.ai_assist import framing, validators
from src.ai_assist.contracts import (
    MAX_MOTION_IDEAS,
    MAX_MOTION_PHRASE_CHARS,
    PICTURE_KINDS,
    SUGGESTION_SCHEMA_ID,
    AssistRequest,
    OutcomeCode,
    SuggestionKind,
)

JPEG = b"\xff\xd8" + b"0" * 16
KIND = SuggestionKind.MOTION_IDEAS


def request(**more) -> AssistRequest:
    values = {"positive_text": "a barn in a field", "image_jpeg": JPEG, **more}
    return AssistRequest("i1", KIND, **values)


def answer(phrases) -> str:
    return json.dumps(
        {"schema": SUGGESTION_SCHEMA_ID, "status": "ok", "kind": KIND.value, "phrases": phrases}
    )


def test_it_carries_a_picture_like_a_motion_phrase_and_nothing_else() -> None:
    assert KIND in PICTURE_KINDS
    with pytest.raises(ValueError):
        request(image_jpeg=b"")
    with pytest.raises(ValueError):
        request(goal_text="more")
    assert request().digest() != request(image_jpeg=JPEG + b"1").digest()
    # Another kind's digest is not changed by this one.
    motion = AssistRequest(
        "i1", SuggestionKind.MOTION_PHRASE, positive_text="a barn in a field", image_jpeg=JPEG
    )
    assert motion.digest() != request().digest()


def test_the_schema_bounds_the_list_and_each_phrase() -> None:
    schema = framing.build_json_schema(request())
    assert schema["required"] == ["schema", "status", "kind", "phrases"]
    phrases = schema["properties"]["phrases"]
    assert phrases["maxItems"] == MAX_MOTION_IDEAS and phrases["minItems"] == 1
    assert phrases["items"] == {"type": "string", "maxLength": MAX_MOTION_PHRASE_CHARS}
    prompt = framing.render_prompt(request())
    assert framing.BEGIN_MARKER in prompt and "different" in prompt


@pytest.mark.parametrize(
    ("phrases", "code", "found"),
    [
        (["the camera pushes in", "leaves drift"], OutcomeCode.SUGGESTION, 2),
        (["the camera pushes in", "The camera  pushes in"], OutcomeCode.SUGGESTION, 1),
        ([], OutcomeCode.MALFORMED, 0),
        (["a", "b", "c", "d"], OutcomeCode.MALFORMED, 0),
        (["two\nlines"], OutcomeCode.MALFORMED, 0),
        (["a <lora:x:1> wave"], OutcomeCode.MALFORMED, 0),
        (["x" * (MAX_MOTION_PHRASE_CHARS + 1)], OutcomeCode.MALFORMED, 0),
        ([7], OutcomeCode.MALFORMED, 0),
        ("one phrase", OutcomeCode.MALFORMED, 0),
    ],
)
def test_the_answer_is_checked_and_never_repaired(phrases, code, found) -> None:
    result = validators.validate_output(answer(phrases), request())
    assert result.code is code
    if code is OutcomeCode.SUGGESTION:
        assert result.suggestion is not None and len(result.suggestion.motion_ideas) == found
        assert result.suggestion.motion_phrase is None


def test_a_phrases_field_is_refused_on_another_kind_and_a_refusal_is_recognised() -> None:
    motion = AssistRequest(
        "m1", SuggestionKind.MOTION_PHRASE, positive_text="a barn", image_jpeg=JPEG
    )
    document = {
        "schema": SUGGESTION_SCHEMA_ID,
        "status": "ok",
        "kind": "motion_phrase",
        "phrase": "a slow wave",
        "phrases": ["a slow wave"],
    }
    assert validators.validate_output(json.dumps(document), motion).code is OutcomeCode.MALFORMED
    refused = validators.validate_output(answer(["I can't help with that."]), request())
    assert refused.code is OutcomeCode.REFUSED_BY_MODEL
