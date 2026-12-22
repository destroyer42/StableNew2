"""RECIPES-3 RC-2: the pure apply planner (``src/video/clip_recipe_apply.py``).

No Tk, store, file or network: a recipe is a few fields, the PC's engines are the real installed workflow records from
the production controller. Covers what applies, what is skipped and *named* (never dropped silently), the order the form
needs, the saved direction (``values_to_save``), the provenance record and the consistency of this module's tables with
the recipe forms the phone publishes.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from src.video.clip_recipe_apply import (
    ANIMATE_LIMITS,
    CONTINUE_LIMITS,
    LABELS,
    TARGET_KEYS,
    WRITE_ORDER,
    ApplyContext,
    FormFacts,
    SaveFacts,
    edited_keys,
    normalize_recipe_record,
    plan,
    recipe_record,
    save_target,
    values_to_save,
)
from src.video.finishing_controls import (
    DEFAULT_SMOOTH_FACTOR,
    DEFAULT_SMOOTH_METHOD,
    SMOOTH_FACTOR_CHOICES,
)
from src.video.motion_presets import NO_PRESET_ID
from src.video.workflow_tasks import (
    TASK_ANIMATE,
    TASK_BATCH,
    TASK_BETWEEN,
    TASK_CONTINUE,
    TASK_FOLLOW_CLIP,
    TASK_SEQUENCE,
)
from tests.helpers.make_video_313 import RECOMMENDED_ID, TI2V_ID, make_app

EXPERIMENTAL_ID = "wan22_i2v_a14b_4step_ck_v1"
RETIRED_ID = "hunyuan_video15_i2v_480p_8step_v1"
BETWEEN_ID = "ltx25_distilled_flf_v1"
FOLLOW_ID = "wan_animate2_drive_i2v_v1"


@pytest.fixture(scope="module")
def context(tmp_path_factory) -> ApplyContext:
    _app, controller, _service = make_app(tmp_path_factory.mktemp("records"))
    return ApplyContext(
        {record["workflow_id"]: record for record in controller.list_workflow_specs()}
    )


def recipe(target: str = "make_video", **values: Any) -> Any:
    return SimpleNamespace(
        recipe_id="clip-abc123", revision=3, name="Rain walk", target=target, values=values
    )


def form(mode: str = TASK_ANIMATE, engine: str = RECOMMENDED_ID, **facts: Any) -> FormFacts:
    return FormFacts(mode=mode, engine_id=engine, **facts)


def keys(applied) -> list[str]:
    return [item.key for item in applied.sets]


def skipped_labels(applied) -> list[str]:
    return [item.label for item in applied.skipped]


# -- what applies ------------------------------------------------------------------------------------------------------


def test_a_make_a_clip_recipe_sets_each_value_in_the_forms_order(context):
    applied = plan(
        recipe(
            workflow_id=TI2V_ID,
            preset="walk",
            duration_seconds=2.0,
            motion="slow walk",
            prompt="a keeper",
            negative="blurry",
            seed=7,
            smooth=False,
        ),
        form(),
        context,
    )
    assert keys(applied) == [
        "engine",
        "preset",
        "length",
        "motion",
        "prompt",
        "negative",
        "seed",
        "smooth",
    ]
    assert keys(applied) == sorted(keys(applied), key=WRITE_ORDER.index)  # the order the form needs
    assert applied.get("engine").value == TI2V_ID
    assert applied.get("length").value == 49 and applied.get("seed").value == "7"
    assert applied.skipped == ()
    assert applied.recipe_id == "clip-abc123" and applied.revision == 3


def test_nothing_is_set_for_a_key_the_recipe_does_not_hold(context):
    applied = plan(recipe(prompt="only this"), form(), context)
    assert keys(applied) == ["prompt"] and applied.skipped == ()


def test_the_summary_says_what_was_filled_and_what_was_not(context):
    applied = plan(recipe(prompt="x", frame="last"), form(), context)
    text = applied.summary()
    assert text.startswith("Filled from “Rain walk”: prompt")
    assert "Not applied: start frame (this form has no start frame)" in text
    assert any("start frame" in line.lower() for line in applied.details())


# -- engines ----------------------------------------------------------------------------------------------------------


def test_an_engine_this_pc_does_not_have_is_named(context):
    applied = plan(recipe(workflow_id="no_such_engine_v9"), form(), context)
    assert keys(applied) == []
    [item] = applied.skipped
    assert item.label == "Engine" and "no_such_engine_v9" in item.reason
    assert "not installed" in item.reason


def test_a_retired_engine_is_named_not_chosen(context):
    applied = plan(recipe(workflow_id=RETIRED_ID), form(), context)
    assert keys(applied) == [] and "retired" in applied.skipped[0].reason


def test_an_experimental_engine_asks_to_show_experimental_and_never_consents(context):
    applied = plan(recipe(workflow_id=EXPERIMENTAL_ID), form(), context)
    assert keys(applied) == ["show_experimental", "engine"]
    assert applied.get("engine").value == EXPERIMENTAL_ID
    again = plan(recipe(workflow_id=EXPERIMENTAL_ID), form(show_experimental=True), context)
    assert keys(again) == ["engine"]


def test_an_engine_needing_a_driver_or_end_image_is_not_chosen_in_prompt_only(context):
    for engine in (FOLLOW_ID, BETWEEN_ID):
        applied = plan(recipe(workflow_id=engine), form(), context)
        assert keys(applied) == [] and "does not take" in applied.skipped[0].reason


@pytest.mark.parametrize("mode", [TASK_CONTINUE, TASK_FOLLOW_CLIP, TASK_BETWEEN, TASK_SEQUENCE])
def test_the_other_modes_keep_their_own_engine(context, mode):
    applied = plan(recipe(workflow_id=TI2V_ID), form(mode), context)
    assert "engine" not in keys(applied)
    assert skipped_labels(applied) == ["Engine"]


# -- length ------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "seconds, frames, word",
    [(5.1, 81, ""), (0.1, 17, "shortest"), (60.0, 241, "longest"), (2.3, 37, "")],
)
def test_a_length_becomes_the_nearest_legal_one_and_says_so(context, seconds, frames, word):
    applied = plan(recipe(duration_seconds=seconds), form(), context)
    write = applied.get("length")
    assert write.value == frames
    assert word in write.note or word == ""
    if word:
        assert "moved from" in write.note


def test_a_length_is_named_when_the_engine_has_a_fixed_length(context):
    context = ApplyContext({"fixed": {"workflow_id": "fixed"}, **context.records})
    applied = plan(recipe(duration_seconds=2.0), form(engine="fixed"), context)
    assert keys(applied) == [] and "fixed length" in applied.skipped[0].reason


def test_follow_mode_lets_the_driving_video_decide(context):
    applied = plan(recipe(duration_seconds=2.0), form(TASK_FOLLOW_CLIP, FOLLOW_ID), context)
    assert "driving video" in applied.get("length").note
    assert applied.get("length").detail["seconds"] == 2.0


def test_multi_shot_names_the_per_shot_settings(context):
    applied = plan(
        recipe(duration_seconds=2.0, seed=4, motion="x", prompt="shared", negative="n"),
        form(TASK_SEQUENCE),
        context,
    )
    assert keys(applied) == ["prompt", "negative"]
    assert sorted(skipped_labels(applied)) == ["Length", "Motion words", "Seed"]
    assert all("each shot has its own" in item.reason for item in applied.skipped)


# -- text, seed, presets -----------------------------------------------------------------------------------------------


def test_text_is_one_line_and_cut_at_the_forms_bound(context):
    applied = plan(recipe(prompt="a  b\n c", motion="m" * 1500), form(), context)
    assert applied.get("prompt").value == "a b c"
    motion = applied.get("motion")
    assert len(motion.value) == ANIMATE_LIMITS["motion"] and "cut to" in motion.note


def test_continue_takes_longer_motion_text_than_the_prompt_only_form(context):
    assert CONTINUE_LIMITS["motion"] >= ANIMATE_LIMITS["motion"]
    text = "w " * 400
    applied = plan(recipe("continue_clip", motion=text.strip()), form(TASK_CONTINUE), context)
    assert len(applied.get("motion").value) <= CONTINUE_LIMITS["motion"]


def test_follow_names_the_driver_engines_own_words_box(context):
    applied = plan(recipe(motion="x"), form(TASK_FOLLOW_CLIP, FOLLOW_ID), context)
    assert keys(applied) == [] and "driving-video engine" in applied.skipped[0].reason


@pytest.mark.parametrize(
    "value, expected",
    [("random", ""), (5, "5"), (0, "0")],
)
def test_seed_values(context, value, expected):
    assert plan(recipe(seed=value), form(), context).get("seed").value == expected


def test_keep_is_the_earlier_clips_seed_only_in_a_rerun(context):
    rerun = plan(recipe("rerun_clip", seed="keep"), form(rerun=True, parent_seed=99), context)
    assert rerun.get("seed").value == "99"
    plain = plan(recipe("rerun_clip", seed="keep"), form(), context)
    assert keys(plain) == [] and "no earlier clip" in plain.skipped[0].reason


def test_an_unknown_preset_is_named(context):
    applied = plan(recipe(preset="no-such-preset"), form(), context)
    assert keys(applied) == [] and "no-such-preset" in applied.skipped[0].reason


def test_more_and_less_motion_step_the_preset_in_prompt_only_and_are_named_elsewhere(context):
    stepped = plan(recipe("rerun_clip", preset="walk", more_motion=True), form(), context)
    assert stepped.get("preset").value != "walk"
    assert "more motion" in stepped.get("preset").note
    elsewhere = plan(recipe("rerun_clip", more_motion=True), form(TASK_CONTINUE), context)
    assert skipped_labels(elsewhere) == ["More motion"]


def test_between_images_has_no_movement_chip(context):
    applied = plan(recipe(preset="walk"), form(TASK_BETWEEN, BETWEEN_ID), context)
    assert keys(applied) == [] and "no Movement chip" in applied.skipped[0].reason


def test_an_engine_that_reads_no_negative_prompt_names_it(context):
    hidden = {"hidden": {"workflow_id": "hidden", "form_visibility": {"negative_prompt": False}}}
    applied = plan(
        recipe(negative="n"), form(engine="hidden"), ApplyContext({**context.records, **hidden})
    )
    assert keys(applied) == [] and "negative prompt" in applied.skipped[0].reason


# -- Continue ----------------------------------------------------------------------------------------------------------


def test_g11_smooth_is_applied_in_continue(context):
    """PR #661: the Continue form's Smooth playback box controls smoothing, so ``smooth`` is a real field there."""

    for value in (True, False):
        applied = plan(recipe(smooth=value), form(TASK_CONTINUE), context)
        assert applied.get("smooth").value is value
        assert applied.skipped == ()


