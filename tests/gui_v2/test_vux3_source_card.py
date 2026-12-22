"""VUX-3: the one Source card of the Video Workflow tab.

Every way in writes the card, and its badge says what the one Queue sends.  Real Tk widgets; the production
``VideoWorkflowController`` and NJR builder (real catalog) sit behind the recording ``JobService`` stand-in from
``tests.helpers.make_video_313``; workers run inline.  No GPU, Comfy process, model or network.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.gui.controllers.video_workspace_handoff import (
    route_bundle_to_video_workflow,
    route_image_to_video_workflow,
    route_images_to_video_workflow,
)
from src.gui.view_contracts.video_experiment_contract import BackgroundWorkRunner
from src.gui.views import video_workflow_tab_frame_v2 as tab_module
from src.gui.views.video_workflow_continue_v2 import ContinueOpening, apply_continuation
from src.gui.views.video_workflow_run_summary_v2 import (
    ROUTE_BATCH,
    ROUTE_CONTINUE,
    ROUTE_SEQUENCE,
    ROUTE_SINGLE,
    ROUTE_VARIANTS,
)
from src.gui.views.video_workflow_source_card_v2 import (
    HIDE_CROP_LABEL,
    SHOW_CROP_LABEL,
    run_size_line,
    source_badge,
    source_detail_line,
)
from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from src.video.workflow_catalog_wan_a14b import WAN_A14B_ID
from tests.helpers.make_video_313 import RECOMMENDED_ID, make_app, make_image, make_window
from tests.helpers.video_tab_driver import drive, drive_part

pytestmark = pytest.mark.gui

INLINE = BackgroundWorkRunner(spawn=lambda _name, work: work(), dispatch=lambda fn: fn())


class _ManualRunner:
    """Holds batch work until the test drains it (the session's preview and queue steps)."""

    def __init__(self) -> None:
        self.jobs: list[tuple[str, Any, Any]] = []

    def start(self, name: str, work: Any, on_done: Any) -> None:
        self.jobs.append((name, work, on_done))

    def drain(self) -> None:
        while self.jobs:
            _name, work, on_done = self.jobs.pop(0)
            on_done(work())


class _Notebook:
    """The main window's notebook, showing ``text`` until the hand-over selects the Video Workflow tab."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.selected: list[Any] = []

    def select(self, tab: Any) -> None:
        self.selected.append(tab)

    def index(self, tab_id: Any) -> int:
        return 0 if tab_id == "current" and not self.selected else 1

    def tab(self, tab_id: Any, option: str) -> str:
        assert tab_id == "current"
        return self.text if option == "text" else ""


@pytest.fixture
def env(tk_root, tmp_path):
    app, controller, service = make_app(tmp_path)
    controller.rife_available = lambda: False
    tab = VideoWorkflowTabFrameV2(tk_root, app_controller=app, app_state=SimpleNamespace())
    app.main_window = make_window(tab)
    for thumbnail in (tab.source_preview, tab.end_preview):
        thumbnail._runner = INLINE
    drive_part(tab.batch_panel).thumb_runner = INLINE
    drive_part(tab.batch_panel).runner = _ManualRunner()
    drive_part(tab.plan_preview_panel).runner = _ManualRunner()
    answers: list[tuple[str, str]] = []
    drive(tab).confirm = lambda title, question: answers.append((title, question)) or env_answer[0]
    env_answer = [True]
    yield SimpleNamespace(
        app=app,
        controller=controller,
        service=service,
        tab=tab,
        tmp=tmp_path,
        answers=answers,
        answer=env_answer,
    )
    tab.destroy()


def _badge(tab: VideoWorkflowTabFrameV2) -> str:
    return tab.source_badge_var.get()


def _picture(env: Any, name: str, size: tuple[int, int] = (64, 96)) -> str:
    return make_image(env.tmp / name, size)


# ---------------------------------------------------------------- pure helpers


def test_the_badge_follows_the_queue_precedence():
    assert source_badge(
        ROUTE_SINGLE, task_id="animate", source_path="a.png", source_found=True
    ).line == ("✔ This image will run")
    assert source_badge(
        ROUTE_VARIANTS, task_id="animate", source_path="a.png", source_found=True
    ).ok
    seq = source_badge(ROUTE_SEQUENCE, task_id="sequence", source_path="a.png", source_found=True)
    assert seq.text == "This image will run as shot 1"
    four = source_badge(
        ROUTE_BATCH, task_id="batch", source_path="", source_found=False, image_count=4
    )
    assert four.line == "✔ These 4 images will run, one clip each"
    assert not source_badge(
        ROUTE_BATCH, task_id="animate", source_path="a.png", source_found=True
    ).ok
    last = source_badge(
        ROUTE_CONTINUE,
        task_id="continue_clip",
        source_path="f.png",
        source_found=True,
        clip_open=True,
    )
    assert last.text == "The last frame of this clip will run"
    frame = source_badge(
        ROUTE_CONTINUE,
        task_id="continue_clip",
        source_path="f.png",
        source_found=True,
        clip_open=True,
        continue_frame=9,
    )
    assert frame.text == "Frame 10 of this clip will run"
    assert not source_badge(
        ROUTE_CONTINUE, task_id="continue_clip", source_path="", source_found=False
    ).ok
    pair = source_badge(
        ROUTE_SINGLE,
        task_id="between_images",
        source_path="a.png",
        source_found=True,
        end_path="b.png",
        end_found=True,
    )
    assert pair.text == "Start and end will run"
    assert not source_badge(
        ROUTE_SINGLE, task_id="between_images", source_path="a.png", source_found=True
    ).ok
    assert not source_badge(ROUTE_SINGLE, task_id="animate", source_path="", source_found=False).ok
    assert not source_badge(
        ROUTE_SINGLE, task_id="animate", source_path="x.png", source_found=False
    ).ok


def test_the_size_line_says_the_size_it_runs_at_and_the_crop():
    policy = {
        "resize_policy": "cover_resize_center_crop",
        "portrait_target": {"width": 624, "height": 832},
        "landscape_target": {"width": 832, "height": 624},
    }
    assert run_size_line(policy, (624, 832)) == "Runs as 624×832, no crop"
    assert run_size_line(policy, (624, 1248)) == "Runs as 624×832, crops 33%"
    assert run_size_line(None, (100, 100)).startswith("Runs as it is")
    assert run_size_line(policy, None) == ""
    assert source_detail_line("C:/x/portrait_017.png", (832, 1216), "from Review") == (
        "portrait_017.png · 832×1216 · from Review"
    )


# ---------------------------------------------------------------- every way in writes the card


def test_change_writes_the_card_and_queue_sends_that_picture(env, monkeypatch):
    tab = env.tab
    picture = _picture(env, "chosen.png")
    drive(tab).set_text(tab.prompt_text, "she turns to the window")
    monkeypatch.setattr(tab_module.filedialog, "askopenfilename", lambda **_kw: picture)
    tab.change_source_button.invoke()
    assert tab.source_image_var.get() == picture
    assert _badge(tab) == "✔ This image will run"
    assert (
        "chosen.png" in tab.source_detail_var.get() and "chosen file" in tab.source_detail_var.get()
    )
    assert tab.source_preview.path == picture and tab.source_preview.shown
    assert "Runs as" in tab.source_size_var.get()
    # The badge also stays in view on the Run summary bar, beside the one Queue.
    assert str(tab.source_summary_label.cget("textvariable")) == str(tab.source_badge_var)
    sent: list[str] = []
    submit = env.app.submit_video_workflow_job
    env.app.submit_video_workflow_job = lambda **kw: sent.append(kw["source_image_path"]) or submit(
        **kw
    )
    drive(tab).queue()
    assert sent == [picture] and env.service.submitted, tab.status_var.get()


def test_latest_output_writes_the_card(env):
    tab = env.tab
    picture = _picture(env, "latest.png")
    env.app.get_latest_output_image_path = lambda: picture
    tab.use_latest_output_button.invoke()
    assert tab.source_image_var.get() == picture
    assert "latest output" in tab.source_detail_var.get()


def test_a_make_video_handoff_names_the_tab_it_came_from(env):
    tab = env.tab
    picture = _picture(env, "review.png")
    window = make_window(tab)
    window.center_notebook = _Notebook("Review")
    route_image_to_video_workflow(
        main_window=window, image_path=picture, status_message="From Review"
    )
    assert tab.source_image_var.get() == picture
    assert tab.source_detail_var.get().endswith("from Review")
    assert _badge(tab) == "✔ This image will run"


def test_a_clip_handoff_keeps_its_bundle_only_until_another_picture_is_typed(env):
    # The stale-bundle bug: a typed or browsed picture kept the clip's bundle summary ("Handoff: …").
    tab = env.tab
    frame = _picture(env, "frame_001.png")
    window = make_window(tab)
    window.center_notebook = _Notebook("History")
    route_bundle_to_video_workflow(
        main_window=window, bundle={"thumbnail_path": frame, "primary_path": "C:/tmp/clip.mp4"}
    )
    assert drive(tab).source_bundle is not None and "(a clip)" in tab.source_detail_var.get()
    other = _picture(env, "other.png")
    tab.source_image_var.set(other)  # typed into the File field
    assert drive(tab).source_bundle is None
    assert "typed" in tab.source_detail_var.get()
    assert "frame_001" not in tab.source_summary_var.get()


def test_a_several_image_handoff_switches_to_several_images(env):
    tab = env.tab
    first, second = _picture(env, "a.png"), _picture(env, "b.png")
    route_images_to_video_workflow(main_window=make_window(tab), image_paths=[first, second])
    assert tab.several_images_var.get() is True
    assert drive(tab).queue_route() == ROUTE_BATCH
    assert _badge(tab) == "✔ These 2 images will run, one clip each"
    assert not tab.source_one_frame.winfo_manager()  # the single picture is not what runs
    assert tab.batch_panel.count_var.get() == "2 images"
    assert len(tab.batch_panel.thumb_labels) == 2


def test_the_list_added_in_the_card_turns_several_images_on(env):
    tab = env.tab
    tab.several_images_radio.invoke()
    assert drive(tab).queue_route() == ROUTE_BATCH
    assert _badge(tab).startswith("⚠ No images yet")
    assert tab.queue_workflow_button.instate(["disabled"])
    assert "Add images" in tab.queue_block_reason_var.get()
    drive_part(tab.batch_panel).session.choose_files(
        [_picture(env, "a.png"), _picture(env, "b.png")]
    )
    tab.batch_panel.refresh()
    assert _badge(tab) == "✔ These 2 images will run, one clip each"


def test_going_back_to_one_image_asks_before_the_list_is_cleared(env):
    tab = env.tab
    assert tab.set_source_batch([_picture(env, "a.png"), _picture(env, "b.png")])
    env.answer[0] = False
    tab.one_image_radio.invoke()
    assert env.answers and drive(tab).batch_session.count == 2 and tab.several_images_var.get()
    env.answer[0] = True
    tab.one_image_radio.invoke()
    assert drive(tab).batch_session.count == 0 and not tab.several_images_var.get()
    assert drive(tab).queue_route() == ROUTE_SINGLE


def test_saved_state_rerun_and_storyboard_each_write_the_card(env):
    tab = env.tab
    picture = _picture(env, "saved.png")
    tab.restore_video_workflow_state({"workflow_id": RECOMMENDED_ID, "source_image_path": picture})
    assert tab.source_image_var.get() == picture and "saved form" in tab.source_detail_var.get()

    drive(tab).restore_form_for_storyboard(
        {"workflow_id": RECOMMENDED_ID, "source_image_path": picture}
    )
    assert "from the Storyboard" in tab.source_detail_var.get()
    assert _badge(tab) == "✔ This image will run as shot 1"

    opening = SimpleNamespace(
        form={"workflow_id": RECOMMENDED_ID, "source_image_path": picture, "task": "animate"},
        snapshot=SimpleNamespace(job_id="abcdef123456", driver=None, frame_count=81),
        driver=None,
    )
    tab.apply_rerun(opening)  # type: ignore[arg-type]
    assert "re-run of job abcdef12" in tab.source_detail_var.get()
    assert _badge(tab) == "✔ This image will run"


# ---------------------------------------------------------------- Continue a clip


def _continue(env: Any, frames: int = 3) -> list[str]:
    tab = env.tab
    paths = [_picture(env, f"frame_{index:03d}.png") for index in range(frames)]
    clip = SimpleNamespace(
        job_id="clip1234abcd",
        workflow_id=WAN_A14B_ID,
        workflow_label="A14B",
        prompt="she turns",
        motion_phrase="",
        negative_prompt="",
        helper_loras=(),
        ltx_loras=(),
        ltx_lora_dropped="",
        helpers_dropped="",
        length_clamped=False,
        frame_count=81,
        takes_storyboard=True,
        storyboard_id="",
        frame_paths=tuple(paths),
        reason="",
    )
    opening = ContinueOpening(clip=clip, last_frame=paths[-1])  # type: ignore[arg-type]
    drive(tab).continue_host = SimpleNamespace(opening=opening)
    apply_continuation(tab, opening)
    return paths


def test_continue_says_which_frame_of_the_clip_will_run(env):
    tab = env.tab
    paths = _continue(env)
    assert tab.current_task() == "continue_clip"
    assert _badge(tab) == "✔ The last frame of this clip will run"
    assert tab.source_image_var.get() == paths[-1]
    assert "joins this clip's Storyboard" in tab.continue_panel.clip_var.get()
    drive_part(tab.continue_panel).on_scale("0")
    assert tab.source_image_var.get() == paths[0]
    assert _badge(tab) == "✔ Frame 1 of this clip will run"


def test_choosing_a_new_picture_while_continuing_asks_first(env, monkeypatch):
    tab = env.tab
    _continue(env)
    picture = _picture(env, "new.png")
    monkeypatch.setattr(tab_module.filedialog, "askopenfilename", lambda **_kw: picture)
    env.answer[0] = False
    tab.change_source_button.invoke()
    assert env.answers[-1][1] == "Start a prompt-only clip from this picture instead?"
    assert tab.current_task() == "continue_clip" and tab.source_image_var.get() != picture
    env.answer[0] = True
    tab.change_source_button.invoke()
    assert tab.current_task() == "animate" and tab.source_image_var.get() == picture


# ---------------------------------------------------------------- Start & end image


def test_start_and_end_show_both_pictures_and_swap(env):
    tab = env.tab
    start, end = _picture(env, "start.png"), _picture(env, "end.png", (96, 64))
    assert tab.select_task("between_images")
    tab.set_source_image_path(start)
    assert _badge(tab).startswith("⚠ No end image yet")
    tab.end_anchor_var.set(end)
    drive(tab).refresh_queue_gate()
    assert _badge(tab) == "✔ Start and end will run"
    assert tab.end_preview.path == end and tab.end_preview.shown
    tab.swap_images_button.invoke()
    assert tab.source_image_var.get() == end and tab.end_anchor_var.get() == start


def test_the_end_image_is_set_aside_in_other_modes_and_comes_back(env):
    # The end image carried across modes: it was submitted by the next engine that accepts an end anchor.
    tab = env.tab
    assert tab.select_task("between_images")
    end = _picture(env, "end.png")
    tab.end_anchor_var.set(end)
    assert tab.select_task("animate")
    assert tab.end_anchor_var.get() == ""
    assert tab.get_video_workflow_state(for_submission=True)["end_anchor_path"] == ""
    assert tab.select_task("between_images")
    assert tab.end_anchor_var.get() == end  # back before queueing: restored

    drive(tab).end_aside = ""
    assert tab.select_task("animate")
    drive(tab).end_aside = end
    drive(tab).batch_queued(["job-1"])  # any queue ends the set-aside
    assert drive(tab).end_aside == ""


# ---------------------------------------------------------------- Show crop, crop warning, Preview plan


def test_show_crop_shows_the_prepared_copy_from_the_readiness_preview(env):
    tab = env.tab
    tab.set_source_image_path(_picture(env, "pic.png"))
    png = Path(_picture(env, "prepared.png", (40, 52))).read_bytes()
    view = SimpleNamespace(
        source_state="ready",
        source_png=png,
        source_lines=(
            "Source: 64x96",
            "Prepared: 624x832 portrait (the exact prepared image)",
            "Crop: …",
        ),
        source_message="",
        advisory_lines=(),
        accepts_driving_video=False,
    )
    drive(tab).readiness_rendered(view)
    assert not tab.source_crop_frame.winfo_manager()
    tab.show_crop_button.invoke()
    assert tab.source_crop_frame.winfo_manager()
    assert str(tab.show_crop_button.cget("text")) == HIDE_CROP_LABEL
    assert drive(tab).source_crop_photo is not None
    assert "Prepared: 624x832" in tab.source_crop_caption_var.get()
    tab.show_media_var.set(False)
    drive(tab).readiness_rendered(view)  # the readiness panel renders again with the new rule
    assert (
        drive(tab).source_crop_photo is None
        and "Show media is off" in tab.source_crop_caption_var.get()
    )
    tab.show_crop_button.invoke()
    assert not tab.source_crop_frame.winfo_manager()
    assert str(tab.show_crop_button.cget("text")) == SHOW_CROP_LABEL


def test_a_picture_the_engine_crops_shows_the_warning_in_the_card(env):
    tab = env.tab
    assert tab.workflow_var.get() == RECOMMENDED_ID
    tab.set_source_image_path(_picture(env, "wide.png", (400, 100)))
    warning = tab.source_crop_warning_var.get()
    assert warning.startswith("⚠") and "cut away" in warning
    assert tab.source_crop_warning_label.winfo_manager()
    tab.set_source_image_path(_picture(env, "fits.png", (624, 832)))
    assert tab.source_crop_warning_var.get() == ""


def test_preview_plan_never_turns_the_image_list_on(env):
    # The frozen-plan bug: Preview plan quietly entered batch mode and left the one Queue disabled.
    tab = env.tab
    tab.set_source_image_path(_picture(env, "pic.png"))
    drive(tab).preview_plan()
    assert (
        drive(tab).batch_session.active is False and drive(tab).plan_preview_session.active is True
    )
    assert tab.several_images_var.get() is False
    assert drive(tab).queue_route() == ROUTE_SINGLE
    assert tab.queue_workflow_button.instate(["!disabled"])
    form = drive(tab).read_batch_form()
    assert (
        "_preview_reference_path" not in form
    )  # the list's form never carries the one-picture reference
    assert drive(tab).read_plan_form()["_preview_reference_path"] == tab.source_image_var.get()
    drive_part(
        tab.plan_preview_panel
    ).runner.drain()  # the preview finishes (a running one is never cut short)
    assert drive(tab).batch_session.active is False and tab.queue_workflow_button.instate(
        ["!disabled"]
    )
    tab.set_source_image_path(_picture(env, "other.png"))
    assert drive(tab).plan_preview_session.active is False  # a plan for another picture is dropped


def test_from_history_opens_job_history_and_queues_nothing(env):
    tab = env.tab
    tab.source_history_button.invoke()
    assert env.app.main_window.center_notebook.selected == [env.app.main_window.pipeline_tab]
    assert "Make Video" in tab.status_var.get() and env.service.calls == []
