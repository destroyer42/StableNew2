"""RECIPES-3 RC-2: applying a recipe on the desktop and queueing equals the phone's job for the same recipe values.

The recipe is applied by the real bar over a real library and the tab's own Queue builds the job; the phone side is the
registered handler compiling the same settings. Nothing is queued by the apply itself. Hermetic: no Comfy, GPU,
network or live app.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.clip_recipe_library import library_for
from src.app.phone_control import clips
from src.generation_profiles import GenerationProfileService, GenerationProfileStore
from src.generation_profiles.identity import ModelIdentityResolver
from src.gui.views.video_workflow_tab_frame_v2 import VideoWorkflowTabFrameV2
from src.video.clip_recipe_apply import RECIPE_FIELD
from tests.gui_v2.test_phone_clip_parity import SCENE, STANDARD_ID, _phone
from tests.gui_v2.test_phone_clip_parity import comparable as _comparable
from tests.gui_v2.test_recipe_bar_rc2 import ManualRunner
from tests.helpers.make_video_313 import make_app, make_image
from tests.helpers.video_tab_driver import drive

pytestmark = pytest.mark.gui


@pytest.fixture(autouse=True)
def _no_rife(monkeypatch):
    monkeypatch.setattr(clips, "find_rife_executable", lambda *_args: None)


def _without_recipe(job: Any) -> dict[str, Any]:
    """The job as ``comparable`` has it, minus what only the desktop's apply adds: the ``recipe`` provenance record,
    and the wording of the Avoid basis (the desktop records a typed Avoid as "Your choice."; the phone handler's
    own record words the same text differently; the basis is provenance only and never read by admission)."""

    def clean(value: Any) -> Any:
        if isinstance(value, dict):
            found = {key: clean(item) for key, item in value.items()}
            if "video_workflow" in found and isinstance(found["video_workflow"], dict):
                found["video_workflow"].pop(RECIPE_FIELD, None)
            basis = (
                (found.get("motion_intent") or {}).get("basis")
                if "motion_intent" in found
                else None
            )
            if isinstance(basis, dict):
                basis.pop("negative_prompt", None)
            return found
        if isinstance(value, list):
            return [clean(item) for item in value]
        return value

    return clean(_comparable(job))


RECIPES = {
    "a preset and a seed": {"seed": 7, "preset": "gesture"},
    "another engine, a length and motion words": {
        "seed": 8,
        "workflow_id": STANDARD_ID,
        "duration_seconds": 2.0,
        "motion": "she waves at the camera",
    },
    "a preset with its own length": {"seed": 9, "preset": "walk", "duration_seconds": 3.0},
    "avoid words and a random seed": {"seed": "random", "negative": "blurry, extra fingers"},
}


@pytest.mark.parametrize("case", list(RECIPES))
def test_apply_then_queue_equals_the_phone_job_for_the_same_recipe(tk_root, tmp_path, case):
    values = RECIPES[case]
    root = (tmp_path / "output").resolve()
    image = make_image(root / "run" / "portrait.png", size=(832, 1216))
    digest = hashlib.sha256(Path(image).read_bytes()).hexdigest()

    app, controller, service = make_app(tmp_path)
    controller.rife_available = lambda: False
    profiles = GenerationProfileService(
        GenerationProfileStore(tmp_path / "profiles"), ModelIdentityResolver()
    )
    app.generation_profiles = SimpleNamespace(service=profiles)
    tab = VideoWorkflowTabFrameV2(tk_root, app_controller=app, app_state=SimpleNamespace())
    tab.helper_loras_panel.restore(
        None
    )  # these recipes name no helper; applying one keeps the form's
    try:
        tab.set_source_image_path(image, lineage={"source_artifact_id": f"sha256:{digest}"})
        tab.prompt_text.insert("1.0", SCENE)
        recipe = library_for(profiles).save("Case", "make_video", values, surface="desktop")
        runner = ManualRunner()
        bar = tab.recipe_bar
        bar._runner, bar._dispatch_fn = runner, lambda fn: fn()

        bar.apply_by_id(recipe.recipe_id)
        runner.run_all()
        assert service.submitted == []  # applying fills the form and queues nothing
        if values["seed"] == "random":
            tab.seed_var.set("4321")  # "random" draws at Queue; both sides are given the same draw
        drive(tab).submit()
        assert service.submitted, tab.status_var.get()
        desktop = service.submitted[-1]
        assert desktop.extra_metadata["video_workflow"][RECIPE_FIELD]["id"] == recipe.recipe_id
    finally:
        tab.destroy()

    settings = {**values, "seed": 4321 if values["seed"] == "random" else values["seed"]}
    phone = _phone(root, image, digest, settings)
    assert _without_recipe(phone) == _without_recipe(desktop)