def test_a_continue_recipe_in_make_a_clip_says_the_hand_off_was_skipped(context):
    applied = plan(
        recipe(
            "continue_clip",
            prompt="p",
            negative="n",
            motion="m",
            duration_seconds=2.0,
            frame="last",
        ),
        form(),
        context,
    )
    assert keys(applied) == ["length", "motion", "prompt", "negative"]
    assert skipped_labels(applied) == ["Start frame"]


def test_a_frame_applies_only_in_continue(context):
    assert keys(plan(recipe("continue_clip", frame="last"), form(TASK_CONTINUE), context)) == [
        "frame"
    ]
    assert (
        plan(recipe("continue_clip", frame="sharpest"), form(TASK_CONTINUE), context).skipped == ()
    )


def test_several_images_is_prompt_only_motion_with_a_list(context):
    batch = plan(recipe(preset="walk", seed=4), form(TASK_BATCH), context)
    single = plan(recipe(preset="walk", seed=4), form(TASK_ANIMATE), context)
    assert keys(batch) == keys(single)


# -- helpers -----------------------------------------------------------------------------------------------------------


def test_helper_slots_name_what_this_pc_cannot_use(context):
    applied = plan(recipe(helper_1="not-a-helper"), form(), context)
    assert "helpers" not in keys(applied) or applied.get("helpers").value == []
    assert any("not-a-helper" in item.reason for item in applied.skipped)


