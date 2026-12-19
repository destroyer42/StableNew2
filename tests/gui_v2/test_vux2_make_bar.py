"""VUX-2: the Make bar, the cards from ``make_modes.cards_for`` and the one Queue of the Video Workflow tab.

Real Tk widgets; the production ``VideoWorkflowController`` and NJR builder (real catalog) sit behind the recording
``JobService`` stand-in from ``tests.helpers.make_video_313``.  No GPU, Comfy process, model or network.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from src.gui.view_contracts.video_runtime_readiness_contract import (
    STATE_ERROR,
    STATE_IDLE,
    STATE_LOADING,
    STATE_READY,
    RuntimeReadinessView,
)
from src.gui.views.video_workflow_cards_v2 import CARD_ORDER, RUN_CARD
from src.gui.views.video_workflow_layout_v2 import VIEW_CREATE, VIEW_EVALUATE
from src.gui.views.video_workflow_run_summary_v2 import (
    ROUTE_BATCH,
    ROUTE_CONTINUE,
    ROUTE_SEQUENCE,
    ROUTE_SINGLE,
    ROUTE_VARIANTS,
    queue_route,
    runtime_chip_text,
)
from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from src.gui.views.video_workflow_task_panel_v2 import WorkflowTaskSelector
from src.video.make_modes import MAKE_MODES, cards_for, mode_for_task
from src.video.workflow_tasks import TASKS
from tests.helpers.make_video_313 import make_app, make_image, make_window
from tests.helpers.video_tab_driver import drive

pytestmark = pytest.mark.gui

#: Built later: Try variants is VUX-8's card; "run" is the Run summary bar under the cards.
NOT_A_FORM_CARD = {"try_variants", RUN_CARD}


@pytest.fixture
def env(tk_root, tmp_path):
    app, controller, service = make_app(tmp_path)
    controller.rife_available = lambda: True
    tab = VideoWorkflowTabFrameV2(tk_root, app_controller=app, app_state=SimpleNamespace())
    app.main_window = make_window(tab)
    tab.show_experimental_var.set(
        True
    )  # every mode has an engine to pick (LTX start-and-end is experimental)
    yield SimpleNamespace(app=app, controller=controller, service=service, tab=tab, tmp=tmp_path)
    tab.destroy()


def _record(tab: VideoWorkflowTabFrameV2) -> dict[str, Any]:
    return drive(tab).workflow_record()


# ---------------------------------------------------------------- the Make bar


def test_the_make_bar_offers_the_five_make_options_with_their_words(tk_root):
    calls: list[str] = []
    bar = WorkflowTaskSelector(tk_root, on_select=lambda task: calls.append(task) or True)
    assert list(bar.buttons) == [mode.task_id for mode in MAKE_MODES]
    assert "batch" not in bar.buttons  # D2: Several images is a Source switch, not an option
    for mode in MAKE_MODES:
        assert bar.buttons[mode.task_id].cget("text") == mode.label
    assert bar.description_var.get() == MAKE_MODES[0].description
    bar.buttons["sequence"].invoke()
    assert calls == ["sequence"] and bar.task_var.get() == "sequence"
    assert bar.description_var.get() == mode_for_task("sequence").description
    bar.destroy()


def test_a_saved_many_images_task_shows_as_prompt_only_and_choosing_it_again_changes_nothing(
    tk_root,
):
    calls: list[str] = []
    bar = WorkflowTaskSelector(tk_root, on_select=lambda task: calls.append(task) or True)
    bar.set_task("batch")
    assert bar.current == "batch" and bar.task_var.get() == "animate"
    bar.buttons["animate"].invoke()
    assert calls == [] and bar.current == "batch"  # the option shown is not a new choice
    bar.destroy()


def test_the_make_bar_is_the_first_row_of_the_tab(env):
    tab = env.tab
    info = tab.task_selector.grid_info()
    assert tab.task_selector.master is drive(tab).header_frame and int(info["row"]) == 0
    assert (
        tab.view_switch.master.master is drive(tab).header_frame
    )  # Create | Evaluate on the same row


# ---------------------------------------------------------------- cards from cards_for


@pytest.mark.parametrize("mode", [mode.task_id for mode in MAKE_MODES])
def test_each_mode_shows_exactly_the_cards_make_modes_lists(env, mode):
    tab = env.tab
    assert tab.select_task(mode), mode
    listed = [card.card_id for card in cards_for(mode, _record(tab))]
    assert set(listed) - set(CARD_ORDER) <= NOT_A_FORM_CARD
    expected = tuple(card_id for card_id in CARD_ORDER if card_id in listed)
    assert tab.visible_card_ids() == expected
    for card_id, frame in drive(tab).cards.cards.items():
        assert bool(frame.winfo_manager()) is (card_id in expected), card_id
    titles = [str(drive(tab).card(card_id).cget("text")) for card_id in expected]
    assert titles == [
        f"{n} {card.title}"
        for n, card in enumerate(
            (c for c in cards_for(mode, _record(tab)) if c.card_id in expected), start=1
        )
    ]


def test_the_driver_cards_hold_the_driver_and_alignment_and_leave_with_the_mode(env):
    tab = env.tab
    assert tab.select_task("follow_clip")
    assert tab.follow_clip_frame.master is drive(tab).card("driver_video")
    assert tab.align_card.master is drive(tab).card("line_up")  # VUX-5: the inline card
    assert tab.alignment_row.master is tab.align_card
    assert tab.sequence_panel.master is drive(tab).card("shots")
    assert tab.select_task("animate")
    assert not drive(tab).card("driver_video").winfo_manager()
    assert not drive(tab).card("line_up").winfo_manager()


# ---------------------------------------------------------------- D7 and the gated controls


@pytest.mark.parametrize("mode", [task.task_id for task in TASKS])
def test_the_unused_controls_are_not_on_the_form_in_any_mode(env, mode):
    tab = env.tab
    tab.select_task(mode)
    for widget in (
        tab.keyframes_section,
        tab.motion_combo,
        tab.motion_label,
        tab.use_svd_row,
        tab.frame_count_frame,
        tab.output_route_combo,
        tab.effective_settings_section,
    ):
        assert not widget.winfo_manager(), widget


def test_negative_shows_only_for_an_engine_that_reads_it(env):
    tab = env.tab
    reads = bool((_record(tab).get("form_visibility") or {}).get("negative_prompt"))
    assert bool(tab.negative_prompt_text.winfo_manager()) is reads
    assert bool(tab.negative_label.winfo_manager()) is reads
    record = dict(_record(tab))
    record["form_visibility"] = {**record["form_visibility"], "negative_prompt": not reads}
    drive(tab).apply_workflow_capabilities(record)
    assert bool(tab.negative_prompt_text.winfo_manager()) is (not reads)


# ---------------------------------------------------------------- one Queue


def test_queue_route_follows_the_queue_precedence():
    assert queue_route("continue_clip", several_images=True) == ROUTE_CONTINUE
    assert queue_route("sequence", several_images=True) == ROUTE_SEQUENCE
    assert queue_route("animate", several_images=True, variants=True) == ROUTE_BATCH
    assert queue_route("follow_clip", several_images=False, variants=True) == ROUTE_VARIANTS
    for task in ("animate", "follow_clip", "between_images", "batch"):
        assert queue_route(task, several_images=False) == ROUTE_SINGLE


def test_there_is_one_queue_and_the_old_buttons_are_not_shown(env):
    tab = env.tab
    assert tab.queue_workflow_button is drive(tab).run_summary.queue_button
    assert tab.queue_workflow_button.cget("text") == "Queue"
    assert not tab.sequence_panel.queue_button.winfo_manager()
    drive(tab).batch_session.choose_files(
        [make_image(env.tmp / "a.png"), make_image(env.tmp / "b.png")]
    )
    tab.batch_panel.refresh()
    assert not tab.batch_panel.queue_button.winfo_manager()
    assert not tab.batch_panel.preview_button.winfo_manager()


def test_one_image_modes_queue_through_submit_video_workflow_job(env):
    tab = env.tab
    tab.set_source_image_path(make_image(env.tmp / "source.png"))
    drive(tab).set_text(tab.prompt_text, "she turns and smiles")
    # Smoothing needs a RIFE install, which hosted CI has none of (the conftest hides any local one); this test is
    # about the Make bar's Queue route, so it queues without smoothing.
    tab.smooth_var.set(False)
    tab.queue_workflow_button.invoke()
    assert len(env.service.calls) == 1, tab.status_var.get()


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("continue_clip", "continue"), ("sequence", "sequence")],
)
def test_continue_and_multi_shot_queue_through_their_own_submissions(
    env, monkeypatch, mode, expected
):
    tab = env.tab
    calls: list[str] = []
    drive(tab).continue_host = SimpleNamespace(queue=lambda form, index: calls.append("continue"))
    monkeypatch.setattr(tab.sequence_panel, "queue", lambda: calls.append("sequence"))
    tab.set_source_image_path(make_image(env.tmp / "source.png"))
    assert tab.select_task(mode)
    drive(tab).queue()
    assert calls == [expected] and env.service.calls == []


def test_several_images_queue_and_preview_through_the_image_list(env, monkeypatch):
    tab = env.tab
    calls: list[str] = []
    monkeypatch.setattr(tab.batch_panel, "queue", lambda: calls.append("queue"))
    monkeypatch.setattr(tab.batch_panel, "preview", lambda: calls.append("preview"))
    drive(tab).batch_session.choose_files(
        [make_image(env.tmp / "a.png"), make_image(env.tmp / "b.png")]
    )
    tab.batch_panel.refresh()
    assert drive(tab).queue_route() == ROUTE_BATCH
    # Not previewed yet: Queue is off and says why; Preview plan is offered.
    assert str(tab.queue_workflow_button.cget("state")) == "disabled"
    assert "Preview plan first" in tab.queue_block_reason_var.get()
    assert tab.frozen_plan_button.winfo_manager()
    drive(tab).preview_plan()
    drive(tab).queue()
    assert calls == ["preview", "queue"] and env.service.calls == []
    assert "2 clips" in drive(tab).run_summary.summary_var.get()


def test_preview_plan_is_not_offered_when_continuing(env):
    tab = env.tab
    assert tab.select_task("continue_clip")
    assert not tab.frozen_plan_button.winfo_manager()


def test_queue_and_the_run_summary_show_only_in_create(env):
    tab = env.tab
    tab.select_view(VIEW_EVALUATE)
    assert not drive(tab).run_summary.winfo_manager()
    tab.select_view(VIEW_CREATE)
    assert drive(tab).run_summary.winfo_manager()


def test_the_run_summary_names_the_engine_length_and_seed(env):
    tab = env.tab
    summary = drive(tab).run_summary.summary_var.get()
    assert summary.startswith("A14B CK")
    assert "new seed" in summary or "seed " in summary


# ---------------------------------------------------------------- runtime readiness chip


def _view(
    state: str, *, block: str = "", repair: bool = False, busy: bool = False
) -> RuntimeReadinessView:
    return RuntimeReadinessView(state, "summary", (), block, busy, repair_available=repair)


def test_runtime_chip_words():
    assert runtime_chip_text(None) == ""
    assert runtime_chip_text(_view(STATE_IDLE)) == ""
    assert runtime_chip_text(_view(STATE_LOADING, busy=True)) == "Checking ComfyUI…"
    assert runtime_chip_text(_view(STATE_ERROR)) == "ComfyUI not checked · Details"
    assert runtime_chip_text(_view(STATE_READY)) == "ComfyUI ready"
    assert (
        runtime_chip_text(_view(STATE_READY, block="no", repair=True)) == "ComfyUI not set up · Fix"
    )
    assert runtime_chip_text(_view(STATE_READY, block="no")) == "ComfyUI blocked · Details"


def test_the_runtime_chip_opens_and_closes_todays_panel(env, monkeypatch):
    tab = env.tab
    strip = tab.runtime_readiness_strip
    monkeypatch.setattr(strip, "request_refresh", lambda force=False: None)
    assert not strip.is_open
    drive(tab).runtime_chip_clicked()
    assert strip.is_open
    drive(tab).runtime_chip_clicked()
    assert not strip.is_open and not strip.winfo_manager()


# ---------------------------------------------------------------- saved state


@pytest.mark.parametrize("saved", [task.task_id for task in TASKS])
def test_saved_state_with_each_old_task_id_restores(env, saved):
    tab = env.tab
    assert tab.select_task(mode_for_task(saved).task_id)
    state = tab.get_video_workflow_state()
    state["task"] = saved
    tab.select_task("animate" if saved != "animate" else "sequence")
    tab.restore_video_workflow_state(state)
    expected = mode_for_task(saved).task_id  # "batch" opens as Prompt-only: no images are saved
    assert tab.current_task() == expected
    assert tab.task_selector.task_var.get() == expected
    assert tab.workflow_var.get() == state["workflow_id"]
    assert tab.visible_card_ids()[0] == "source"
