"""PHONE-AI-SAY: a rework-advice request asked before anything was made (invented values)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace

import pytest

from src.ai_assist import framing
from src.ai_assist.contracts import (
    SUGGESTION_SCHEMA_ID,
    AssistRequest,
    OutcomeCode,
    SuggestionKind,
)
from src.ai_assist.validators import validate_output

from .test_advice_kept import PLAIN

FIRST = replace(PLAIN, first_run=True)


def answer(*advice: dict) -> str:
    return json.dumps(
        {
            "schema": SUGGESTION_SCHEMA_ID,
            "status": "ok",
            "kind": "rework_advice",
            "advice": list(advice),
        }
    )


def test_what_next_is_asked_exactly_as_before():
    assert PLAIN.digest() == "3858e9e457a9"
    text = framing.render_prompt(PLAIN)
    assert hashlib.sha256(text.encode("utf-8")).hexdigest()[:16] == "399d317d40548b47"
    assert framing.build_json_schema(PLAIN)["properties"]["advice"]["minItems"] == 1


def test_a_first_run_asks_only_for_what_the_sentence_names():
    text = framing.render_prompt(FIRST)

    assert "for the first time" in text and "did not get the effect" not in text
    assert "Never add a setting they did not ask for." in text
    assert "answer with an empty advice list" in text
    assert (
        text.split(framing.BEGIN_MARKER)[1]
        == framing.render_prompt(PLAIN).split(framing.BEGIN_MARKER)[1]
    )
    assert FIRST.digest() != PLAIN.digest()
    assert framing.build_json_schema(FIRST)["properties"]["advice"]["minItems"] == 0


def test_an_empty_list_answers_a_first_run_only():
    found = validate_output(answer(), FIRST)
    assert found.code is OutcomeCode.SUGGESTION and found.suggestion.setting_advice == ()

    refused = validate_output(answer(), PLAIN)
    assert (refused.code, refused.reason) == (OutcomeCode.MALFORMED, "advice_missing")


def test_its_entries_are_checked_as_before():
    bad = {"key": "steps", "value": "9", "why": "Asked for."}
    assert validate_output(answer(bad), FIRST).reason == "setting_not_in_closed_list"


def test_no_other_kind_takes_it():
    with pytest.raises(ValueError, match="first_run"):
        AssistRequest("r", SuggestionKind.PROMPT_REWRITE, positive_text="a barn", first_run=True)
