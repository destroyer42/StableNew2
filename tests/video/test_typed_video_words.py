"""VIDEO-PROMPT-FIXES-LEFT: typed or pasted SDXL syntax is removed for a video model; plain text is left alone."""

from __future__ import annotations

import pytest

from src.video.scene_prompt_clean import typed_video_words


@pytest.mark.parametrize(
    "text",
    [
        "A woman walks. She waves (slowly), then stops.",
        "a 16:9 shot (16:9), the clock reads (at 12:30)",
        "camera [left] pans, camera [left] pans.",
        "",
    ],
)
def test_plain_words_are_sent_as_written(text):
    assert typed_video_words(text) == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a red dress <lora:style:0.8>", "a red dress"),
        ("(a red dress:1.2), smiling", "a red dress, smiling"),
        ("((soft light:1.1), haze:.9)", "soft light, haze"),
        ("smiling, embedding:easyneg", "smiling"),
        ("a garden BREAK a fountain", "a garden, a fountain"),
        ("<LyCo:x:1>", ""),
    ],
)
def test_sdxl_syntax_is_removed(text, expected):
    assert typed_video_words(text) == expected
