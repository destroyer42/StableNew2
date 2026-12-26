"""COMPOSE-SCENE-FORM: the optional setting picture on the Driving video card. Real Tk widgets, no GPU or ComfyUI."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.controller.scene_clip_service import SCENE_CLIP_KEY, SCENE_LINES
from src.image_backends import comfy_qwen_edit as qwen
from src.pipeline.njr_core_v26 import thaw_json
from tests.gui_v2.test_vux7_driver_card import _choose_driver, _tab
from tests.helpers.make_video_313 import make_image
from tests.helpers.video_tab_driver import drive

pytestmark = pytest.mark.gui


@pytest.fixture
def env(tk_root, tmp_path, monkeypatch):
    monkeypatch.setattr(qwen, "qwen_edit_files_problem", lambda *_a: None)
    built = _tab(tk_root, tmp_path, monkeypatch)
    built.stills = []
    app = built.tab.app_controller
    app.extract_reprocess_baseline = lambda _path: {"model": "sdxl"}
    app.submit_review_reprocess_batch = lambda preview: built.stills.extend(preview.jobs)
    built.card.scene.runner = built.runner
    built.tab.source_image_var.set(make_image(tmp_path / "me.png", size=(768, 1024)))
    _choose_driver(built)
    yield built
    built.tab.destroy()


def test_without_a_setting_the_clip_is_queued_as_before(env) -> None:
    assert env.card.scene.winfo_manager() and not env.card.scene.active
    drive(env.tab).queue()
    env.runner.drain()
    assert env.stills == [] and len(env.service.submitted) == 1, env.tab.status_var.get()


def test_with_a_setting_the_still_is_queued_with_the_clip_the_form_shows(env, tmp_path) -> None:
    scene = env.card.scene
    scene.set_picture(make_image(tmp_path / "place.png", size=(900, 500)))
    assert scene.name_var.get() == "place.png" and scene.note.winfo_manager()
    assert scene.note.cget("text") == " ".join(SCENE_LINES)

    drive(env.tab).queue()
    env.runner.drain()

    assert env.service.submitted == [], env.tab.status_var.get()
    [still] = env.stills
    assert [Path(p).name for p in still.input_image_paths] == ["me.png"]
    form = thaw_json(still.extra_metadata[SCENE_CLIP_KEY])["form"]
    assert Path(form["pose_video_path"]).name == "walk.mp4"
    assert "no clip is made" in env.tab.status_var.get()


def test_a_setting_is_for_one_clip_and_is_forgotten_with_the_task(env, tmp_path) -> None:
    scene = env.card.scene
    scene.set_picture(make_image(tmp_path / "place.png", size=(900, 500)))
    scene._tab._variants_on = lambda: True
    assert "one clip" in scene.block_reason()
    del scene._tab._variants_on
    assert env.tab.select_task("animate")
    assert not scene.path_var.get() and not scene.winfo_manager()
