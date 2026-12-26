"""RECIPES-3 RC-2: Apply and "Save as recipe" in the Video Workflow tab, and Use in Video / Manage recipes.

Real Tk widgets and a real profile store in a temporary folder; the bar's workers run on a manual runner so every step
is deterministic, and the name and clash questions are injected callables. The production controller and NJR builder
sit behind the recording ``JobService`` stand-in. No GPU, ComfyUI, gateway, network or live app.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from src.app.clip_recipe_library import library_for
from src.generation_profiles import GenerationProfileService, GenerationProfileStore
from src.generation_profiles.identity import ModelIdentityResolver
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner
from src.gui.views.recipes_tab_v2 import RecipesTabFrameV2
from src.gui.views.video_workflow_recipe_host import (
    MANAGE_TEXT,
    NOTHING_TO_SAVE,
    PICKER_TEXT,
    clean_name,
)
from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from src.pipeline.njr_core_v26 import thaw_json
from src.video.clip_recipe_apply import RECIPE_FIELD
from src.video.workflow_tasks import (
    FIELD_LENGTH,
    FIELD_NEGATIVE,
    TASK_ANIMATE,
    TASK_CONTINUE,
    TASK_FOLLOW_CLIP,
)
from tests.helpers.make_video_313 import RECOMMENDED_ID, make_app, make_image, make_window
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


@pytest.fixture
def env(tk_root, tmp_path):
    app, controller, service = make_app(tmp_path)
    controller.rife_available = lambda: False
    profiles = GenerationProfileService(
        GenerationProfileStore(tmp_path / "profiles"), ModelIdentityResolver()
    )
    app.generation_profiles = SimpleNamespace(service=profiles)
    tab = VideoWorkflowTabFrameV2(tk_root, app_controller=app, app_state=SimpleNamespace())
    app.main_window = make_window(tab)
    tab.prompt_text.insert("1.0", SCENE)
    tab.source_image_var.set(make_image(tmp_path / "source.png"))
    runner = ManualRunner()
    answers = SimpleNamespace(name="Rain walk", clash="update", names=[], clashes=[])

    def ask_name(default: str, _parent: Any) -> str:
        answers.names.append(default)
        return answers.name

    def ask_clash(name: str, _parent: Any) -> str:
        answers.clashes.append(name)
        return answers.clash

    bar = tab.recipe_bar
    bar._runner, bar._dispatch_fn = runner, lambda fn: fn()
    bar._ask_name, bar._ask_clash = ask_name, ask_clash
    result = SimpleNamespace(
        app=app,
        controller=controller,
        service=service,
        tab=tab,
        bar=bar,
        runner=runner,
        library=library_for(profiles),
        answers=answers,
        tmp=tmp_path,
    )
    yield result
    tab.destroy()


def _settle(env) -> None:
    env.runner.run_all()


def _apply(env, recipe_id: str) -> None:
    env.bar.apply_by_id(recipe_id)
    _settle(env)


def _queue(env):
    count = len(env.service.submitted)
    drive(env.tab).submit()
    assert len(env.service.submitted) == count + 1, env.tab.status_var.get()
    return env.service.submitted[-1]


def _stage(njr):
    return thaw_json(next(s for s in njr.stage_chain if s.stage_type == "video_workflow").extra)


def _make(env, name="Rain walk", target="make_video", **values):
    return env.library.save(name, target, values, surface="desktop")


# -- the bar is in every mode ------------------------------------------------------------------------------------------


def test_the_bar_is_in_the_header_and_hides_in_the_evaluate_view(env):
    tab = env.tab
    assert env.bar.master is drive(tab).header_frame
    assert env.bar.winfo_manager() == "grid"
    tab.select_view("evaluate")
    assert not env.bar.winfo_manager()
    tab.select_view("create")
    assert env.bar.winfo_manager() == "grid"


@pytest.mark.parametrize("task", [TASK_ANIMATE, TASK_FOLLOW_CLIP, "between_images", "sequence"])
def test_the_bar_offers_apply_and_save_in_each_mode(env, task):
    if task != TASK_ANIMATE:
        env.tab.select_task(task)
    assert env.tab.current_task() == task
    assert env.bar.winfo_manager() == "grid"
    assert str(env.bar.save_button.cget("state")) == "normal"
    assert env.bar.pick_var.get() == PICKER_TEXT


# -- applying ------------------------------------------------------------------------------------------------------------


def test_apply_fills_the_make_a_clip_form_and_queues_nothing(env):
    tab = env.tab
    recipe = _make(
        env,
        preset="walk",
        duration_seconds=3.0,
        motion="slow walk, rain",
        prompt="a lighthouse keeper",
        negative="blurry",
        seed=77,
    )
    _apply(env, recipe.recipe_id)

    assert tab.get_video_workflow_state()["seed"] == "77" or tab.seed_var.get() == "77"
    assert tab.prompt_text.get("1.0", "end").strip() == "a lighthouse keeper"
    assert tab.negative_prompt_text.get("1.0", "end").strip() == "blurry"
    assert tab.motion_intent_panel.phrase_var.get() == "slow walk, rain"
    assert drive(tab).preset_id == "walk"
    assert FIELD_NEGATIVE in drive(tab).pins.pinned and FIELD_LENGTH in drive(tab).pins.pinned
    assert env.service.submitted == []  # filling is not queueing
    assert env.bar.line_var.get().startswith("Filled from “Rain walk”")
    assert env.bar.details_var.get()


def test_applied_values_survive_the_suggestions_that_follow(env):
    tab = env.tab
    recipe = _make(env, preset="walk", motion="slow walk", negative="blurry", duration_seconds=3.0)
    _apply(env, recipe.recipe_id)
    drive(tab).apply_suggestions()
    assert tab.motion_intent_panel.phrase_var.get() == "slow walk"
    assert tab.negative_prompt_text.get("1.0", "end").strip() == "blurry"
    assert drive(tab).requested_seconds is not None and drive(tab).requested_seconds[0] == 3.0


def test_apply_never_records_consent(env):
    recipe = _make(env, prompt="x")
    _apply(env, recipe.recipe_id)
    assert not env.tab.show_experimental_var.get()
    form = env.tab.get_video_workflow_state(for_submission=True)
    assert form["experimental_opt_in"] is False
    assert "licence_attestation" not in form


def test_a_recipe_for_another_form_applies_what_fits_and_names_the_rest(env):
    recipe = env.library.save(
        "Next", "continue_clip", {"prompt": "the next shot", "frame": "sharpest"}
    )
    _apply(env, recipe.recipe_id)
    assert env.tab.prompt_text.get("1.0", "end").strip() == "the next shot"
    line = env.bar.line_var.get()
    assert "start frame" in line.lower() and "not applied" in line.lower()


def test_apply_reads_the_newest_revision_and_says_when_it_changed_since(env):
    first = _make(env, prompt="one")
    _apply(env, first.recipe_id)
    assert env.bar.notice_var.get() == ""
    newer = env.library.save(
        "Rain walk",
        "make_video",
        {"prompt": "two"},
        expected_revision=first.revision,
        recipe_id=first.recipe_id,
        surface="phone",
    )
    env.bar.reload()
    _settle(env)
    assert "changed on" in env.bar.notice_var.get()
    assert env.tab.prompt_text.get("1.0", "end").strip() == "one"  # the form is never rewritten
    env.bar.apply_again()
    _settle(env)
    assert env.tab.prompt_text.get("1.0", "end").strip() == "two"
    assert newer.revision == 2 and env.bar.notice_var.get() == ""


def test_a_deleted_recipe_is_said_so_and_the_form_keeps_its_values(env):
    recipe = _make(env, prompt="kept")
    _apply(env, recipe.recipe_id)
    env.library.delete(recipe.recipe_id, expected_revision=recipe.revision, surface="desktop")
    env.bar.reload()
    _settle(env)
    assert "was deleted" in env.bar.notice_var.get()
    assert env.tab.prompt_text.get("1.0", "end").strip() == "kept"


def test_picking_a_recipe_in_the_list_applies_it(env):
    _make(env, prompt="from the list")
    env.bar.reload()
    _settle(env)
    env.bar._fill_menu()
    items = env.bar._items
    kinds = [item.kind for item in items]
    assert kinds[0] == "header" and "recipe" in kinds and kinds[-1] == "manage"
    assert items[-1].text == MANAGE_TEXT
    env.bar.choose(next(item for item in items if item.kind == "recipe"))
    _settle(env)
    assert env.tab.prompt_text.get("1.0", "end").strip() == "from the list"


def test_this_forms_recipes_come_before_the_others(env):
    _make(env, "Make one", prompt="m")
    env.library.save("Cont one", "continue_clip", {"prompt": "c"})
    env.bar.reload()
    _settle(env)
    texts = [item.text for item in env.bar.menu_items()]
    assert texts.index("Make one") < texts.index("Cont one")


def test_manage_recipes_names_the_applied_recipe(env):
    seen: list[str] = []
    env.bar._on_manage = seen.append
    env.bar.manage()
    recipe = _make(env, prompt="x")
    _apply(env, recipe.recipe_id)
    env.bar.manage()
    assert seen == ["", recipe.recipe_id]


# -- the provenance ----------------------------------------------------------------------------------------------------


def test_a_queued_job_carries_the_recipe_and_what_was_edited_after(env):
    recipe = _make(env, prompt="from the recipe", motion="slow walk")
    _apply(env, recipe.recipe_id)
    env.tab.motion_intent_panel.phrase_var.set("fast run")  # an edit after the apply
    form = env.tab.get_video_workflow_state(for_submission=True)
    assert form[RECIPE_FIELD] == {"id": recipe.recipe_id, "revision": 1, "edited": ["motion"]}
    njr = _queue(env)
    assert njr.extra_metadata["video_workflow"][RECIPE_FIELD] == {
        "id": recipe.recipe_id,
        "revision": 1,
        "edited": ["motion"],
    }


def test_a_form_never_filled_from_a_recipe_carries_none(env):
    njr = _queue(env)
    assert RECIPE_FIELD not in njr.extra_metadata["video_workflow"]


def test_the_recipe_is_provenance_only_the_same_form_builds_the_same_job(env):
    recipe = _make(env, prompt="same", seed=5)
    _apply(env, recipe.recipe_id)
    with_record = _queue(env)
    env.bar.forget()  # the same form, no longer known to have come from a recipe
    without = _queue(env)
    assert RECIPE_FIELD in with_record.extra_metadata["video_workflow"]
    assert RECIPE_FIELD not in without.extra_metadata["video_workflow"]
    assert _stage(with_record) == _stage(without)
    assert with_record.positive_prompt == without.positive_prompt


def test_a_restore_forgets_the_recipe(env):
    recipe = _make(env, prompt="x")
    _apply(env, recipe.recipe_id)
    state = env.tab.get_video_workflow_state()
    env.tab.restore_video_workflow_state(state)
    assert env.bar.line_var.get() == ""
    assert RECIPE_FIELD not in env.tab.get_video_workflow_state(for_submission=True)


def test_changing_the_mode_forgets_the_recipe(env):
    recipe = _make(env, prompt="x")
    _apply(env, recipe.recipe_id)
    env.tab.select_task(TASK_FOLLOW_CLIP)
    assert env.bar.line_var.get() == ""
    assert RECIPE_FIELD not in env.tab.get_video_workflow_state(for_submission=True)


# -- Save as recipe ----------------------------------------------------------------------------------------------------


def test_save_as_recipe_keeps_what_the_form_holds(env):
    tab = env.tab
    tab.motion_intent_panel.phrase_var.set("slow walk")
    drive(tab).set_text(tab.negative_prompt_text, "blurry")
    tab.seed_var.set("5")
    env.bar.save_as_recipe()
    _settle(env)
    saved = env.library.snapshot().entries
    assert len(saved) == 1
    recipe = saved[0]
    assert recipe.name == "Rain walk" and recipe.target == "make_video"
    assert recipe.values["prompt"] == SCENE
    assert recipe.values["motion"] == "slow walk" and recipe.values["negative"] == "blurry"
    assert recipe.values["seed"] == 5
    assert recipe.provenance.get("surface") == "desktop"
    assert env.bar.line_var.get().startswith("Saved “Rain walk”")


def test_save_as_recipe_offers_a_name_made_from_the_motion_words(env):
    env.tab.motion_intent_panel.phrase_var.set("slow walk in the rain")
    env.bar.save_as_recipe()
    assert env.answers.names and env.answers.names[0]
    _settle(env)


def test_a_name_already_used_asks_and_update_makes_the_next_revision(env):
    first = _make(env, prompt="one")
    env.tab.prompt_text.delete("1.0", "end")
    env.tab.prompt_text.insert("1.0", "two")
    env.bar.save_as_recipe()
    _settle(env)
    assert env.answers.clashes == ["Rain walk"]
    latest = env.library.load(first.recipe_id)
    assert latest.revision == 2 and latest.values["prompt"] == "two"
    assert len(env.library.snapshot().entries) == 1


def test_a_clash_answered_rename_saves_nothing(env):
    _make(env, prompt="one")
    env.answers.clash = "cancel"
    env.bar.save_as_recipe()
    _settle(env)
    assert len(env.library.snapshot().entries) == 1
    assert env.library.snapshot().entries[0].revision == 1


def test_an_empty_form_has_nothing_to_save(env):
    env.tab.prompt_text.delete("1.0", "end")
    env.tab.helper_loras_panel.restore(
        None
    )  # a new clip starts with the default helpers, which a recipe keeps
    env.bar.save_as_recipe()
    _settle(env)
    assert env.bar.line_var.get() == NOTHING_TO_SAVE
    assert env.library.snapshot().entries == ()


def test_a_recipe_saved_with_no_helpers_clears_a_new_clips_pair(env):
    panel = env.tab.helper_loras_panel
    panel.restore(None)
    env.bar.save_as_recipe()
    _settle(env)
    recipe = env.library.snapshot().entries[0]
    assert recipe.values["helper_1"] == "none"

    panel.new_clip()
    assert panel.value()
    env.bar.apply_by_id(recipe.recipe_id)
    _settle(env)
    assert panel.value() is None


def test_a_cancelled_or_bad_name_saves_nothing(env):
    env.answers.name = None
    env.bar.save_as_recipe()
    _settle(env)
    env.answers.name = "a/b"
    env.bar.save_as_recipe()
    _settle(env)
    assert env.library.snapshot().entries == ()
    assert "no name" in env.bar.line_var.get().lower()
    assert clean_name("  Rain   walk ") == "Rain walk" and clean_name("x" * 61) == ""


def test_save_says_what_it_could_not_keep(env):
    tab = env.tab
    tab.finish_panel.trim_start_var.set("1.0")
    tab.finish_panel.upscale_var.set(True)
    env.bar.save_as_recipe()
    _settle(env)
    line = env.bar.line_var.get().lower()
    assert "not saved" in line and "trim" in line
    assert "upscale" not in line  # RECIPE-FINISHING-KEYS: upscale is kept now
    assert env.library.snapshot().entries[0].values["upscale"] == "seedvr2"


def test_the_finishing_a_recipe_holds_comes_back_on_apply_and_an_old_recipe_leaves_it(env):
    """RECIPE-FINISHING-KEYS through the real tab, bar and host: save, change the Finish fold, apply."""

    panel = env.tab.finish_panel
    panel.choose_upscale("relayvsr")
    panel.deflicker_var.set(True)
    panel.choose_direction("forward")
    panel.knob_vars["deflicker_strength"].set("2")
    env.tab.motion_intent_panel.phrase_var.set("slow walk")
    env.bar.save_as_recipe()
    _settle(env)
    recipe = env.library.snapshot().entries[0]
    assert {k: v for k, v in recipe.values.items() if k != "motion"}.items() >= {
        "upscale": "relayvsr",
        "deflicker": True,
        "deflicker_direction": "forward",
        "deflicker_strength": 2.0,
    }.items()
    saved = panel.value()

    panel.choose_upscale("off")
    panel.deflicker_var.set(False)
    panel.choose_direction("auto")
    panel.knob_vars["deflicker_strength"].set("")
    _apply(env, recipe.recipe_id)
    assert panel.value() == saved

    old = env.library.save("Old", "make_video", {"motion": "waves"})
    _apply(env, old.recipe_id)
    assert (
        panel.value() == saved
    )  # a recipe that does not name them leaves the Finish fold as it was


def test_the_saved_recipe_reads_back_as_the_same_form(env):
    tab = env.tab
    tab.motion_intent_panel.phrase_var.set("slow walk")
    tab.seed_var.set("9")
    env.bar.save_as_recipe()
    _settle(env)
    recipe = env.library.snapshot().entries[0]
    tab.motion_intent_panel.phrase_var.set("something else")
    tab.seed_var.set("1")
    _apply(env, recipe.recipe_id)
    assert tab.motion_intent_panel.phrase_var.get() == "slow walk"
    assert tab.seed_var.get() == "9"
    assert tab.workflow_var.get() == RECOMMENDED_ID


# -- Continue -----------------------------------------------------------------------------------------------------------


def test_continue_mode_saves_smooth_since_rc4_gave_the_continue_recipe_form_the_key(env):
    """G11, closed by RC-4: the Continue recipe form holds ``smooth`` (settings set version 2), so a save keeps it."""

    from src.video.clip_recipe_apply import SaveFacts, values_to_save

    plan = values_to_save(SaveFacts(mode=TASK_CONTINUE, prompt="x", smooth=False))
    assert plan.values["smooth"] is False
    assert plan.not_saved == ()


# -- Use in Video and Manage recipes ----------------------------------------------------------------------------------


def test_use_recipe_shows_the_form_and_fills_it(env):
    recipe = env.library.save("Cont", "continue_clip", {"prompt": "carry on"})
    env.tab.select_task(TASK_FOLLOW_CLIP)
    env.tab.use_recipe(recipe.recipe_id)
    _settle(env)
    assert env.tab.prompt_text.get("1.0", "end").strip() == "carry on"
    assert env.service.submitted == []


def test_the_recipes_tab_has_use_in_video_and_sends_the_open_recipe(tk_root, env):
    used: list[str] = []
    recipes = RecipesTabFrameV2(
        tk_root,
        library_provider=lambda: env.library,
        runner=env.runner,
        dispatch=lambda fn: fn(),
        use_in_video=used.append,
    )
    try:
        made = _make(env, prompt="x")
        recipes.reload(refresh_forms=True)
        _settle(env)
        assert str(recipes.use_button.cget("state")) == "disabled"
        assert recipes.select_recipe(made.recipe_id)
        _settle(env)
        assert str(recipes.use_button.cget("state")) == "normal"
        recipes.use()
        assert used == [made.recipe_id]
    finally:
        recipes.destroy()


def test_show_recipe_opens_a_recipe_the_tab_has_not_listed_yet(tk_root, env):
    recipes = RecipesTabFrameV2(
        tk_root, library_provider=lambda: env.library, runner=env.runner, dispatch=lambda fn: fn()
    )
    try:
        recipes.reload(refresh_forms=True)
        _settle(env)
        made = _make(env, prompt="x")
        assert recipes.show_recipe(made.recipe_id) is False  # asked for; read next
        _settle(env)
        assert recipes._selected_id == made.recipe_id
    finally:
        recipes.destroy()


def test_manage_recipes_asks_the_main_window_to_show_the_recipes_tab(env):
    shown: list[str] = []
    env.app.main_window.show_recipe = shown.append
    drive(env.tab).manage_recipes("abc")
    assert shown == ["abc"]


def test_the_main_window_routes_use_in_video_and_manage_recipes():
    from src.gui.main_window_v2 import MainWindowV2

    used: list[str] = []
    shown: list[str] = []
    selected: list[str] = []
    window = SimpleNamespace(
        video_workflow_tab=SimpleNamespace(use_recipe=used.append),
        recipes_tab=SimpleNamespace(show_recipe=shown.append),
        select_tab=lambda tab_id: selected.append(tab_id) or True,
    )

    MainWindowV2.use_recipe_in_video(window, "clip-1")
    MainWindowV2.show_recipe(window, "clip-2")
    MainWindowV2.show_recipe(window)

    assert selected == ["video_workflow", "recipes", "recipes"]
    assert used == ["clip-1"] and shown == ["clip-2", ""]


def test_nothing_is_applied_when_the_tab_cannot_be_shown():
    from src.gui.main_window_v2 import MainWindowV2

    used: list[str] = []
    window = SimpleNamespace(
        video_workflow_tab=SimpleNamespace(use_recipe=used.append), select_tab=lambda _id: False
    )
    MainWindowV2.use_recipe_in_video(window, "clip-1")
    assert used == []
