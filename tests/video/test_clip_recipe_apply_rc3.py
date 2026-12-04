"""RECIPES-3 RC-3: the row-level cases of the pure apply planner, and saving one row.

A row is one Storyboard Continue row or one Multi-shot shot. The planner is the same one as RC-2's (no second planner):
these tests pin the design's last column (one shot or row): what applies, what is skipped and *named*, and what a row
gives a recipe. No Tk, store, file or network.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from src.video.clip_recipe_apply import (
    MODE_ROW,
    MODE_SHOT,
    ROW_MODES,
    ROW_SEED_MAX,
    ApplyContext,
    FormFacts,
    SaveFacts,
    plan,
    save_target,
    values_to_save,
)
from tests.helpers.make_video_313 import RECOMMENDED_ID, make_app

ALL_KEYS = {
    "workflow_id": RECOMMENDED_ID,
    "duration_seconds": 2.0,
    "preset": "walk",
    "motion": "slow walk",
    "prompt": "a keeper",
    "negative": "blurry",
    "seed": 7,
    "smooth": False,
    "more_motion": True,
    "frame": "last",
    "helper_1": "none",
}


@pytest.fixture(scope="module")
def context(tmp_path_factory) -> ApplyContext:
    _app, controller, _service = make_app(tmp_path_factory.mktemp("rows"))
    return ApplyContext(
        {record["workflow_id"]: record for record in controller.list_workflow_specs()}
    )


def recipe(target: str = "make_video", **values: Any) -> Any:
    return SimpleNamespace(
        recipe_id="clip-abc123", revision=3, name="Rain walk", target=target, values=values
    )


def row(**values: Any):
    return plan(recipe(**values), FormFacts(mode=MODE_ROW), ApplyContext(records={}))


def shot(context: ApplyContext, **values: Any):
    return plan(recipe(**values), FormFacts(mode=MODE_SHOT, engine_id=RECOMMENDED_ID), context)


def keys(applied) -> list[str]:
    return [item.key for item in applied.sets]


def reasons(applied) -> dict[str, str]:
    return {item.label: item.reason for item in applied.skipped}


# -- a Storyboard row ---------------------------------------------------------------------------------------------------


def test_a_row_takes_the_prompt_with_the_motion_words_added_the_negative_and_the_seed():
    applied = row(prompt="a keeper", motion="slow walk", negative="blurry", seed=7)
    assert keys(applied) == ["prompt", "negative", "seed"]
    assert applied.get("prompt").value == "a keeper, slow walk"
    assert "motion words were added" in applied.get("prompt").note
    assert applied.get("negative").value == "blurry"
    assert applied.get("seed").value == "7"
    assert applied.skipped == ()


def test_a_row_names_everything_it_cannot_take_and_drops_nothing_silently():
    applied = row(**ALL_KEYS)
    assert keys(applied) == ["prompt", "negative", "seed"]
    named = reasons(applied)
    assert set(named) == {
        "Engine",
        "Movement",
        "Length",
        "Smooth playback",
        "More motion",
        "Start frame",
        "Helper 1",
    }
    # Smoothing is the take's: a joined clip's cut smoothing is not per row.
    assert "the take's" in named["Smooth playback"]
    assert "keeps the take's engine" in named["Engine"]
    assert "no length of its own" in named["Length"]
    assert "frame slider" in named["Start frame"]
    # Every recipe key is either applied or named: the summary says so.
    summary = applied.summary()
    assert "Not applied:" in summary and "smooth playback" in summary


def test_a_rows_seed_is_a_number_or_new_and_never_the_earlier_clips():
    assert row(seed=0).get("seed").value == "0"
    fresh = row(seed="random").get("seed")
    assert fresh.value == "" and fresh.shown == "new"
    kept = row(seed="keep")
    assert keys(kept) == [] and "no earlier clip" in kept.skipped[0].reason
    huge = row(seed=ROW_SEED_MAX + 1)
    assert keys(huge) == [] and str(ROW_SEED_MAX) in huge.skipped[0].reason
    assert row(seed=ROW_SEED_MAX).get("seed").value == str(ROW_SEED_MAX)


def test_motion_words_alone_become_the_rows_prompt_and_a_long_one_is_cut_and_said():
    applied = row(motion="the camera pans left")
    assert applied.get("prompt").value == "the camera pans left"
    assert "its prompt" in applied.get("prompt").note
    long = row(prompt="x" * 3990, motion="y" * 100)
    text = long.get("prompt")
    assert len(text.value) == 4000 and "cut to 4000 characters" in text.note


def test_text_that_is_not_text_is_named_and_an_empty_recipe_writes_nothing():
    odd = row(prompt=5, motion=["a"], negative=3)
    assert keys(odd) == []
    assert {item.reason for item in odd.skipped} == {"not text"}
    assert keys(row()) == [] and row().summary().startswith("Nothing was filled")


# -- a Multi-shot shot --------------------------------------------------------------------------------------------------


def test_a_shot_takes_prompt_length_and_seed_and_the_form_keeps_the_rest(context):
    applied = shot(context, **ALL_KEYS)
    assert keys(applied) == ["length", "prompt", "seed"]
    assert applied.get("length").value == 33  # 2 s is 33 frames on the default engine
    assert applied.get("prompt").value == "a keeper, slow walk"
    assert applied.get("seed").value == "7"
    named = reasons(applied)
    assert set(named) == {
        "Engine",
        "Movement",
        "Avoid",
        "Smooth playback",
        "More motion",
        "Start frame",
        "Helper 1",
    }
    assert "no Avoid of its own" in named["Avoid"]
    assert "the whole sequence" in named["Smooth playback"]
    assert "not per shot" in named["Helper 1"]


def test_a_shots_length_is_the_nearest_legal_one_and_says_so(context):
    moved = shot(context, duration_seconds=2.0)
    assert moved.get("length").note.startswith("moved from 2.0 s")
    short = shot(context, duration_seconds=0.1)
    assert "shortest" in short.get("length").note


def test_a_shot_with_no_length_policy_names_the_length(context):
    applied = plan(
        recipe(duration_seconds=2.0), FormFacts(mode=MODE_SHOT, engine_id="nope"), context
    )
    assert keys(applied) == [] and "fixed length" in applied.skipped[0].reason


# -- the planner is the one planner -------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ROW_MODES)
def test_every_recipe_key_is_applied_or_named_in_a_row_form(mode, context):
    applied = plan(recipe(**ALL_KEYS), FormFacts(mode=mode, engine_id=RECOMMENDED_ID), context)
    found = {item.recipe_key for item in applied.sets}
    named = {item.label for item in applied.skipped}
    expected = {
        "workflow_id": "Engine",
        "preset": "Movement",
        "smooth": "Smooth playback",
        "more_motion": "More motion",
        "frame": "Start frame",
        "helper_1": "Helper 1",
        "negative": "Avoid" if mode == MODE_SHOT else None,
        "duration_seconds": "Length" if mode == MODE_ROW else None,
    }
    for key in ALL_KEYS:
        label = expected.get(key)
        if label is None:
            assert key in found or key == "motion", f"{key} neither applied nor named"
        else:
            assert label in named, f"{key} neither applied nor named"


def test_a_planned_row_never_writes_a_whole_form_field():
    """A row's plan only ever holds the writes a row has a field for."""

    for values in ({}, ALL_KEYS, {"prompt": "x"}):
        assert set(keys(row(**values))) <= {"prompt", "negative", "seed"}


