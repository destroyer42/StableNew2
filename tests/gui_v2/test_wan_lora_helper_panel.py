"""WAN-LORA: the Video Workflow tab offers the pinned helpers for the A14B engine and queues the choice."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from src.pipeline.njr_core_v26 import thaw_json
from tests.helpers.make_video_313 import RECOMMENDED_ID, make_app, make_image, make_window
from tests.helpers.video_tab_driver import drive, drive_part

pytestmark = pytest.mark.gui

DR_LABEL = "DR34ML4Y I2V v2"
LTX_ENGINE = "ltx25_distilled_i2v_v1"
PAIR = [
    {"helper": "general-nsfw-v008a", "high": "0.9", "low": "0.9"},
    {"helper": "dr34ml4y-i2v-v2", "high": "0.6", "low": "0.6"},
]


@pytest.fixture
def env(tk_root, tmp_path):
    app, controller, service = make_app(tmp_path)
    controller.rife_available = lambda: False
    tab = VideoWorkflowTabFrameV2(tk_root, app_controller=app, app_state=SimpleNamespace())
    app.main_window = make_window(tab)
    tab.prompt_text.insert("1.0", "a person waves from a balcony")
    tab.source_image_var.set(make_image(tmp_path / "start.png", size=(768, 1024)))
    yield SimpleNamespace(app=app, controller=controller, service=service, tab=tab, path=tmp_path)
    tab.destroy()


def _choose(tab, index: int, label: str) -> None:
    panel = tab.helper_loras_panel
    panel.helper_vars[index].set(label)
    panel.helper_combos[index].event_generate("<<ComboboxSelected>>")
    drive_part(panel).fill_defaults(
        index
    )  # an unmapped combobox does not deliver the virtual event


def test_the_default_engine_lists_the_pinned_helpers_and_nothing_else(env) -> None:
    tab = env.tab
    assert tab.workflow_var.get() == RECOMMENDED_ID
    assert tab.helper_loras_panel.grid_info()
    assert list(tab.helper_loras_panel.helper_combos[0].cget("values")) == [
        "None",
        "WAN General NSFW v0.08a",
        DR_LABEL,
        "K3NK 4llinOne Helper v1.0",
    ]
    assert tab.get_video_workflow_state(for_submission=True)["helper_loras"] == PAIR
    assert tab.get_video_workflow_state(for_submission=True)["frame_count"] in (81, "81")


def test_a_chosen_helper_is_summarised_queued_and_not_saved_with_the_form(env) -> None:
    tab = env.tab
    _choose(tab, 0, DR_LABEL)
    assert [v.get() for v in tab.helper_loras_panel.strength_vars[0].values()] == ["0.6", "0.6"]
    assert tab.get_video_workflow_state(for_submission=True)["helper_loras"] == [
        {"helper": "dr34ml4y-i2v-v2", "high": "0.6", "low": "0.6"}
    ]  # it moved up from the second row
    assert "helper_loras" not in tab.get_video_workflow_state()
    drive(tab).refresh_run_summary()
    assert f"helper {DR_LABEL} 0.6/0.6" in drive(tab).run_summary.summary_var.get()

    env.controller.submit_video_workflow_job(
        source_image_path=tab.source_image_var.get(),
        form_data=tab.get_video_workflow_state(for_submission=True),
    )

    stage = thaw_json(env.service.submitted[-1].stage_chain[-1].extra)
    assert stage["helper_loras"][0]["helper"] == "dr34ml4y-i2v-v2"


def test_a_restored_form_keeps_its_choice_and_a_new_make_video_starts_at_the_pair(env) -> None:
    tab = env.tab
    state = tab.get_video_workflow_state()
    tab.restore_video_workflow_state(
        {**state, "helper_loras": [{"helper": "k3nk-4llinone-v1", "high": 0.4, "low": 0.0}]}
    )
    assert tab.get_video_workflow_state(for_submission=True)["helper_loras"] == [
        {"helper": "k3nk-4llinone-v1", "high": "0.4", "low": "0"}
    ]

    tab.apply_make_video_defaults()

    assert tab.get_video_workflow_state(for_submission=True)["helper_loras"] == PAIR

    tab.restore_video_workflow_state(state)  # saved with no helper: it stays without one

    assert "helper_loras" not in tab.get_video_workflow_state(for_submission=True)


def test_an_engine_without_helpers_hides_the_rows_and_submits_none(env) -> None:
    tab = env.tab
    _choose(tab, 0, DR_LABEL)
    tab.helper_loras_panel.apply(None)
    assert not tab.helper_loras_panel.grid_info()
    assert "helper_loras" not in tab.get_video_workflow_state(for_submission=True)


def test_queue_asks_before_an_engine_without_helpers_leaves_the_chosen_ones_out(env) -> None:
    tab = env.tab
    _choose(tab, 0, DR_LABEL)
    queued: list[int] = []
    drive(tab).submit = lambda: queued.append(1)
    asked: list[str] = []
    answers = iter([False, True])
    drive(tab).confirm = lambda _title, question: asked.append(question) or next(answers)
    tab.workflow_var.set(LTX_ENGINE)
    tab.update_idletasks()
    assert not tab.helper_loras_panel.grid_info()

    drive(tab).queue()  # no
    assert not queued and DR_LABEL in asked[0]
    drive(tab).queue()  # yes: queued without them
    assert queued == [1]


def test_queue_does_not_ask_for_a_new_clips_untouched_defaults(env) -> None:
    tab = env.tab
    queued: list[int] = []
    drive(tab).submit = lambda: queued.append(1)
    drive(tab).confirm = lambda _title, _question: pytest.fail("nothing was chosen")
    tab.workflow_var.set(LTX_ENGINE)
    tab.update_idletasks()

    drive(tab).queue()

    assert queued == [1]
