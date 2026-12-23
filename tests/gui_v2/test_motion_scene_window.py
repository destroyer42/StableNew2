"""MOTION-SCENE-1: the experimental Motion scene window and its two ways in from the Storyboard tab."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from src.controller.motion_scene_service import CONSENT_NEEDED, SceneDraft
from src.gui.view_contracts.storyboard_tree_contract import StoryboardTreeContract
from src.gui.views import motion_scene_window_v2 as window_module
from src.gui.views.motion_scene_window_v2 import RUN_TEXT, SAVE_TEXT, MotionSceneWindowV2
from src.gui.widgets.storyboard_columns_v2 import StoryboardColumnsV2
from src.video.motion_library.scenes import MotionScene, MotionSceneError, ScenePart
from tests.gui_v2.storyboard_tab_helpers import FakeService

pytestmark = pytest.mark.gui

PARTS = tuple(ScenePart(sha256=c * 64, frames=81, fps=16.0, words="walks") for c in "ab")
SCENE = MotionScene(scene_id="s1", name="Walk", parts=PARTS, created_at="2026-12-23T00:00:00Z")


class Now:
    """A runner that does the work at once."""

    def submit(self, _key: str, work: Any, *, on_result: Any = None, on_error: Any = None) -> None:
        try:
            result = work()
        except Exception as exc:  # noqa: BLE001 - the runner's contract
            on_error(exc)
            return
        on_result(result)


class Scenes:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.too_long = False

    def scenes(self) -> tuple[MotionScene, ...]:
        return (SCENE,)

    def library_clips(self) -> tuple[tuple[str, str], ...]:
        return (("m1", "Turn"), ("m2", "Walk in"))

    def plan(self, parts: Any) -> Any:
        if self.too_long:
            raise MotionSceneError("9 parts are too long for one job")
        return SimpleNamespace(summary=lambda: f"{len(parts)} parts, 10.0 s of film")

    def draft_from_take(self, *take: str) -> SceneDraft:
        self.calls.append(("draft", *take))
        return SceneDraft(PARTS, {}, "original.png")

    def _submit(self, *call: Any, experimental_opt_in: bool) -> str:
        if not experimental_opt_in:
            raise MotionSceneError(CONSENT_NEEDED)
        self.calls.append(call)
        return "job"

    def submit(self, draft: SceneDraft, picture: str, **choices: Any) -> str:
        return self._submit("row", draft.parts, picture, **choices)

    def submit_scene(self, scene_id: str, picture: str, **choices: Any) -> str:
        return self._submit("scene", scene_id, picture, **choices)

    def make_scene(self, picture: str, lines: list[str], *, title: str, **choices: Any) -> Any:
        self._submit("make", picture, lines, title, **choices)
        return SimpleNamespace(tree=SimpleNamespace(storyboard_id="new"))

    def save_draft(self, name: str, draft: SceneDraft) -> MotionScene:
        self.calls.append(("save", name, draft.parts))
        return SCENE

    def save_library_clips(self, name: str, ids: Any, words: str) -> MotionScene:
        self.calls.append(("clips", name, ids, words))
        return SCENE


def _window(root: Any, service: Scenes, **options: Any) -> MotionSceneWindowV2:
    return MotionSceneWindowV2(root, service, runner=Now(), **options)


def test_a_saved_scene_shows_its_plan_and_needs_consent_for_each_job(tk_root: Any) -> None:
    service = Scenes()
    window = _window(tk_root, service)
    try:
        assert "experimental" in window.title()
        assert not hasattr(window, "run_row_button")
        window.run_scene()
        assert window.status_var.get() == "Pick a saved scene first."
        window.scene_combo.current(0)
        window.show_plan()
        assert window.plan_var.get() == "2 parts, 10.0 s of film"
        window.picture_var.set("new.png")
        window.run_scene()
        assert window.status_var.get() == CONSENT_NEEDED and service.calls == []
        window.consent_var.set(True)
        window.run_scene_button.invoke()
        assert service.calls == [("scene", "s1", "new.png")]
        assert window.consent_var.get() is False  # consent covers one job
        window.run_scene_button.invoke()
        assert len(service.calls) == 1
        service.too_long = True
        window.show_plan()
        assert "too long" in window.plan_var.get()
    finally:
        window.destroy()


def test_a_finished_row_can_be_run_and_saved(tk_root: Any) -> None:
    service = Scenes()
    window = _window(tk_root, service, take=("board", "t9"))
    try:
        assert (window.run_row_button["text"], window.save_row_button["text"]) == (
            RUN_TEXT,
            SAVE_TEXT,
        )
        assert window.row_var.get() == "2 parts, 10.0 s of film"
        assert window.picture_var.get() == "original.png"
        window.consent_var.set(True)
        window.run_row_button.invoke()
        window.name_var.set("Walk")
        window.save_row_button.invoke()
        assert service.calls == [
            ("draft", "board", "t9"),
            ("row", PARTS, "original.png"),
            ("save", "Walk", PARTS),
        ]
    finally:
        window.destroy()


def test_a_scene_is_made_from_lines_and_opened(tk_root: Any) -> None:
    service, opened = Scenes(), []
    window = _window(tk_root, service, on_made=opened.append)
    try:
        window.picture_var.set("me.png")
        window.lines_text.insert("1.0", "walks\nturns")
        window.consent_var.set(True)
        window.make_button.invoke()
        assert service.calls == [("make", "me.png", ["walks", "turns"], "Motion scene")]
        assert opened == ["new"]
    finally:
        window.destroy()


def test_library_clips_are_saved_in_the_order_they_were_added(tk_root: Any) -> None:
    service = Scenes()
    window = _window(tk_root, service)
    try:
        for index in (1, 0):
            window.asset_list.selection_clear(0, "end")
            window.asset_list.selection_set(index)
            window.add_asset()
        assert window.order_var.get() == "Walk in  →  Turn"
        window.library_name_var.set("Mix")
        window.library_words_var.set("walks")
        window.save_library_button.invoke()
        assert service.calls == [("clips", "Mix", ("m2", "m1"), "walks")]
    finally:
        window.destroy()


def test_only_the_picked_end_of_a_finished_row_from_a_picture_offers_it(
    tk_root: Any, tmp_path: Any
) -> None:
    board = FakeService(tmp_path)
    views = board.project(board.tree)
    from_clip = board.tree
    from_picture = replace(from_clip, root=replace(from_clip.root, kind="image"))

    def offered(tree: Any, picked: str) -> list[str]:
        contract = StoryboardTreeContract(tree, views)
        contract.selected_id = picked
        return [
            card.take_id
            for column in contract.columns(True)
            for card in column.cards
            if card.can_scene
        ]

    assert offered(from_clip, "t1a") == []
    assert offered(from_picture, "t1") == []
    assert offered(from_picture, "t1a") == ["t1a"]

    asked: list[str] = []
    columns = StoryboardColumnsV2(
        tk_root, on_select=lambda _t: None, on_mark=lambda _t, _m: None, on_scene=asked.append
    )
    contract = StoryboardTreeContract(from_picture, views)
    contract.selected_id = "t1a"
    columns.render(contract.columns(True))
    for text in (RUN_TEXT, SAVE_TEXT):
        columns.action_buttons[("t1a", text)].invoke()
    assert asked == ["t1a", "t1a"]
    columns.destroy()


def test_the_storyboard_opens_the_window_on_its_picked_row(
    tk_root: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[Any] = []
    monkeypatch.setattr(
        window_module,
        "MotionSceneWindowV2",
        lambda _tab, _service, *, take, on_made: opened.append(take),
    )
    said: list[str] = []
    tab = SimpleNamespace(
        app_controller=SimpleNamespace(get_video_workflow_controller=lambda: object()),
        tree=SimpleNamespace(storyboard_id="board"),
        open_storyboard=lambda _id: None,
        _say=said.append,
    )
    window_module.open_motion_scene(tab)
    window_module.open_motion_scene(tab, "t2")
    assert opened == [None, ("board", "t2")]
    tab.app_controller = None
    assert window_module.open_motion_scene(tab) is None and said
