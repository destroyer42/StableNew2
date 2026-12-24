"""PC-CONTINUE-MANY-LEFT: the recipe and helper LoRA choices of the window that continues several clips."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from src.controller.continue_clips import ManyChoices
from src.gui.views.video_workflow_continue_many_v2 import (
    CHOSEN_HELPERS,
    NO_HELPER_LORAS,
    ContinueManyDialog,
)
from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from tests.gui_v2.test_continue_many import Env, _inline
from tests.helpers.make_video_313 import make_app, make_window
from tests.helpers.video_tab_driver import drive


def _recipe(**values: Any) -> Any:
    return SimpleNamespace(
        recipe_id="r1", revision=1, name="Rain", target="continue_clip", values=values
    )


@pytest.mark.gui
def test_the_window_keeps_each_clips_own_until_a_recipe_or_helper_is_chosen(
    tk_root, tmp_path
) -> None:
    env = Env(tmp_path / "clips")
    service, _queued = env.service("pc")
    app, controller, _service = make_app(tmp_path / "app")
    controller.rife_available = lambda: False
    tab = VideoWorkflowTabFrameV2(tk_root, app_controller=app, app_state=SimpleNamespace())
    app.main_window = make_window(tab)
    dialog = ContinueManyDialog(
        tk_root,
        env.clips,
        service=lambda: service,
        on_queued=lambda _result: None,
        runner=_inline(),
        recipes=[_recipe(motion="it rains", duration_seconds=2.0, smooth=False)],
        records=drive(tab).workflow_map,
    )
    assert dialog.plan is not None and dialog.plan.choices == ManyChoices(pick="sharpest")
    assert dialog.helper_panel is not None and not dialog.helper_panel.winfo_manager()

    dialog.recipe_var.set("Rain")
    dialog.choose_recipe()
    dialog.check()
    assert (dialog.motion_var.get(), dialog.length_var.get()) == ("it rains", "2 s")
    assert "Not used from this recipe: smooth" in dialog.recipe_note_var.get()
    assert dialog.plan.choices.seconds == 2.0 and dialog.plan.choices.helpers is None

    dialog.helpers_var.set(NO_HELPER_LORAS)
    dialog.check()
    assert dialog.plan.choices.helpers == ()
    dialog.helpers_var.set(CHOSEN_HELPERS)
    dialog.check()
    assert dialog.plan.choices.helpers, "the engine's default helpers, shown and then sent"
    dialog.destroy()
    tab.destroy()
