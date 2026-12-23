"""VIDEO-PROMPT-FIXES-LEFT: what the pack resolver sends today, pinned because changing it changes existing packs.

Pieces are joined with commas. Three oddities stay: text lines after a row's first are joined with a space (in the pack
parser), a trailing comma in a line gives ",,", and a negative repeated within the row's own text is kept.
"""

from __future__ import annotations

from src.pipeline.prompt_pack_parser import parse_prompt_pack_text
from src.pipeline.resolution_layer import UnifiedPromptResolver


def _resolve(text, **kwargs):
    row = parse_prompt_pack_text(text)[0]
    return UnifiedPromptResolver().resolve_from_pack(pack_row=row, **kwargs)


def test_words_are_never_run_together_and_the_rows_own_negative_is_kept():
    found = _resolve(
        "masterpiece\nred dress\nstanding, smiling\nneg: blurry, extra fingers",
        pack_negative="blurry, watermark",
    )
    assert found.positive == "masterpiece, red dress standing, smiling"
    assert found.negative == "blurry, watermark, blurry, extra fingers"


def test_tags_and_weighted_groups_stay_whole():
    found = _resolve(
        "masterpiece,\na woman <lora:a:0.8> <lora:b:0.5>\nneg: (bad hands, blurry:1.3)",
        global_negative="blurry, lowres",
    )
    assert found.positive == "masterpiece,, a woman <lora:a:0.8> <lora:b:0.5>"
    assert found.negative == "blurry, lowres, (bad hands, blurry:1.3)"
