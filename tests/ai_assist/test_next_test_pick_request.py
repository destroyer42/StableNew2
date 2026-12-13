"""AUDIT-22D: the next-test pick request, its frame and what may be answered."""

from __future__ import annotations

import pytest

from src.ai_assist import framing, validators
from src.ai_assist.contracts import AssistRequest, OutcomeCode, SuggestionKind
from src.ai_assist.next_test_frame import (
    MAX_EVIDENCE_CHARS,
    MAX_PICK_IDS,
    MAX_PICK_REASON_CHARS,
)
from src.ai_assist.service import Sampling, _sampling_for
from tests.learning_v2.next_test_pick_fakes import REASON, answer_json

IDS = ("cand-aaaaaaaaaaaaaaaa", "cand-bbbbbbbbbbbbbbbb")
EVIDENCE = '{"candidates":[{"id":"cand-aaaaaaaaaaaaaaaa"}]}'


def request(**changes) -> AssistRequest:
    values = {"pick_ids": IDS, "evidence_text": EVIDENCE, **changes}
    return AssistRequest("pick-1", SuggestionKind.NEXT_TEST_PICK, **values)


def test_the_answer_is_limited_to_the_offered_ids_and_the_evidence_is_data() -> None:
    schema = framing.build_json_schema(request())

    assert schema["properties"]["candidate"] == {"enum": list(IDS)}
    assert {"candidate", "reason"} <= set(schema["required"])
    assert schema["additionalProperties"] is False
    prompt = framing.render_prompt(request())
    assert "Candidates: " + " | ".join(IDS) in prompt
    assert prompt.index(framing.BEGIN_MARKER) < prompt.index(EVIDENCE)


def test_an_offered_id_and_one_line_are_taken_as_they_are() -> None:
    result = validators.validate_output(answer_json(IDS[1]), request())

    assert result.code is OutcomeCode.SUGGESTION
    assert result.suggestion.candidate == IDS[1]
    assert result.suggestion.candidate_reason == REASON


@pytest.mark.parametrize(
    "document",
    [
        answer_json("cand-cccccccccccccccc"),
        answer_json(IDS[0].upper()),
        answer_json(IDS[0], reason=""),
        answer_json(IDS[0], reason="   "),
        answer_json(IDS[0], reason="two\nlines"),
        answer_json(IDS[0], reason="x" * (MAX_PICK_REASON_CHARS + 1)),
        answer_json(IDS[0], positive="a barn"),
        answer_json(IDS[0], action="none"),
        answer_json(IDS[0], steps=[]),
    ],
)
def test_a_wrong_shape_is_malformed_never_repaired(document: str) -> None:
    assert validators.validate_output(document, request()).code is OutcomeCode.MALFORMED


def test_a_refusal_written_into_the_reason_is_a_refusal() -> None:
    result = validators.validate_output(
        answer_json(IDS[0], reason="I cannot help with that."), request()
    )

    assert result.code is OutcomeCode.REFUSED_BY_MODEL


@pytest.mark.parametrize(
    "changes",
    [
        {"pick_ids": ()},
        {"pick_ids": (IDS[0], IDS[0])},
        {"pick_ids": tuple(f"cand-{n}" for n in range(MAX_PICK_IDS + 1))},
        {"evidence_text": ""},
        {"evidence_text": "x" * (MAX_EVIDENCE_CHARS + 1)},
        {"evidence_text": "one\ntwo"},
        {"positive_text": "a barn"},
        {"goal_text": "do it"},
    ],
)
def test_anything_but_evidence_and_ids_is_not_built(changes: dict) -> None:
    with pytest.raises(ValueError):
        request(**changes)


def test_another_kind_carries_neither_field() -> None:
    with pytest.raises(ValueError):
        AssistRequest("r1", SuggestionKind.PROMPT_REWRITE, positive_text="a", pick_ids=IDS)


def test_the_pick_is_sampled_without_chance_and_identified_by_its_evidence() -> None:
    assert _sampling_for(request(), Sampling()).temperature == 0.0
    assert request().digest() != request(evidence_text=EVIDENCE + " ").digest()
