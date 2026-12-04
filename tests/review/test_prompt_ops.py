"""PHONE-BATCH PB-3b: the prompt operations (replace, remove, add) as a table of rules. Pure text."""

from __future__ import annotations

import pytest

from src.review.prompt_ops import PromptEdits, edit_negative, edit_positive, split_terms


def positive(text: str, **edits):
    return edit_positive(text, PromptEdits(**edits))


@pytest.mark.parametrize(
    "text, terms",
    [
        ("a fox, golden hour", ["a fox", "golden hour"]),
        ("a fox,\n  golden hour,", ["a fox", "golden hour"]),
        ("a (red, big:1.2) fox, snow", ["a (red, big:1.2) fox", "snow"]),
        ("<lora:fox:0.8>, a fox", ["<lora:fox:0.8>", "a fox"]),
        (r"a \(small\) fox, snow", [r"a \(small\) fox", "snow"]),
        ("a fox, (never closed, snow", ["a fox", "(never closed", "snow"]),
        ("", []),
    ],
)
def test_a_prompt_is_comma_separated_terms_and_brackets_hold_commas(text, terms):
    assert split_terms(text) == terms


def test_replace_works_on_whole_words_anywhere_and_keeps_a_weight():
    edited = positive(
        "a fox, (blue eyes:1.2), bright blue eyes, blueberry",
        replace_from="blue",
        replace_to="green",
    )

    assert edited.text == "a fox, (green eyes:1.2), bright green eyes, blueberry"
    assert edited.changed and edited.notes == ()


def test_replace_matches_a_phrase_ignoring_case_and_spacing():
    edited = positive(
        "A Fox,  BRIGHT   blue eyes", replace_from="blue eyes", replace_to="sharp eyes"
    )

    assert edited.text == "A Fox, BRIGHT sharp eyes"


def test_replace_with_nothing_takes_the_phrase_out_and_drops_an_emptied_term():
    edited = positive("a fox, (blurry:1.3), very blurry photo", replace_from="blurry")

    assert edited.text == "a fox, very photo"


def test_a_replace_that_finds_nothing_says_so_and_changes_nothing():
    edited = positive("a fox, snow", replace_from="rain", replace_to="sun")

    assert (edited.text, edited.changed, edited.notes) == (
        "a fox, snow",
        False,
        ('"rain" not found',),
    )


def test_remove_takes_whole_terms_only_and_says_when_a_word_is_inside_a_longer_phrase():
    edited = positive(
        "a fox, bright blue eyes, (blurry:1.3), Lowres", remove=("eyes", "blurry", "lowres", "nope")
    )

    assert edited.text == "a fox, bright blue eyes"
    assert edited.notes == ('"eyes" is inside a longer phrase: left as it is', '"nope" not found')


def test_add_goes_at_the_end_and_skips_a_term_that_is_already_there_in_any_weight():
    edited = positive("a fox, (sharp eyes:1.1)", add=("Sharp Eyes", "golden hour", "golden hour"))

    assert edited.text == "a fox, (sharp eyes:1.1), golden hour"


def test_tags_are_never_matched_or_changed():
    text = "<lora:blurry:0.8>, a fox, blurry"

    edited = positive(
        text, replace_from="blurry", replace_to="crisp", remove=("<lora:blurry:0.8>",)
    )

    assert edited.text == "<lora:blurry:0.8>, a fox, crisp"
    assert '"<lora:blurry:0.8>" not found' in edited.notes


def test_the_order_is_replace_then_remove_then_add():
    # Replace makes "sharp", remove then takes that very term out, add puts "sharp" back at the end.
    edited = positive(
        "a fox, blurry",
        replace_from="blurry",
        replace_to="sharp",
        remove=("sharp",),
        add=("sharp",),
    )

    assert edited.text == "a fox, sharp"


def test_an_edit_that_changes_nothing_is_not_changed():
    edited = positive("a fox, golden hour", add=("golden hour",), remove=("rain",))

    assert not edited.changed and edited.text == "a fox, golden hour"


def test_the_negative_prompt_only_takes_additions():
    edited = edit_negative("blurry, lowres", PromptEdits(negative_add=("watermark", "Blurry")))

    assert edited.text == "blurry, lowres, watermark"
    assert edit_negative("", PromptEdits(negative_add=("lowres",))).text == "lowres"


def test_an_unwrapped_term_with_a_colon_is_not_taken_for_a_weight():
    edited = positive("a fox: snowy, (x:1.5)", replace_from="x", replace_to="y")

    assert edited.text == "a fox: snowy, (y:1.5)"
