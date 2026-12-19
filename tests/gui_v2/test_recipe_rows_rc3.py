"""RECIPES-3 RC-3: Recipes and Save on one Storyboard Continue row and one Multi-shot shot, and Motion ideas in library
order.

Real Tk widgets and a real profile store in a temporary folder; the bars' workers run on a manual runner so every step
is deterministic, and the name question is an injected callable. The Storyboard tab uses the fake service of its other
tests; the Video Workflow tab uses the production controller behind the recording ``JobService`` stand-in. No GPU,
ComfyUI, gateway, network or live app.
"""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.clip_recipe_library import library_for
from src.generation_profiles import GenerationProfileService, GenerationProfileStore
from src.generation_profiles.identity import ModelIdentityResolver
from src.gui.app_state_v2 import AppStateV2
from src.gui.view_contracts.storyboard_tree_contract import SEED_FIXED, SEED_RANDOM
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner
from src.gui.views import video_workflow_tab_frame_v2 as tab_module
from src.gui.views.storyboard_tab_frame_v2 import StoryboardTabFrameV2
from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from src.gui.widgets.storyboard_continue_rows_v2 import ContinueRowsV2
from src.services.ui_state_store import UIStateStore
from src.video.motion_prompt_ideas import MotionPromptSource, saved_ideas
from tests.gui_v2.storyboard_tab_helpers import FakeService, fake_controller
from tests.helpers.make_video_313 import make_app, make_image, make_window
from tests.helpers.video_tab_driver import drive

pytestmark = pytest.mark.gui

SCENE = "a woman on a balcony at dusk"


class ManualRunner(BackgroundWorkRunner):
    def __init__(self) -> None:
        self.queue: list[Any] = []
        super().__init__(
            spawn=lambda name, target: self.queue.append(target), dispatch=lambda fn: fn()
        )

    def run_all(self) -> None:
        while self.queue:
            self.queue.pop(0)()


def _profiles(tmp_path):
    return GenerationProfileService(
        GenerationProfileStore(tmp_path / "profiles"), ModelIdentityResolver()
    )


def _wire(bar: Any, runner: ManualRunner, name: str = "Rain walk") -> SimpleNamespace:
    """Make ``bar`` deterministic: its workers on ``runner``, its name question answered with ``name``."""

    answers = SimpleNamespace(name=name, names=[])

    def ask_name(default: str, _parent: Any) -> str:
        answers.names.append(default)
        return answers.name

    bar._runner, bar._dispatch_fn, bar._ask_name = runner, lambda fn: fn(), ask_name
    return answers


# -- Storyboard Continue rows -------------------------------------------------------------------------------------------


@pytest.fixture
def story(tk_root, tmp_path):
    service = FakeService(tmp_path)
    profiles = _profiles(tmp_path)
    controller = fake_controller(service)
    controller.generation_profiles = SimpleNamespace(service=profiles)
    tab = StoryboardTabFrameV2(
        tk_root,
        app_controller=controller,
        app_state=AppStateV2(),
        ui_state_store=UIStateStore(tmp_path / "ui_state.json"),
    )
    tab.pack()
    only = drive(tab).row_widgets[0]  # the tab starts with one empty row
    only.prompt_var.set("first row")
    only.negative_var.set("first negative")
    only.seed_mode_var.set(SEED_FIXED)
    only.seed_var.set("11")
    tab.add_row("second row")
    runner = ManualRunner()
    answers = [_wire(row.recipe_bar, runner) for row in drive(tab).row_widgets]
    yield SimpleNamespace(
        tab=tab,
        rows=drive(tab).row_widgets,
        runner=runner,
        service=service,
        library=library_for(profiles),
        answers=answers,
    )
    tab.destroy()


def _apply(env, row, recipe_id: str) -> None:
    row.recipe_bar.apply_by_id(recipe_id)
    env.runner.run_all()


def _line(row) -> str:
    return row.recipe_bar.line_var.get()


def test_every_row_has_its_own_bar_under_it_and_removing_a_row_removes_its_bar(story):
    first, second, third = story.rows[0], story.rows[1], None
    assert first.recipe_bar is not second.recipe_bar
    story.tab.update_idletasks()
    grid = [int(row.prompt_entry.grid_info()["row"]) for row in story.rows]
    bars = [int(row.recipe_bar.grid_info()["row"]) for row in story.rows]
    assert bars == [value + 1 for value in grid], "a bar sits on the grid row under its own row"
    assert grid == sorted(set(grid)) and len(set(grid + bars)) == 2 * len(story.rows)
    story.tab.add_row("third row")
    third = drive(story.tab).row_widgets[2]
    assert third.recipe_bar is not None
    story.tab.remove_row(first)
    assert not first.recipe_bar.winfo_exists()
    assert [row.number_label.cget("text") for row in drive(story.tab).row_widgets] == ["1", "2"]
    remaining = [int(row.recipe_bar.grid_info()["row"]) for row in drive(story.tab).row_widgets]
    assert remaining == [2, 4], "the rows re-seat in pairs under the header"


