"""IMG-LORA-FAMILIES: the PC LoRA menu lists what fits the chosen model and says what it leaves out."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src.assets.compatibility import CompatibilityStatus
from src.gui_v2.adaptation_notice import compact_adaptation_notice
from src.gui_v2.lora_browser import menu_loras, project_adapter
from src.image_backends.comfy_qwen_image_profile import QWEN_IMAGE_21_PROFILE_V2
from src.image_backends.diffusers_ideogram4_profile import IDEOGRAM4_PROFILE_V4
from src.image_backends.forge_flux1_profile import FLUX1_DEV_PROFILE_V3
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_V8
from src.image_backends.model_policy import policy_for_profile
from tests.gui_v2.test_lora_browser_240 import panel, resource  # noqa: F401

PIN = ZIMAGE_PROFILE_V8.loras[0].logical_name


def _file(name, base_model=""):
    location = SimpleNamespace(
        sidecar_metadata={"baseModel": base_model} if base_model else {},
        embedded_metadata={},
    )
    profile = SimpleNamespace(status=CompatibilityStatus.UNKNOWN, family=None, evidence=())
    return resource(
        name,
        record=SimpleNamespace(
            sha256="c" * 64, embedded_metadata={}, locations=(location,), compatibility=profile
        ),
    )


FILES = [_file("flux", "Flux.1 D"), _file("turbo", "Z-Image-Turbo"), _file(PIN), _file("silent")]


@pytest.mark.parametrize(
    ("profile", "listed", "other", "unknown"),
    [(FLUX1_DEV_PROFILE_V3, ["flux"], 1, 2), (ZIMAGE_PROFILE_V8, ["turbo", PIN], 1, 1)],
)
def test_the_menu_lists_only_what_fits_and_counts_the_rest(profile, listed, other, unknown):
    names, note = menu_loras(FILES, policy_for_profile(profile))
    assert names == listed
    assert note.startswith(f"{other + unknown} hidden because")
    assert f"{other} made for another model" in note
    assert f"{unknown} not clearly labelled" in note


def test_without_a_chosen_model_everything_is_listed():
    assert menu_loras(FILES, None) == ([item.name for item in FILES], "")


@pytest.mark.parametrize(
    ("profile", "words"),
    [
        (IDEOGRAM4_PROFILE_V4, "older version of the Ideogram 4 profile has no step that loads"),
        (QWEN_IMAGE_21_PROFILE_V2, "older version of the workflow has no step that loads a LoRA"),
    ],
)
def test_models_with_loras_off_say_why(profile, words):
    names, note = menu_loras(FILES, policy_for_profile(profile))
    assert names == [] and note.startswith("4 hidden.") and words in note


def test_the_browser_judges_by_the_chosen_models_own_rule():
    flux, zimage = policy_for_profile(FLUX1_DEV_PROFILE_V3), policy_for_profile(ZIMAGE_PROFILE_V8)
    assert project_adapter(FILES[0], flux).compatibility.startswith("Possibly compatible")
    assert project_adapter(FILES[1], zimage).compatibility.startswith("Possibly compatible")
    wrong = project_adapter(FILES[0], zimage)
    assert wrong.compatibility == "Incompatible with target policy" and "Flux.1 D" in wrong.reason
    assert ".civitai.info" in project_adapter(FILES[3], flux).reason


def test_changing_the_model_refilters_the_menu_and_keeps_the_selection(panel):  # noqa: F811
    panel._resources = {item.name: item for item in FILES}
    panel._available_loras = list(panel._resources)
    selected = ("flux", SimpleNamespace(get=lambda: 0.8), None)
    panel._lora_entries = [selected]
    panel._entry_widgets["flux"] = MagicMock()  # its row: slider and labels
    panel.lora_name_var.set("flux")
    panel.set_model_policy(policy_for_profile(ZIMAGE_PROFILE_V8), "z")
    assert panel.lora_name_combo["values"] == sorted([PIN, "turbo"], key=str.casefold)
    assert panel.lora_name_var.get() == "" and panel.fit_status.get().startswith("2 hidden")
    assert panel._lora_entries == [selected]
    panel.set_model_policy(policy_for_profile(FLUX1_DEV_PROFILE_V3), "f")
    assert panel.lora_name_combo["values"] == ["flux"]


@pytest.mark.parametrize(
    ("cause", "words"),
    [
        ("model_not_named", "does not say which model it was made for"),
        ("not_located", "its file was not found"),
        ("conflicting", "names more than one model"),
    ],
)
def test_the_preview_line_says_why_a_lora_was_left_out(cause, words):
    operation = {"code": "lora_dropped_unverified", "details": {"cause": cause}}
    notice = compact_adaptation_notice({"status": "adapted", "operations": [operation]})
    assert "LoRA left out" in notice and words in notice
