"""Characterisation of every image-path LoRA tag pattern: each caller keeps exactly the pattern it had before ``lora_syntax``.

``OLD`` holds the literal pattern text and flags each caller carried before they moved to ``src/prompting/lora_syntax.py``.
Two things are proved per caller: the live pattern has the same text and flags, and, on a shared set of tricky prompts,
``finditer`` (spans and groups) and ``sub`` give the same result as the old pattern.
"""

from __future__ import annotations

import importlib
import re

import pytest

from src.prompting.lora_syntax import compile_tag, opener_source, tag_source

IC = re.IGNORECASE

PROMPTS = [
    "",
    "plain prompt, no tag",
    "a cat <lora:cat_v2:0.8> sitting",
    "<lora:a:1><lora:b:0.5>",  # two tags touching
    "x <lora: spaced : 0.7 > y",  # spaces inside
    "x <  lora  :spaced:0.7> y",  # spaces before the word
    "<LORA:Upper:1.0> and <LyCo:loha_x:0.6>",
    "<lora:noweight>",
    "<lora:neg:-0.5>",
    "<lora:plus:+0.5>",
    "<lora:dot:.5> <lora:dec:5.>",
    "<lora:bad:abc>",
    "<lora:name:1.0:extra>",
    "<lora:folder/sub name:0.9>",
    "<lora:\u00e9l\u00e8ve_\u65e5\u672c:0.8>",  # unicode names
    "<lora:nested:<lora:inner:1>>",  # nested brackets
    "(<lora:in_paren:0.4>:1.2), [<lora:in_square:0.3>]",
    "{lora:brace:0.5} {lora:brace_noweight} <lora:angle:0.5>",
    "<lora:unterminated:0.5",
    "<lora::0.5> <lora:>",
    "<lyco:l:0.4> <hypernet:h:1> <hypernetwork:hw:1> <embedding:e> embedding:foo",
    "a, <lora:one:1>, b,<lora:two:1> , c,\n<lora:three:1>",
    "<lora:multi\nline:1>",
]

#: (module, attribute) -> (pattern text, flags) as each caller wrote it before the move.
OLD = {
    ("src.image_backends.comfy_qwen_image_lora", "_LORA_TAG"): (r"<\s*(?:lora|lyco)\s*:[^>]*>", IC),
    (
        "src.image_backends.comfy_sdxl_mapping",
        "_LORA_TAG",
    ): (r"<\s*(?:lora|lyco)\s*:\s*([^<>:]+?)\s*(?::\s*([-+]?\d*\.?\d+)\s*)?>", IC),
    ("src.image_backends.forge_klein_lora", "_LORA_TAG"): (r"<\s*(lora|lyco)\s*:([^>]*)>", IC),
    ("src.image_backends.forge_zimage_lora", "_LORA_TAG"): (
        r"<lora:([^<>:]+):([-+]?[0-9]*\.?[0-9]+)>",
        0,
    ),
    (
        "src.image_backends.ideogram4_caption",
        "_FOREIGN_TOKEN",
    ): (r"<\s*(?:lora|lyco|hypernet)\s*:|embedding\s*:", IC),
    ("src.prompting.prompt_intent_analyzer", "_LORA_NAME_RE"): (
        r"<\s*lora\s*:([^:>]+):([^>]+)>",
        IC,
    ),
    ("src.prompting.prompt_optimizer_orchestrator", "_LORA_RE"): (
        r"<\s*lora\s*:([^:>]+):([^>]+)>",
        IC,
    ),
    ("src.prompting.prompt_splitter", "_LORA_PATTERN"): (r"<\s*lora\s*:[^>]+>", IC),
    ("src.prompting.sdxl_prompt_optimizer", "_LORA_TOKEN_RE"): (r"<\s*lora\s*:[^>]+>", IC),
    ("src.pipeline.prompt_pack_parser", "LORA_TAG_RE"): (r"<lora:([^:>]+):([^>]+)>", 0),
    ("src.utils.prompt_txt_parser", "LORA_TAG_RE"): (r"<lora:([^:>]+):([^>]+)>", 0),
    ("src.learning.lora_composition", "_TOKEN"): (r"<\s*(?:lora|lyco)\s*:[^>]*>", IC),
    ("src.learning.lora_variant", "_LORA_TOKEN_RE"): (r"<lora:([^:>]+):([^>]+)>", IC),
    ("src.learning.lora_variant", "_LYCO_RE"): (r"<\s*lyco\s*:", IC),
    ("src.gui.utils.lora_embedding_parser", "_BRACE_PATTERN"): (
        r"\{lora:([^:}]+)(?::([-+]?[0-9.]+))?\}",
        0,
    ),
    ("src.gui.utils.lora_embedding_parser", "_ANGLE_PATTERN"): (
        r"<lora:([^:>]+)(?::([-+]?[0-9.]+))?>",
        0,
    ),
    ("src.image_backends.ideogram4_lora", "_ANY_TAG"): (r"<\s*(?:lora|lyco)\s*:[^>]*>", IC),
}
_TAG = r"<\s*(?:lora|lyco)\s*:[^>]*>"
OLD[("src.image_backends.ideogram4_lora", "_TAG_ITEM")] = (
    rf"[ \t]*,[ \t]*{_TAG}(?=[ \t]*(?:,|$))",
    IC,
)
OLD[("src.image_backends.ideogram4_lora", "_TAG_SPACED")] = (rf"[ \t]*{_TAG}[ \t]*", IC)

