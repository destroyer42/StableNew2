"""VIDEO-PROMPT-FIXES: clip scene cleaning, the join, the motion limit, the CFG-1 negative note, the SDXL negative."""

from __future__ import annotations

from src.utils.negative_helpers_v2 import (
    dedupe_prompt_terms,
    merge_global_negative,
    new_global_terms,
)
from src.video.motion_intent import MOTION_PHRASE_MAX, compose_prompt, split_composed_prompt
from src.video.scene_prompt_clean import clip_scene_from_picture_prompt, terms_of
from src.video.video_workflow_intent import negative_prompt_has_no_effect

GLOBAL = "masterpiece, best quality, highly detailed, gorgeous"
SDXL = (
    "masterpiece, best quality, (highly detailed:1.2), gorgeous, EasyPositiveV2, "
    "a woman with (chocolate-brown hair:1.3) standing at a window, [soft light], "
    "<lora:detail_xl:0.8>, embedding:fantasy_style, BREAK her mouth slightly open"
)


def test_picture_prompt_loses_sdxl_syntax_and_global_tail() -> None:
    scene = clip_scene_from_picture_prompt(SDXL, [*terms_of(GLOBAL), "EasyPositiveV2"])
    assert (
        scene
        == "a woman with chocolate-brown hair standing at a window, soft light, her mouth slightly open"
    )
    for bad in ("<", ">", "(", ")", "[", ":1.", "lora", "embedding", "masterpiece"):
        assert bad not in scene


def test_join_after_sentence_end_uses_a_space() -> None:
    assert (
        compose_prompt("She opens her mouth.", "He pulls back")
        == "She opens her mouth. He pulls back"
    )
    assert compose_prompt("Really?", "he runs") == "Really? he runs"
    assert compose_prompt("a woman, ", "she waves") == "a woman, she waves"
    composed = compose_prompt("mouth.", "He pulls")
    assert split_composed_prompt(composed, "He pulls") == ("mouth.", "He pulls")
    assert split_composed_prompt(compose_prompt("a room", "she waves"), "she waves") == (
        "a room",
        "she waves",
    )


def test_motion_limit_is_the_continue_limit() -> None:
    assert MOTION_PHRASE_MAX == 1000


def test_negative_has_no_effect_at_cfg_one() -> None:
    assert negative_prompt_has_no_effect({"fixed_settings": {"cfg": 1}})
    assert negative_prompt_has_no_effect({"operator_projection": {"fixed_settings": {"cfg": 1.0}}})
    assert not negative_prompt_has_no_effect({"fixed_settings": {"cfg": 5.0}})
    assert not negative_prompt_has_no_effect({"fixed_settings": {}})
    assert not negative_prompt_has_no_effect({})


def test_negative_terms_are_deduplicated_in_order() -> None:
    assert dedupe_prompt_terms("Blurry, bad quality, blurry , distorted, BAD QUALITY, cat") == (
        "Blurry, bad quality, distorted, cat"
    )
    final = merge_global_negative("cat, blurry", "blurry, bad quality, blurry")[1]
    assert final == "cat, blurry, bad quality"


def test_only_the_global_terms_are_deduplicated_never_the_rows_own_text() -> None:
    assert merge_global_negative("bad, bad", "GLOBAL")[1] == "bad, bad, GLOBAL"
    assert merge_global_negative("bad, bad", "bad")[1] == "bad, bad"
    assert new_global_terms("A, a, B", "b") == "A"


def test_a_weighted_group_is_one_term_and_never_loses_a_bracket() -> None:
    own = "(worst quality, low quality:1.2), text"
    assert new_global_terms("(worst quality, low quality:1.4), Text, blurry", own) == (
        "(worst quality, low quality:1.4), blurry"
    )
    assert new_global_terms("(Worst quality,  low quality:1.2), blurry", own) == "blurry"
    assert dedupe_prompt_terms(r"smile \(, cat, [a, b], cat, [a, b]") == r"smile \(, cat, [a, b]"
