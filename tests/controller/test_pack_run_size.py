"""KLEIN-COMFY-SIZES: a chosen size changes that pack's run on that model, and nothing else."""

from __future__ import annotations

import pytest

from src.controller.app_controller_services.pack_run_size import PackRunSize, with_run_size

CHOICE = PackRunSize("klein.safetensors", (570, 1000), (576, 1008))


def config(model="klein.safetensors", width=570, height=1000) -> dict:
    return {"txt2img": {"model": model, "width": width, "height": height, "steps": 4}}


def test_the_chosen_size_is_used_and_said() -> None:
    before = config()
    sized, note = with_run_size(before, CHOICE)
    assert (sized["txt2img"]["width"], sized["txt2img"]["height"]) == (576, 1008)
    assert sized["txt2img"]["steps"] == 4
    assert "576x1008" in note and "570x1000" in note
    assert before == config()  # the pack's own settings are not written


@pytest.mark.parametrize(
    ("given", "choice"),
    [
        (config(), None),
        (config(model="other.safetensors"), CHOICE),
        (config(width=1024, height=1024), CHOICE),
        ({}, CHOICE),
    ],
    ids=["nothing-chosen", "another-model", "another-size", "no-settings"],
)
def test_anything_else_keeps_its_size(given, choice) -> None:
    assert with_run_size(given, choice) == (given, "")