_VALIDATE_OLD = (r"<\s*(?:lora|lyco|embedding|hypernet(?:work)?)\s*:(?P<body>[^>]*)", IC)


def _results(pattern: re.Pattern[str], text: str):
    return (
        [(m.span(), m.groups(), m.groupdict()) for m in pattern.finditer(text)],
        pattern.sub(" ", text),
        pattern.sub("", text),
    )


def _check(live: re.Pattern[str], old_text: str, old_flags: int) -> None:
    assert live.pattern == old_text
    assert live.flags == re.compile(old_text, old_flags).flags
    old = re.compile(old_text, old_flags)
    for prompt in PROMPTS:
        assert _results(live, prompt) == _results(old, prompt), prompt


@pytest.mark.parametrize(
    ("where", "old"), list(OLD.items()), ids=[f"{m.split('.')[-1]}.{a}" for m, a in OLD]
)
def test_caller_pattern_unchanged(where, old):
    module, attr = where
    _check(getattr(importlib.import_module(module), attr), *old)


def test_validate_file_tag_pattern_unchanged():
    from src.app.phone_control import validate

    _check(validate._FILE_TAGS[0], *_VALIDATE_OLD)


def test_options_build_each_shape():
    assert tag_source(("lora",), body="any1") == r"<\s*lora\s*:[^>]+>"
    assert opener_source(("lora", "lyco")) == r"<\s*(?:lora|lyco)\s*:"
    assert opener_source(("lora",), spaced=False) == "<lora:"
    assert compile_tag(("lora",), spaced=False, ignore_case=False).flags == re.compile("x").flags
    assert tag_source(("lora",), body="name_opt_decimal", spaced=False, delimiters="brace") == (
        r"\{lora:([^:}]+)(?::([-+]?[0-9.]+))?\}"
    )
    assert tag_source(("lora",), body="named_any", close=False) == r"<\s*lora\s*:(?P<body>[^>]*)"


def test_shared_prompts_have_edge_cases():
    # the corpus must keep exercising the cases the brief names
    joined = "\n".join(PROMPTS)
    for needle in (
        "<lora:a:1><lora:b:0.5>",
        "-0.5",
        "<lora:noweight>",
        "\u65e5\u672c",
        "<lora:nested:<lora:inner:1>>",
    ):
        assert needle in joined
