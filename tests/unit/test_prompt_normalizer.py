from __future__ import annotations

import pytest

from src.prompting.prompt_normalizer import build_dedupe_key, normalize_for_match
from src.prompting.prompt_optimizer_config import PromptOptimizerConfig
from src.prompting.prompt_optimizer_errors import PromptConfigError
from src.prompting.prompt_optimizer_service import PromptOptimizerService


def test_normalize_for_match_collapses_case_and_spacing() -> None:
    assert normalize_for_match("  Beautiful   Woman  ") == "beautiful woman"


def test_build_dedupe_key_strips_weight_noise_but_keeps_lora_identity() -> None:
    assert build_dedupe_key("(Beautiful Woman:1.2)") == "(beautiful woman:1.2)"
    assert build_dedupe_key("<lora:foo:0.8>") == "<lora:foo:0.8>"


def test_build_dedupe_key_distinguishes_different_lora_weights() -> None:
    assert build_dedupe_key("<lora:foo:0.8>") != build_dedupe_key("<lora:foo:0.6>")


def test_build_dedupe_key_preserves_weighted_syntax_identity() -> None:
    assert build_dedupe_key("(Beautiful Woman:1.2)") != build_dedupe_key("beautiful woman")


def test_prompt_optimizer_config_round_trip() -> None:
    config = PromptOptimizerConfig.from_dict(
        {"enabled": False, "opt_out_pipeline_names": ["adetailer"]}
    )
    payload = config.to_dict()
    assert payload["enabled"] is False
    assert payload["opt_out_pipeline_names"] == ["adetailer"]


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"large_chunk_warning_threshold": 0}, "large_chunk_warning_threshold"),
        ({"subject_anchor_boost_min_chunk_count": 0}, "subject_anchor_boost_min_chunk_count"),
        ({"opt_out_pipeline_names": "adetailer"}, "opt_out_pipeline_names"),
    ],
)
def test_prompt_optimizer_config_validation_failures(
    payload: dict[str, object], message: str
) -> None:
    with pytest.raises(PromptConfigError, match=message):
        PromptOptimizerConfig.from_dict(payload)


@pytest.mark.parametrize("name", ["bad_hands", "bad-hands-5", "Bad_Hands"])
def test_an_embedding_named_like_words_in_the_prompt_survives(name: str) -> None:
    words = name.replace("_", " ").replace("-", " ").lower()
    negative = f"blurry, {words}, {name}, blurry"
    result = PromptOptimizerService(PromptOptimizerConfig()).optimize_prompts(words, negative)
    kept = result.negative.optimized_prompt.split(", ")
    assert {name, words} <= set(kept)
    assert kept.count("blurry") == 1


def test_plain_words_still_dedupe_across_a_hyphen() -> None:
    assert build_dedupe_key("long-haired woman") == build_dedupe_key("Long haired  woman")