# -- saving one row -----------------------------------------------------------------------------------------------------


def test_a_row_is_saved_as_the_recipe_form_it_belongs_to():
    assert save_target(MODE_ROW, False) == "continue_clip"
    assert save_target(MODE_SHOT, False) == "make_video"


def test_a_storyboard_row_saves_prompt_and_avoid_and_names_the_seed_no_recipe_keeps():
    saved = values_to_save(
        SaveFacts(
            mode=MODE_ROW,
            prompt="  a  keeper\nat dusk ",
            negative="blurry",
            seed="42",
        )
    )
    assert saved.target == "continue_clip"
    assert saved.values == {"prompt": "a keeper at dusk", "negative": "blurry"}
    assert saved.not_saved == (("Seed", "a Continue clip recipe has no such setting"),)
    assert "seed (a Continue clip recipe has no such setting)" in saved.not_saved_text()


def test_a_random_row_seed_is_not_saved_and_is_not_reported_as_unsaved():
    saved = values_to_save(SaveFacts(mode=MODE_ROW, prompt="p", seed=""))
    assert saved.values == {"prompt": "p"} and saved.not_saved == ()


def test_a_shot_saves_prompt_length_and_seed_and_names_the_keyframe():
    saved = values_to_save(
        SaveFacts(
            mode=MODE_SHOT,
            prompt="walks away",
            negative="ignored: a shot has no Avoid",
            seed="9",
            length_seconds=2.04,
            unsaved=("Keyframe",),
        )
    )
    assert saved.target == "make_video"
    assert saved.values == {"prompt": "walks away", "duration_seconds": 2.0, "seed": 9}
    assert saved.not_saved == (("Keyframe", ""),)


def test_a_blank_row_has_nothing_to_save():
    assert values_to_save(SaveFacts(mode=MODE_ROW)).values == {}
    assert values_to_save(SaveFacts(mode=MODE_SHOT)).values == {}


def test_save_then_apply_is_the_identity_on_a_row():
    saved = values_to_save(SaveFacts(mode=MODE_ROW, prompt="a keeper", negative="blurry"))
    applied = row(**saved.values)
    assert applied.get("prompt").value == "a keeper"
    assert applied.get("negative").value == "blurry"
    assert applied.skipped == ()
