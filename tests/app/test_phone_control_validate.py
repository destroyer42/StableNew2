"""PHONE-CONTROL P0a: the one settings validator (design 5.4) and the descriptor builder (design 5.2)."""

from __future__ import annotations

import pytest

from src.app.phone_control.descriptors import choice_entry, entry, setting_set
from src.app.phone_control.validate import SettingError, unsafe_file_tag, validate_settings

SET = setting_set(
    "run_pack",
    [
        entry("denoise", "Denoise", "number", minimum=0.05, maximum=1.0, step=0.05),
        entry("steps", "Steps", "integer", minimum=4, maximum=80, step=1),
        entry("sampler", "Sampler", "choice", choices=[choice_entry("Euler"), "DPM++ 2M"]),
        entry("seed", "Seed", "seed", default="keep"),
        entry("extra", "Add to prompt", "text", default=""),
        entry("positive", "Prompt", "text", max_length=4000, default="recorded words"),
        entry("upscale", "Upscale", "toggle", default=False, group="advanced"),
    ],
    version=3,
)


def _refusal(values, **options):
    with pytest.raises(SettingError) as refused:
        validate_settings(options.pop("descriptor_set", SET), values, **options)
    return refused.value.code


def test_the_builder_leaves_out_what_does_not_apply_and_names_the_target():
    assert entry("seed", "Seed", "seed", default="keep") == {
        "key": "seed",
        "label": "Seed",
        "kind": "seed",
        "default": "keep",
    }
    assert choice_entry("Euler") == {"id": "Euler", "label": "Euler", "warnings": []}
    assert (SET["target"], SET["settings_version"]) == ("run_pack", 3)
    assert "action" not in SET and "hint" not in SET
    assert (
        setting_set("fix_face", [], version=1, hint="h", action="fix_face")["action"] == "fix_face"
    )
    with pytest.raises(ValueError):
        entry("a", "A", "brush")


def test_values_come_back_in_the_sets_order_and_a_number_outside_its_bounds_is_clamped():
    found = validate_settings(SET, {"upscale": True, "steps": 500, "denoise": 0.5})

    assert list(found.values.items()) == [("denoise", 0.5), ("steps", 80), ("upscale", True)]
    assert found.clamped == {"steps"}
    assert found.not_applied == () and found.policy_owned == ()


@pytest.mark.parametrize(
    "values",
    [
        {"denoise": "0.5"},
        {"denoise": True},
        {"denoise": float("nan")},
        {"steps": 20.5},
        {"sampler": "Unlisted"},
        {"sampler": 3},
        {"seed": "later"},
        {"seed": 1.5},
        {"upscale": "yes"},
        {"extra": 5},
        {"extra": "<lora:..\\x:1>"},
        {"extra": "a __styles/../secret__ look"},
        {"extra": "embedding:../x"},
        {"extra": "<embedding:C:\\x>"},
    ],
)
def test_a_wrong_value_is_refused(values):
    assert _refusal(values) == "setting_invalid"


def test_both_choice_shapes_are_listed_choices():
    for name in ("Euler", "DPM++ 2M"):
        assert validate_settings(SET, {"sampler": name}).values == {"sampler": name}


def test_seed_keep_and_empty_added_words_ask_for_todays_behaviour():
    assert validate_settings(SET, {"seed": "keep", "extra": "  "}).values == {}
    assert validate_settings(SET, {"seed": -1}).values == {"seed": "random"}
    # Where the field had words, emptying it is a change.
    assert validate_settings(SET, {"positive": ""}).values == {"positive": ""}


def test_text_is_plain_and_cut_at_the_fields_own_length():
    found = validate_settings(SET, {"extra": "a\x00b\n\tc " + "x" * 500, "positive": "y" * 500})

    assert found.values["extra"].startswith("a b c ") and len(found.values["extra"]) == 400
    assert found.values["positive"] == "y" * 500
    assert found.clamped == {"extra"}


def test_ordinary_wildcards_and_tags_by_name_pass():
    for words in ("__color__ dress", "<lora:detail:0.8>", "embedding:bad_hands", "2/3 view"):
        assert not unsafe_file_tag(words), words


def test_an_unknown_key_is_refused_unless_the_phone_rendered_an_older_set():
    assert _refusal({"cfg": 5}) == "setting_unknown"
    assert _refusal({"cfg": 5}, rendered_version=3) == "setting_unknown"

    found = validate_settings(SET, {"cfg": 5, "steps": 10}, rendered_version=2)

    assert found.values == {"steps": 10} and found.not_applied == ("cfg",)


def test_a_key_whose_meaning_changed_since_the_phone_rendered_it_is_stale():
    assert _refusal({"denoise": 0.5}, rendered_version=2, changed_in={"denoise": 3}) == (
        "settings_stale"
    )
    kept = validate_settings(SET, {"denoise": 0.5}, rendered_version=3, changed_in={"denoise": 3})
    assert kept.values == {"denoise": 0.5}


def test_a_key_the_model_policy_owns_is_not_applied():
    found = validate_settings(SET, {"steps": 10, "denoise": 0.5}, owned=("steps",))

    assert found.values == {"denoise": 0.5} and found.policy_owned == ("steps",)


@pytest.mark.parametrize("ticked", [{}, {"attest": False}, {"attest": "true"}, {"attest": 1}])
def test_an_attestation_must_be_ticked(ticked):
    attested = setting_set("make_video", [entry("attest", "Not explicit.", "attest")], version=1)

    assert _refusal(ticked, descriptor_set=attested) == "attest_required"
    assert validate_settings(attested, {"attest": True}).values == {"attest": True}