def test_helpers_are_named_when_the_engine_takes_none(context):
    applied = plan(recipe(helper_1="not-a-helper"), form(engine=TI2V_ID), context)
    assert keys(applied) == []
    assert "takes no helper LoRAs" in applied.skipped[0].reason


# -- unknown keys ------------------------------------------------------------------------------------------------------


def test_a_key_this_form_no_longer_has_is_named(context):
    applied = plan(recipe(prompt="p", future_setting=3), form(), context)
    assert keys(applied) == ["prompt"]
    assert any(
        "future_setting" in item.label or "no longer has" in item.reason for item in applied.skipped
    )


# -- Save as recipe ----------------------------------------------------------------------------------------------------


def facts(mode: str = TASK_ANIMATE, **found: Any) -> SaveFacts:
    return SaveFacts(mode=mode, engine_choices=(RECOMMENDED_ID, TI2V_ID), **found)


def test_save_target_follows_the_mode_and_a_rerun():
    assert save_target(TASK_CONTINUE, False) == "continue_clip"
    assert save_target(TASK_ANIMATE, True) == "rerun_clip"
    assert save_target(TASK_BATCH, True) == "rerun_clip"
    assert save_target(TASK_FOLLOW_CLIP, True) == "make_video"
    assert save_target(TASK_ANIMATE, False) == "make_video"