def test_rows_without_a_recipe_factory_keep_the_old_one_grid_row_per_row(tk_root):
    rows = ContinueRowsV2(tk_root)
    rows.add_row("a")
    rows.add_row("b")
    assert [int(row.prompt_entry.grid_info()["row"]) for row in rows.rows] == [1, 2]
    assert all(row.recipe_bar is None for row in rows.rows)
    rows.destroy()


def test_apply_fills_that_row_only_and_queues_nothing(story):
    first, second = story.rows
    saved = story.library.save(
        "Rain walk",
        "make_video",
        {
            "prompt": "rain on glass",
            "motion": "slow walk",
            "negative": "blurry",
            "seed": 7,
            "duration_seconds": 2.0,
            "preset": "walk",
            "smooth": True,
            "workflow_id": "wan22_i2v_a14b_4step_ck_v1",
        },
        surface="desktop",
    )
    before = drive(story.tab).continue_rows()[0]
    _apply(story, second, saved.recipe_id)
    after = drive(story.tab).continue_rows()[0]
    assert after[0] == before[0], "the other row is untouched"
    assert second.prompt_var.get() == "rain on glass, slow walk"
    assert second.negative_var.get() == "blurry"
    assert second.seed_mode == SEED_FIXED and second.seed_var.get() == "7"
    line = _line(second)
    assert line.startswith("Filled from “Rain walk”") and "motion words were added" in line
    # Named, as RC-2 names them: smoothing is the take's, a row has no engine, Movement chip or length.
    assert (
        "smooth playback (smoothing is not per row: a joined clip's cut smoothing is the take's)"
        in line
    )
    assert "engine (a Storyboard row keeps the take's engine)" in line
    assert "length (a Storyboard row has no length of its own)" in line
    assert _line(first) == ""
    assert story.service.last_submit is None, "applying never queues"


def test_a_recipe_that_says_new_seed_makes_the_row_random_and_an_unusable_one_is_named(story):
    row = story.rows[0]
    row.seed_mode_var.set(SEED_FIXED)
    fresh = story.library.save("New seed", "make_video", {"seed": "random"}, surface="desktop")
    _apply(story, row, fresh.recipe_id)
    assert row.seed_mode == SEED_RANDOM and row.seed_var.get() == ""
    assert row.prompt_var.get() == "first row", "a recipe without words leaves the words alone"
    keep = story.library.save("Keep seed", "make_video", {"seed": "keep"}, surface="desktop")
    _apply(story, row, keep.recipe_id)
    assert "no earlier clip whose seed to keep" in _line(row)


def test_the_picker_lists_continue_recipes_first_and_other_clip_recipes_after(story):
    story.library.save("A make", "make_video", {"prompt": "x"}, surface="desktop")
    story.library.save("A continue", "continue_clip", {"prompt": "y"}, surface="desktop")
    bar = story.rows[0].recipe_bar
    bar.reload()
    story.runner.run_all()
    texts = [item.text for item in bar.menu_items()]
    assert texts == [
        "-- Continue clip recipes --",
        "A continue",
        "-- Other clip recipes --",
        "A make",
        "Manage recipes...",
    ]


def test_save_row_keeps_prompt_and_avoid_and_names_the_seed_then_apply_gives_it_back(story):
    first, second = story.rows
    story.answers[0].name = "Dusk row"
    first.recipe_bar.save_as_recipe()
    story.runner.run_all()
    assert story.answers[0].names == ["first row"], "the default name is the row's words"
    [saved] = story.library.list_latest()
    assert saved.name == "Dusk row" and saved.target == "continue_clip"
    assert dict(saved.values) == {"prompt": "first row", "negative": "first negative"}
    assert saved.provenance["surface"] == "desktop"
    line = _line(first)
    assert line.startswith("Saved “Dusk row” for Continue clip.")
    assert "Not saved in recipes: seed (a Continue clip recipe has no such setting)." in line
    _apply(story, second, saved.recipe_id)
    assert second.prompt_var.get() == "first row" and second.negative_var.get() == "first negative"
    assert second.seed_mode == SEED_RANDOM, "the seed was not saved, so it is left as it was"


def test_save_row_on_an_empty_row_says_there_is_nothing_to_save(story):
    story.tab.add_row()
    row = drive(story.tab).row_widgets[-1]
    _wire(row.recipe_bar, story.runner)
    row.recipe_bar.save_as_recipe()
    story.runner.run_all()
    assert "Nothing to save" in _line(row)
    assert story.library.list_latest() == []


