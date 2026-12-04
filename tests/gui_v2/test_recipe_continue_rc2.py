"""RECIPES-3 RC-2: recipes in the Continue form (hand-off frame, Smooth playback, provenance on the take).

The Continue fixtures are V1-6's (a real clip's frames, the real Storyboard service and builder, a recording job
service); the recipe side is the real bar over a real library. No Comfy, GPU, network or live app.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from src.app.clip_recipe_library import library_for
from src.generation_profiles import GenerationProfileService, GenerationProfileStore
from src.generation_profiles.identity import ModelIdentityResolver
from src.video.clip_recipe_apply import RECIPE_FIELD
from tests.gui_v2.test_recipe_bar_rc2 import ManualRunner
from tests.gui_v2.test_v1_6_continue_panel import (
    env as continue_env,  # noqa: F401 - the V1-6 fixture
)

pytestmark = pytest.mark.gui


@pytest.fixture
def env(continue_env, tmp_path):  # noqa: F811
    profiles = GenerationProfileService(
        GenerationProfileStore(tmp_path / "profiles"), ModelIdentityResolver()
    )
    tab = continue_env.tab
    tab.app_controller.generation_profiles = SimpleNamespace(service=profiles)
    runner = ManualRunner()
    bar = tab.recipe_bar
    bar._runner, bar._dispatch_fn = runner, lambda fn: fn()
    continue_env.library = library_for(profiles)
    continue_env.runner = runner
    return continue_env


def _apply(env, recipe_id: str) -> None:
    env.tab.recipe_bar.apply_by_id(recipe_id)
    env.runner.run_all()


def _stage(njr: Any) -> dict[str, Any]:
    return dict(njr.stage_chain[0].extra)


def test_a_continue_recipe_fills_the_form_and_moves_the_hand_off_frame(env, monkeypatch):
    monkeypatch.setattr(
        "src.video.handoff_frame.sharpness", lambda path: float(path.endswith("_00078_.png"))
    )
    tab = env.tab
    tab.open_continue(env.job_id)
    assert tab.continue_panel.pick() == "sharpest"
    engine = tab.workflow_var.get()
    recipe = env.library.save(
        "Carry on",
        "continue_clip",
        {"prompt": "she turns", "motion": "turns to the window", "frame": "last"},
        surface="desktop",
    )

    _apply(env, recipe.recipe_id)

    assert tab.current_task() == "continue_clip"
    assert tab.workflow_var.get() == engine  # a continuation keeps the clip's engine
    assert tab.prompt_text.get("1.0", "end").strip() == "she turns"
    assert tab.continue_panel.pick() == "last"
    assert tab.source_image_var.get() == str(env.frames[-1])
    assert env.jobs.njrs == []  # filling queues nothing


def test_a_frame_recipe_returns_to_the_sharpest_frame(env, monkeypatch):
    monkeypatch.setattr(
        "src.video.handoff_frame.sharpness", lambda path: float(path.endswith("_00078_.png"))
    )
    tab = env.tab
    tab.open_continue(env.job_id)
    tab.continue_panel._on_scale("9")
    assert tab.continue_panel.pick() == ""  # a frame chosen by hand
    recipe = env.library.save("Sharp", "continue_clip", {"frame": "sharpest"}, surface="desktop")

    _apply(env, recipe.recipe_id)

    assert tab.continue_panel.pick() == "sharpest"
    assert tab.source_image_var.get() == str(env.frames[77])


def test_a_frame_recipe_with_no_clip_chosen_says_why_it_was_skipped(env):
    env.tab.select_task("continue_clip")
    recipe = env.library.save("Sharp", "continue_clip", {"frame": "last"}, surface="desktop")
    _apply(env, recipe.recipe_id)
    line = env.tab.recipe_bar.line_var.get().lower()
    assert "start frame" in line and "no clip" in line


def test_the_continuation_carries_the_recipe_as_provenance(env):
    tab = env.tab
    tab.open_continue(env.job_id)
    recipe = env.library.save(
        "Carry on", "continue_clip", {"prompt": "she turns", "motion": "turns"}, surface="desktop"
    )
    _apply(env, recipe.recipe_id)
    tab.motion_intent_panel.phrase_var.set("turns away")  # edited after the apply

    tab._on_submit()

    [njr] = env.jobs.njrs
    record = njr.extra_metadata["video_workflow"][RECIPE_FIELD]
    assert record == {"id": recipe.recipe_id, "revision": 1, "edited": ["motion"]}


def test_a_malformed_recipe_record_never_refuses_a_take(env):
    tab = env.tab
    tab.open_continue(env.job_id)
    tab.recipe_host._applied = SimpleNamespace(
        recipe_id="not a token!", revision=0, name="x", mode="continue_clip", baseline={}
    )
    tab._on_submit()
    [njr] = env.jobs.njrs
    assert RECIPE_FIELD not in njr.extra_metadata["video_workflow"]


@pytest.mark.parametrize("smooth", [True, False])
def test_smooth_in_a_recipe_is_honoured_in_continue(env, smooth):
    """G11: PR #661 made the Smooth playback box control smoothing in Continue, so ``smooth`` is a real field there
    (the design's "always on" is superseded)."""

    tab = env.tab
    tab.open_continue(env.job_id)
    tab.smooth_var.set(not smooth)
    recipe = env.library.save("Smooth", "make_video", {"smooth": smooth}, surface="desktop")

    _apply(env, recipe.recipe_id)

    assert tab.smooth_var.get() is smooth
    tab._on_submit()
    [njr] = env.jobs.njrs
    cut = _stage(njr).get("cut_interpolation")
    assert bool(cut and cut["enabled"]) is smooth
