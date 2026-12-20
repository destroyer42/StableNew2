"""MOTION-PROMPTS: Motion ideas ▾ and ☆ beside the Video Workflow tab's Motion field. Real Tk widgets; the AI service,
the recipe shelf and the evidence are stand-ins. No network, model or GPU."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from src.ai_assist.contracts import (
    SUGGESTION_SCHEMA_ID,
    AssistOutcome,
    AssistSuggestion,
    OutcomeCode,
    SuggestionKind,
)
from src.gui.views import video_workflow_tab_frame_v2 as tab_module
from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from src.video.motion_presets import FIELD_MOTION_PHRASE
from src.video.motion_prompt_ideas import MotionPromptSource
from tests.gui_v2.test_motion_ai_suggest import FakeAi
from tests.helpers.make_video_313 import make_app, make_image, make_window
from tests.helpers.video_tab_driver import drive
from tests.video.test_motion_prompt_ideas import FakeShelf, _decision

pytestmark = pytest.mark.gui


class IdeasAi(FakeAi):
    def ideas(self, *phrases: str) -> None:
        request = self.requests[-1]
        suggestion = AssistSuggestion(
            SUGGESTION_SCHEMA_ID,
            SuggestionKind.MOTION_IDEAS,
            request.request_id,
            motion_ideas=phrases,
        )
        self.done(AssistOutcome(OutcomeCode.SUGGESTION, request.request_id, suggestion=suggestion))


@pytest.fixture
def env(tk_root, tmp_path, monkeypatch):
    app, controller, _service = make_app(tmp_path)
    controller.rife_available = lambda: False
    ai = IdeasAi()
    app.ai_assist = ai
    shelf = FakeShelf()
    shelf.save("Little wave", "make_video", {"motion": "a small wave"})
    records = tmp_path / "learning_records.jsonl"
    records.write_text(
        json.dumps(_decision("aa", "out/a.mp4", "retain", "2026-11-01", job="job-a")) + "\n",
        encoding="utf-8",
    )
    source = MotionPromptSource(
        shelf=lambda: shelf,
        records_path=lambda: records,
        repository=lambda: None,
        snapshots=lambda ids: {job_id: {"recorded": True} for job_id in ids},
    )
    monkeypatch.setattr(
        "src.video.motion_prompt_ideas.phrase_of_snapshot", lambda snapshot: "turns to the window"
    )
    monkeypatch.setattr(tab_module, "motion_prompt_source_for", lambda found: source)
    tab = VideoWorkflowTabFrameV2(tk_root, app_controller=app, app_state=SimpleNamespace())
    app.main_window = make_window(tab)
    tab.prompt_text.insert("1.0", "a barn in a field")
    tab.source_image_var.set(make_image(tmp_path / "source.png"))
    yield SimpleNamespace(tab=tab, ai=ai, shelf=shelf, panel=tab.motion_intent_panel, root=tk_root)
    window = tab.motion_ideas_host.window
    if window is not None and window.winfo_exists():
        window.destroy()
    tab.destroy()


def settle(env, done, what: str) -> None:
    deadline = time.monotonic() + 10
    while not done() and time.monotonic() < deadline:
        env.root.update()
        time.sleep(0.01)
    assert done(), what


def opened(env):
    env.panel.ideas_button.invoke()
    window = env.tab.motion_ideas_host.window
    assert window is not None
    settle(env, lambda: window.lists["kept"].size() == 1, "the lists were not loaded")
    return window


def test_the_buttons_sit_beside_the_motion_field(env) -> None:
    assert env.panel.ideas_button.master is env.panel.suggest_row
    assert env.panel.star_button.master is env.panel.suggest_row
    assert env.panel.ideas_button.cget("text") == "Motion ideas ▾"


def test_the_window_lists_saved_and_kept_and_use_fills_the_field(env) -> None:
    window = opened(env)
    assert window.lists["saved"].get(0, "end") == ("a small wave",)
    assert window.lists["kept"].get(0, "end") == ("turns to the window",)
    window.select_tab("kept")
    window.lists["kept"].selection_set(0)
    window.use_current()
    assert env.panel.phrase_var.get() == "turns to the window"
    assert FIELD_MOTION_PHRASE in drive(env.tab).pins.pinned, (
        "a picked idea is the operator's choice"
    )
    assert env.ai.requests == [], "opening the list asks no AI"


def test_use_without_a_choice_says_so(env) -> None:
    window = opened(env)
    window.use_current()
    assert "Pick motion words" in window.status_var.get()


def test_the_star_saves_the_fields_words_once(env) -> None:
    env.panel.phrase_var.set("  the camera pans left ")
    env.panel.star_button.invoke()
    saved = "Saved to your motion prompts."
    settle(env, lambda: env.tab.status_var.get() == saved, "nothing was saved")
    assert len(env.shelf.recipes) == 2
    assert env.shelf.recipes[-1].values == {"motion": "the camera pans left"}
    env.tab.status_var.set("")
    env.panel.star_button.invoke()
    settle(env, lambda: env.tab.status_var.get() == saved, "no answer")
    assert len(env.shelf.recipes) == 2, "words already saved are not saved again"
    env.panel.phrase_var.set("")
    env.panel.star_button.invoke()
    assert "Type motion words first" in env.tab.status_var.get()


def test_suggest_asks_for_ideas_off_the_tk_thread_and_lists_them(env) -> None:
    window = opened(env)
    window.suggest_button.invoke()
    settle(env, lambda: bool(env.ai.requests), window.status_var.get())
    [request] = env.ai.requests
    assert request.kind is SuggestionKind.MOTION_IDEAS
    assert request.image_jpeg[:2] == b"\xff\xd8" and request.positive_text == "a barn in a field"
    assert request.example_phrases == ("a small wave", "turns to the window")
    assert "disabled" in window.suggest_button.state()
    env.ai.ideas("leaves drift past", "the barn door swings open")
    assert window.lists["suggested"].get(0, "end") == (
        "leaves drift past",
        "the barn door swings open",
    )
    assert window.current_tab() == "suggested" and "disabled" not in window.suggest_button.state()
    assert env.panel.phrase_var.get() == "", "a suggestion is never applied by itself"


def test_an_answer_of_only_owned_phrases_is_said(env) -> None:
    window = opened(env)
    window.suggest_button.invoke()
    settle(env, lambda: bool(env.ai.requests), window.status_var.get())
    env.ai.ideas()  # every idea repeated an example
    assert "you already have" in window.status_var.get()
    assert "disabled" not in window.suggest_button.state()


def test_suggest_needs_the_vision_worker_and_a_source(env) -> None:
    window = opened(env)
    env.ai.approval = None
    window.suggest_button.invoke()
    assert "vision model" in window.status_var.get() and env.ai.requests == []
