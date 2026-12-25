"""QWEN20-STEPS-CHOICE: which checkpoints offer the step choices, and the steps a job keeps."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.app.phone_control import pack_settings, run_pack
from src.image_backends.comfy_qwen_image_profile import install_qwen_structure_lookup
from src.image_backends.qwen_step_choices import step_choices_for_model
from tests.helpers.review_gateway_fakes import validate_def

QWEN = "qwen_image_fp8_e4m3fn.safetensors"
SDXL = "juggernaut.safetensors"


@pytest.fixture(autouse=True)
def qwen_20b_known():
    """The installed app knows Qwen-Image 20B by the file's structure; here by its name."""

    previous = install_qwen_structure_lookup(lambda name: name == QWEN)
    yield
    install_qwen_structure_lookup(previous)


def test_only_qwen_image_20b_offers_the_choice() -> None:
    assert [value for value, _ in step_choices_for_model(QWEN)] == [8, 20, 40]
    assert step_choices_for_model("qwen_image_2.1_int8_convrot.safetensors") == ()
    assert step_choices_for_model(SDXL) == step_choices_for_model("") == ()


def test_the_phone_section_names_the_checkpoints_and_the_pc_current_one() -> None:
    resources = {"models": [QWEN, SDXL]}
    named = {name: choice for choice, name in run_pack._named(resources, "model").items()}
    host = SimpleNamespace(current_checkpoint=lambda: QWEN)

    body = pack_settings.step_choices(resources, SimpleNamespace(host=host))

    assert body["checkpoints"] == [named[QWEN]]
    assert [option["value"] for option in body["options"]] == [8, 20, 40]
    assert body["current"] is True
    validate_def(body, "section_body_step_choices")
    none = pack_settings.step_choices({"models": [SDXL]}, None)
    assert none == {"options": [], "checkpoints": [], "current": False}
    validate_def(none, "section_body_step_choices")