def test_a_row_name_already_used_updates_that_recipe_and_adds_a_revision(story):
    first = story.rows[0]
    story.answers[0].name = "Dusk row"
    first.recipe_bar._ask_clash = lambda _name, _parent: "update"
    first.recipe_bar.save_as_recipe()
    story.runner.run_all()
    first.prompt_var.set("edited")
    first.recipe_bar.save_as_recipe()
    story.runner.run_all()
    [saved] = story.library.list_latest()
    assert saved.revision == 2 and saved.values["prompt"] == "edited"


def test_the_queue_request_is_what_was_typed_when_no_recipe_was_used(story):
    rows, problems = drive(story.tab).continue_rows()
    assert problems == []
    assert [(row.prompt, row.negative_prompt, row.seed) for row in rows] == [
        ("first row", "first negative", "11"),
        ("second row", "", "random"),
    ]


def test_without_a_profile_store_the_bar_says_so_and_nothing_breaks(tk_root, tmp_path):
    service = FakeService(tmp_path)
    tab = StoryboardTabFrameV2(
        tk_root,
        app_controller=fake_controller(service),
        app_state=AppStateV2(),
        ui_state_store=UIStateStore(tmp_path / "ui_state.json"),
    )
    try:
        bar = drive(tab).row_widgets[0].recipe_bar
        bar.apply_by_id("clip-none")
        assert "not available" in bar.line_var.get()
    finally:
        tab.destroy()


# -- Multi-shot shots ---------------------------------------------------------------------------------------------------


@pytest.fixture
def multi(tk_root, tmp_path):
    app, controller, service = make_app(tmp_path)
    controller.rife_available = lambda: False
    profiles = _profiles(tmp_path)
    app.generation_profiles = SimpleNamespace(service=profiles)
    tab = VideoWorkflowTabFrameV2(tk_root, app_controller=app, app_state=SimpleNamespace())
    app.main_window = make_window(tab)
    tab.prompt_text.insert("1.0", SCENE)
    tab.source_image_var.set(make_image(tmp_path / "source.png"))
    assert tab.select_task("sequence")
    panel = tab.sequence_panel
    runner = ManualRunner()
    answers = [_wire(row.recipe_bar, runner) for row in drive(tab).sequence_rows()]
    yield SimpleNamespace(
        tab=tab,
        panel=panel,
        rows=drive(tab).sequence_rows(),
        runner=runner,
        service=service,
        library=library_for(profiles),
        answers=answers,
    )
    tab.destroy()


def test_every_shot_has_a_bar_and_a_new_shot_gets_one_too(multi):
    assert [row.recipe_bar is not None for row in multi.rows] == [True, True]
    assert multi.rows[0].recipe_bar.save_button.cget("text") == "Save shot..."
    multi.panel.add_shot()
    assert drive(multi.tab).sequence_rows()[2].recipe_bar is not None
    assert drive(multi.tab).sequence_rows()[2].recipe_bar is not multi.rows[0].recipe_bar


def test_apply_fills_one_shot_and_leaves_the_other_shot_and_the_form_alone(multi):
    tab, panel = multi.tab, multi.panel
    saved = multi.library.save(
        "Rain walk",
        "make_video",
        {
            "prompt": "rain on glass",
            "motion": "slow walk",
            "negative": "blurry",
            "seed": 7,
            "duration_seconds": 2.0,
            "preset": "walk",
            "smooth": True,
        },
        surface="desktop",
    )
    form_before = (
        tab.prompt_text.get("1.0", "end"),
        tab.negative_prompt_text.get("1.0", "end"),
        tab.seed_var.get(),
        tab.smooth_var.get(),
        drive(tab).preset_id,
    )
    other_before = panel.shots()[0]
    multi.rows[1].recipe_bar.apply_by_id(saved.recipe_id)
    multi.runner.run_all()
    shot = panel.shots()[1]
    assert shot.prompt == "rain on glass, slow walk" and shot.seed == "7"
    assert shot.frame_count == 33, "the nearest length the engine offers to 2 s"
    assert panel.shots()[0] == other_before
    assert form_before == (
        tab.prompt_text.get("1.0", "end"),
        tab.negative_prompt_text.get("1.0", "end"),
        tab.seed_var.get(),
        tab.smooth_var.get(),
        drive(tab).preset_id,
    ), "a shot's recipe never touches the form"
    line = multi.rows[1].recipe_bar.line_var.get()
    assert "length (2.1 s; moved from 2.0 s to the nearest length the engine offers" in line
    assert "avoid (a shot has no Avoid of its own" in line
    assert (
        "smooth playback (smoothing is the form's: it sets the cuts of the whole sequence" in line
    )
    assert "movement (a shot has no Movement chip of its own)" in line
    assert multi.rows[0].recipe_bar.line_var.get() == ""
    assert multi.service.submitted == [], "applying never queues"