def test_save_keeps_what_the_form_holds_and_nothing_it_does_not():
    saved = values_to_save(
        facts(
            engine_id=TI2V_ID,
            length_seconds=2.04,
            preset_id="walk",
            motion=" slow  walk ",
            prompt="a keeper\nby the sea",
            negative="blurry",
            seed="7",
            smooth=True,
        )
    )
    assert saved.target == "make_video" and saved.not_saved == ()
    assert saved.values == {
        "workflow_id": TI2V_ID,
        "duration_seconds": 2.0,
        "preset": "walk",
        "motion": "slow walk",
        "prompt": "a keeper by the sea",
        "negative": "blurry",
        "seed": 7,
        "smooth": True,
    }


def test_an_untouched_form_has_nothing_to_save():
    assert values_to_save(facts(prompt="  ", negative="\n")).values == {}


@pytest.mark.parametrize("seed, stored", [("", None), ("random", None), ("  12 ", 12)])
def test_save_seed(seed, stored):
    values = values_to_save(facts(seed=seed, prompt="p")).values
    assert values.get("seed") == stored


def test_save_names_what_no_recipe_key_keeps():
    saved = values_to_save(facts(prompt="p", unsaved=("Loop", "Upscale")))
    assert [label for label, _ in saved.not_saved] == ["Loop", "Upscale"]
    assert saved.not_saved_text().startswith("Not saved in recipes: loop; upscale")


def test_save_in_follow_names_an_engine_a_make_clip_recipe_does_not_offer():
    saved = values_to_save(facts(TASK_FOLLOW_CLIP, engine_id=FOLLOW_ID, prompt="p"))
    assert "workflow_id" not in saved.values
    assert [label for label, _ in saved.not_saved] == ["Engine"]


def test_save_in_multi_shot_keeps_only_the_shared_words_and_avoid():
    saved = values_to_save(
        facts(
            TASK_SEQUENCE, prompt="shared", negative="n", motion="m", seed="3", length_seconds=2.0
        )
    )
    assert saved.values == {"prompt": "shared", "negative": "n"}
    assert saved.not_saved[0][0] == "Shots"


def test_a_continue_save_keeps_smooth_since_rc4_gave_the_continue_recipe_form_the_key():
    """Apply honours ``smooth`` in Continue (PR #661) and, since RC-4, the ``continue_clip`` recipe form (in
    ``phone_control/recipe_forms.py``) has the key, so a Continue save keeps it."""

    saved = values_to_save(facts(TASK_CONTINUE, prompt="p", smooth=False))
    assert saved.values["smooth"] is False
    assert saved.not_saved == ()


def test_a_continue_save_keeps_the_hand_off_when_it_is_sharpest_or_last():
    assert values_to_save(facts(TASK_CONTINUE, prompt="p", frame="last")).values["frame"] == "last"
    assert "frame" not in values_to_save(facts(TASK_CONTINUE, prompt="p", frame="")).values


def test_a_default_preset_is_not_saved():
    assert "preset" not in values_to_save(facts(prompt="p", preset_id=NO_PRESET_ID)).values


# -- provenance ----------------------------------------------------------------------------------------------------------


def test_recipe_record_round_trips_and_sorts_the_edited_keys():
    record = recipe_record("clip-abc", 2, ["seed", "motion", "motion"])
    assert record == {"id": "clip-abc", "revision": 2, "edited": ["motion", "seed"]}
    assert normalize_recipe_record(record) == record


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "clip-abc",
        {},
        {"id": "not a token!", "revision": 1},
        {"id": "clip-abc", "revision": 0},
        {"id": "clip-abc", "revision": True},
        {"id": "clip-abc", "revision": "1"},
        {"id": 5, "revision": 1},
    ],
)
def test_a_malformed_record_is_dropped_never_raised(bad):
    assert normalize_recipe_record(bad) is None


def test_a_record_with_a_bad_edited_list_keeps_the_id_and_revision():
    assert normalize_recipe_record({"id": "clip-abc", "revision": 1, "edited": "motion"}) == {
        "id": "clip-abc",
        "revision": 1,
        "edited": [],
    }
    found = normalize_recipe_record(
        {"id": "clip-abc", "revision": 1, "edited": ["seed", "bad key!", 5, "seed"]}
    )
    assert found["edited"] == ["seed"]


def test_edited_keys_are_what_differs_from_the_applied_baseline():
    assert edited_keys({"a": 1, "b": 2}, {"a": 1, "b": 3}) == ["b"]
    assert edited_keys({"a": 1}, {"a": 1}) == []


