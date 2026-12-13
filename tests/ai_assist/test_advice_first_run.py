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
from src.ai_assist.validators import asked_settings, validate_output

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


def entry(quote: object = None, key: str = "cfg") -> dict:
    found = {"key": key, "value": "9", "why": "Asked for."}
    return found if quote is None else {"quote": quote, **found}


#: A first run whose sentence has punctuation and capitals to be forgiven.
ASKED = replace(
    FIRST,
    goal_text="Make the sky darker, and keep it CRISP.",
    setting_lines=(("cfg", "CFG"), ("steps", "Steps"), ("denoise", "Denoise")),
)


def kept(*advice: dict) -> list[str]:
    found = validate_output(answer(*advice), ASKED)
    assert found.code is OutcomeCode.SUGGESTION, found.reason
    return [item.key for item in asked_settings(ASKED, found.suggestion.setting_advice, {})]


@pytest.mark.parametrize(
    "quote", ["keep it crisp", "Keep  it CRISP.", "“the sky darker”", "darker and keep", "sky"]
)
def test_words_of_the_sentence_keep_their_entry(quote):
    assert kept(entry(quote)) == ["cfg"]


@pytest.mark.parametrize(
    "quote",
    [
        "",
        "...",
        "keep it sharp",
        "darker sky",
        "keep crisp",
        "cris",
        "make the sky darker and keep it crisp now",
    ],
)
def test_an_entry_without_the_sentences_words_is_dropped_and_the_others_stay(quote):
    assert kept(entry(quote), entry("darker", "steps")) == ["steps"]


@pytest.mark.parametrize("quote", [None, 7, ["darker"]])
def test_a_missing_or_odd_quote_costs_that_entry_not_the_answer(quote):
    assert kept(entry(quote), entry("darker", "steps")) == ["steps"]


def test_the_quote_is_asked_first_and_only_of_a_first_run():
    items = framing.build_json_schema(FIRST)["properties"]["advice"]["items"]
    assert list(items["properties"]) == items["required"] == ["quote", "key", "value", "why"]

    plain = framing.build_json_schema(PLAIN)["properties"]["advice"]["items"]
    assert list(plain["properties"]) == plain["required"] == ["key", "value", "why"]
    assert validate_output(answer(entry("contrast")), PLAIN).reason == "advice_fields_invalid"
    assert validate_output(answer(entry()), PLAIN).code is OutcomeCode.SUGGESTION


def test_ordinary_advice_is_never_filtered():
    advice = validate_output(answer(entry()), PLAIN).suggestion.setting_advice

    assert asked_settings(PLAIN, advice, {"cfg": {"kind": "seed"}}) == advice


#: A form with both kinds that need naming, one choice list in each of the two shapes.
NAMED_SPECS = {
    "preset": {
        "kind": "choice",
        "choices": [{"id": "g", "label": "Gentle drift"}, {"id": "w", "label": "Wild drift"}],
    },
    "sampler": {"kind": "choice", "choices": ["Euler a", "Heun a"]},
    "seed": {"kind": "seed"},
    "steps": {"kind": "integer"},
}
NAMED = replace(
    FIRST,
    goal_text="Let it have a gentle drift with Euler, keep the seed or use 41, and a drift.",
    setting_lines=tuple((key, key) for key in NAMED_SPECS),
)


@pytest.mark.parametrize(
    ("key", "value", "quote", "kept_"),
    [
        ("preset", "g", "a gentle drift", True),
        ("preset", "Gentle drift", "gentle", True),
        ("preset", "w", "a gentle drift", False),  # names the other one
        ("preset", "g", "and a drift", False),  # a word every choice carries
        ("preset", "Calm", "a gentle drift", False),  # not a choice
        ("sampler", "Euler a", "with Euler", True),
        ("sampler", "Euler a", "a drift", False),  # "a" names nothing
        ("seed", "keep", "keep the seed", True),
        ("seed", "41", "use 41", True),
        ("seed", "42", "use 41", False),
        ("seed", "random", "a gentle drift", False),
        ("steps", "9", "a gentle drift", True),  # a number is a description's to ask for
    ],
)
def test_a_choice_and_a_seed_count_only_when_the_words_name_them(key, value, quote, kept_):
    advice = {"quote": quote, "key": key, "value": value, "why": "Asked for."}
    found = validate_output(answer(advice), NAMED)
    assert found.code is OutcomeCode.SUGGESTION, found.reason

    shown = asked_settings(NAMED, found.suggestion.setting_advice, NAMED_SPECS)

    assert [item.key for item in shown] == ([key] if kept_ else [])


def test_a_first_run_is_told_what_the_picked_action_already_does():
    named = replace(FIRST, done_by="Repair the sky.")

    assert "chosen from those words. Repair the sky." in framing.render_prompt(named)
    assert "action is already chosen" not in framing.render_prompt(FIRST)
    assert named.digest() != FIRST.digest()
    assert named.input_chars() == FIRST.input_chars() + len("Repair the sky.")
    with pytest.raises(ValueError, match="done_by"):
        replace(PLAIN, done_by="Repair the sky.")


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