def test_save_shot_keeps_prompt_length_and_seed_and_names_the_keyframe(multi):
    row = multi.rows[1]
    row.prompt_var.set("she turns")
    row.seed_var.set("5")
    row.keyframe_var.set("C:/frames/key.png")
    multi.answers[1].name = "Turn"
    row.recipe_bar.save_as_recipe()
    multi.runner.run_all()
    [saved] = multi.library.list_latest()
    assert saved.target == "make_video" and saved.name == "Turn"
    assert dict(saved.values) == {
        "prompt": "she turns",
        "seed": 5,
        "duration_seconds": pytest.approx(saved.values["duration_seconds"]),
    }
    assert saved.values["duration_seconds"] > 0
    line = row.recipe_bar.line_var.get()
    assert line.startswith("Saved “Turn” for Make a clip.")
    assert "Not saved in recipes: keyframe." in line


def test_a_saved_shot_applies_to_another_shot_as_it_was(multi):
    first, second = multi.rows
    first.prompt_var.set("she turns")
    first.seed_var.set("5")
    multi.answers[0].name = "Turn"
    first.recipe_bar.save_as_recipe()
    multi.runner.run_all()
    [saved] = multi.library.list_latest()
    second.recipe_bar.apply_by_id(saved.recipe_id)
    multi.runner.run_all()
    one, two = multi.panel.shots()
    assert (two.prompt, two.seed, two.frame_count) == (one.prompt, one.seed, one.frame_count)


def test_the_tabs_own_queue_is_unchanged_by_a_shot_having_a_bar(multi):
    shots = multi.panel.shots()
    assert [shot.prompt for shot in shots] == ["", ""]
    assert multi.service.submitted == []


# -- Motion ideas follow the library's order ----------------------------------------------------------------------------


def _motion_library(tmp_path):
    library = library_for(_profiles(tmp_path))
    saved = {
        name: library.save(name, "make_video", {"motion": words}, surface="desktop")
        for name, words in (
            ("One", "a slow pan"),
            ("Two", "a small wave"),
            ("Three", "a turn to the window"),
        )
    }
    return library, saved


def test_saved_motion_words_follow_the_library_order(tmp_path):
    library, saved = _motion_library(tmp_path)
    snapshot = library.snapshot()
    assert [idea.text for idea in saved_ideas(library)] == [
        recipe.values["motion"] for recipe in snapshot.entries
    ]
    # Reordering in Create > Recipes reorders the list here.
    wanted = [saved["Two"].recipe_id, saved["Three"].recipe_id, saved["One"].recipe_id]
    library.reorder(wanted, snapshot.order_revision, surface="desktop")
    assert [idea.recipe_id for idea in saved_ideas(library)] == wanted
    assert [idea.text for idea in saved_ideas(library)] == [
        "a small wave",
        "a turn to the window",
        "a slow pan",
    ]


def test_a_recipe_with_no_motion_words_and_a_repeated_phrase_are_not_listed(tmp_path):
    library, saved = _motion_library(tmp_path)
    library.save("Plain", "make_video", {"prompt": "no motion here"}, surface="desktop")
    library.save("Again", "make_video", {"motion": "A  SLOW pan"}, surface="desktop")
    texts = [idea.text.casefold() for idea in saved_ideas(library)]
    assert sorted(texts) == ["a slow pan", "a small wave", "a turn to the window"]
    assert len(texts) == len(set(texts))


def test_the_motion_ideas_window_lists_saved_words_in_library_order(tk_root, tmp_path, monkeypatch):
    library, saved = _motion_library(tmp_path)
    library.reorder(
        [saved["Three"].recipe_id, saved["One"].recipe_id, saved["Two"].recipe_id],
        library.snapshot().order_revision,
        surface="desktop",
    )
    source = MotionPromptSource(
        shelf=lambda: library,
        records_path=lambda: tmp_path / "none.jsonl",
        repository=lambda: None,
    )
    monkeypatch.setattr(tab_module, "motion_prompt_source_for", lambda found: source)
    app, controller, _service = make_app(tmp_path)
    controller.rife_available = lambda: False
    tab = VideoWorkflowTabFrameV2(tk_root, app_controller=app, app_state=SimpleNamespace())
    app.main_window = make_window(tab)
    try:
        tab.motion_intent_panel.ideas_button.invoke()
        window = tab.motion_ideas_host.window
        assert window is not None
        deadline = time.monotonic() + 10
        while window.lists["saved"].size() < 3 and time.monotonic() < deadline:
            tk_root.update()
            time.sleep(0.01)
        assert window.lists["saved"].get(0, "end") == (
            "a turn to the window",
            "a slow pan",
            "a small wave",
        )
    finally:
        window = tab.motion_ideas_host.window
        if window is not None and window.winfo_exists():
            window.destroy()
        tab.destroy()