# -- consistency with the recipe forms the phone publishes ------------------------------------------------------------


def test_the_target_key_sets_match_the_published_recipe_forms():
    from src.app.phone_control import recipe_forms

    for target in ("make_video", "rerun_clip", "continue_clip"):
        form_keys = {setting["key"] for setting in recipe_forms.clip_form(target)["settings"]}
        assert set(TARGET_KEYS[target]) == {
            key for key in form_keys if not key.startswith(("helper_", "ltx_lora"))
        }, target
        # The LTX LoRA's file hash is saved with a recipe and is no setting of the form.
        assert {key for key in form_keys if key.startswith("ltx_lora")} == {
            "ltx_lora",
            "ltx_lora_strength",
        }, target
        assert {key for key in form_keys if key.startswith("helper_")} == {
            f"helper_{number}{half}" for number in (1, 2) for half in ("", "_high", "_low")
        }


def test_the_text_limits_match_the_published_forms():
    from src.app.phone_control import recipe_forms

    def limits(target):
        return {
            item["key"]: item.get("max_length")
            for item in recipe_forms.clip_form(target)["settings"]
            if item["key"] in ("prompt", "negative", "motion")
        }

    for key, bound in limits("make_video").items():
        assert ANIMATE_LIMITS[key] == bound, key
    for key, bound in limits("continue_clip").items():
        assert CONTINUE_LIMITS[key] == bound, key


def test_every_recipe_key_has_a_label():
    for target, found in TARGET_KEYS.items():
        for key in found:
            if not key.startswith("helper_"):
                assert key in LABELS, (target, key)


# -- VIDEO-13-RECIPE-METHOD: the smoothing method and factor -------------------------------------------------------------


def test_a_film_clip_saves_its_method_and_factor_and_a_default_saves_neither():
    saved = values_to_save(facts(prompt="p", smooth=True, smooth_method="film", smooth_factor="4"))
    assert saved.values["smooth_method"] == "film"
    assert saved.values["smooth_factor"] == "4"
    plain = values_to_save(
        facts(prompt="p", smooth=True, smooth_method="rife", smooth_factor="auto")
    )
    assert not {"smooth_method", "smooth_factor"} & set(plain.values)
    assert not {"smooth_method", "smooth_factor"} & set(values_to_save(facts(prompt="p")).values)


def test_the_method_and_factor_are_applied_with_the_form_s_own_words(context):
    applied = plan(recipe(smooth_method="film", smooth_factor="4"), form(), context)
    assert applied.get("smooth_method").value == "film"
    assert applied.get("smooth_method").shown == "FILM (experimental)"
    assert applied.get("smooth_factor").value == "4"
    assert applied.skipped == ()


def test_an_old_recipe_without_the_method_resets_it_to_the_default(context):
    """VIDEO-13-RECIPE-RESET: no key means RIFE, not whatever the Finish panel last held."""

    applied = plan(recipe(smooth=True), form(smooth_method="film"), context)
    write = applied.get("smooth_method")
    assert (write.value, write.shown) == (DEFAULT_SMOOTH_METHOD, "RIFE")
    assert "smooth_factor" not in keys(applied)
    assert "smooth_method" not in keys(
        plan(recipe(smooth=True), form(), context)
    )  # already the default: no noise


def test_an_old_recipe_without_the_factor_resets_it_to_the_default(context):
    """VIDEO-13-RECIPE-FACTOR: no key means the default factor, not the one of the recipe applied before."""

    applied = plan(recipe(smooth=True), form(smooth_factor="4"), context)
    write = applied.get("smooth_factor")
    assert (write.value, write.shown) == (
        DEFAULT_SMOOTH_FACTOR,
        dict(SMOOTH_FACTOR_CHOICES)[DEFAULT_SMOOTH_FACTOR],
    )
    assert "smooth_method" not in keys(applied)
    kept = plan(recipe(smooth_factor="2"), form(smooth_factor="4"), context)
    assert kept.get("smooth_factor").value == "2"


def test_a_recipe_with_the_method_keeps_its_value(context):
    assert (
        plan(recipe(smooth_method="film"), form(smooth_method="film"), context)
        .get("smooth_method")
        .value
        == "film"
    )


def test_an_unknown_method_is_skipped_with_a_reason(context):
    applied = plan(recipe(smooth_method="magic", smooth_factor=True), form(), context)
    assert "smooth_method" not in keys(applied)
    assert skipped_labels(applied) == ["Smoothing method", "Smoothing factor"]
