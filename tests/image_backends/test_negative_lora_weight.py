"""LORA-NEGATIVE-WEIGHT-SILENT: a negative LoRA weight is used within a route's limits or refused, never dropped."""

from __future__ import annotations

import pytest

from src.gui.utils.lora_embedding_parser import parse_loras
from src.image_backends.comfy_sdxl_mapping import translate_prompt
from src.image_backends.forge_klein_lora import evaluate_klein_loras
from src.image_backends.forge_zimage_lora import (
    split_zimage_loras,
    zimage_lora_problems,
    zimage_lora_selection,
)
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_V8
from src.image_backends.sdxl_lora_fit import check_sdxl_loras

PINNED = ZIMAGE_PROFILE_V8.loras[0].logical_name


@pytest.mark.parametrize("name", [PINNED, "adapter"])
def test_z_image_reads_a_negative_tag_and_refuses_it_with_the_reason(name) -> None:
    prompt = f"a teapot <lora:{name}:-1.0>"

    problems, decisions, tags = zimage_lora_selection(ZIMAGE_PROFILE_V8, prompt, lambda: None)

    assert [(tag.name, tag.weight) for tag in tags] == [(name, -1.0)]
    assert [decision.name for decision in decisions] == [name]
    assert split_zimage_loras(prompt)[1].strip() == "a teapot"
    assert "strength -1 is outside 0.4 to 1" in " ".join(
        zimage_lora_problems(ZIMAGE_PROFILE_V8, tags)
    )


@pytest.mark.parametrize("weight", ["-1.0", "-0.5"])
def test_the_prompt_parser_keeps_a_negative_weight(weight) -> None:
    found = parse_loras(f"<lora:adapter:{weight}> {{lora:other:{weight}}}")

    assert sorted((ref.name, ref.weight) for ref in found) == [
        ("adapter", float(weight)),
        ("other", float(weight)),
    ]


def test_sdxl_keeps_a_negative_weight_and_holds_it_to_its_range() -> None:
    translation = translate_prompt("a teapot <lora:adapter:-1.0>")

    assert [(lora.name, lora.weight) for lora in translation.loras] == [("adapter", -1.0)]
    assert check_sdxl_loras("<lora:adapter:-1.0>", resolver=None).problems == ()
    assert (
        "outside the SDXL range" in check_sdxl_loras("<lora:adapter:-3>", resolver=None).problems[0]
    )


def test_the_profile_routes_refuse_a_negative_weight_by_name() -> None:
    problems, _decisions, tags = evaluate_klein_loras(
        max_loras=2, prompt="<lora:adapter:-1.0>", resolver=None
    )

    assert [tag.weight for tag in tags] == [-1.0]
    assert any("weight -1 is outside the supported range" in problem for problem in problems)
