"""MODEL-PAGE part 2: Review Probe Result records nothing by accident and says what was tested."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PIL import Image

from src.gui.controllers.model_evidence_probe import (
    ProbeResult,
    describe_sessions,
    probe_sessions,
)
from src.gui.views.probe_verdict_dialog import ProbeVerdictDialog
from src.learning.probe_verdict import RUNS_ARTIFACTS, RUNS_NO, ProbeVerdict

SHA = "a" * 64


def form(tk_root, *, existing=None, results=(), probe_ids=(), saved=None):
    calls = saved if saved is not None else []
    return ProbeVerdictDialog(
        tk_root,
        model="alpha.safetensors",
        sha256=SHA,
        summary=describe_sessions(()),
        recipes=["Recipe A", "Recipe B"],
        probe_ids=probe_ids,
        existing=existing,
        on_save=calls.append,
        on_classify=calls.append,
        on_library=lambda: None,
        results=results,
    )


def words(widget):
    found = []
    for child in widget.winfo_children():
        if "text" in child.keys():
            found.append(str(child.cget("text")))
        found.extend(words(child))
    return found


def state(button):
    return str(button.cget("state"))


def test_no_verdict_is_chosen_at_first_and_save_waits_for_one(tk_root):
    saved = []
    view = form(tk_root, saved=saved)
    assert view.runs.get() == ""
    assert state(view.save_button) == state(view.classify_button) == "disabled"
    view.save_button.invoke()
    assert saved == []
    with pytest.raises(ValueError, match="Choose whether"):
        view.verdict()
    view.runs.set(RUNS_NO)
    assert state(view.save_button) == state(view.classify_button) == "normal"
    view.save_button.invoke()
    assert saved == [view] and view.verdict().runs == RUNS_NO
    view.destroy()


def test_a_recorded_verdict_is_shown_again(tk_root):
    view = form(tk_root, existing=ProbeVerdict(SHA, "alpha.safetensors", RUNS_ARTIFACTS))
    assert view.runs.get() == RUNS_ARTIFACTS and state(view.save_button) == "normal"
    view.destroy()


def test_a_stale_form_cannot_classify_after_a_choice(tk_root):
    view = form(tk_root)
    view.mark_stale("Another model is selected.")
    view.runs.set(RUNS_NO)
    assert state(view.classify_button) == "disabled"
    view.destroy()


def test_without_a_saved_probe_the_form_says_so_in_one_line(tk_root):
    view = form(tk_root)
    said = [text for text in words(view) if "No probe of this checkpoint is saved yet" in text]
    assert len(said) == 1 and "\n" not in said[0]
    assert "alpha.safetensors" in words(view)
    assert "Picture" not in words(view) and "Settings" not in words(view)
    view.destroy()


def test_model_picture_and_settings_come_from_the_saved_probe(tk_root, tmp_path):
    picture = tmp_path / "one.png"
    Image.new("RGB", (600, 400), "navy").save(picture)
    results = [
        ProbeResult("Recipe A", str(picture), "steps 20, cfg_scale 5"),
        ProbeResult("Recipe B", str(tmp_path / "gone.png"), "steps 4, cfg_scale 1"),
    ]
    view = form(tk_root, results=results, probe_ids=["probe-1"])
    assert view.settings.get() == "Recipe A: steps 20, cfg_scale 5"
    assert view.picture_choice.get() == "1. one.png"
    assert view._photo is not None and view._photo.width() <= 260
    view.picture_choice.current(1)
    view._show_result()
    assert view.settings.get() == "Recipe B: steps 4, cfg_scale 1"
    assert view._photo is None and "no longer be opened" in view.picture_note.get()
    assert view.best.get() == "(none stood out)"  # the form never picks a winner
    view.destroy()


def test_a_saved_probe_gives_each_picture_the_settings_of_its_recipe():
    recipes = [
        {"label": "Recipe A", "settings": {"steps": 20}},
        {"label": "Recipe B", "settings": {"steps": 4}},
    ]
    payload = {
        "current_experiment": {
            "metadata": {"compatibility_probe": {"sha256": SHA, "recipes": recipes}}
        },
        "plan": [
            {
                "param_value": "Recipe A",
                "status": "completed",
                "image_refs": ["one.png", "two.png"],
            },
            {"param_value": "Recipe B", "status": "failed", "image_refs": []},
        ],
    }
    handle = SimpleNamespace(experiment_id=f"probe-{SHA[:12]}-x", display_name="Probe")
    store = SimpleNamespace(list_handles=lambda: [handle], load_session=lambda _id: payload)
    (session,) = probe_sessions(store, SHA)
    assert session.results == (
        ProbeResult("Recipe A", "one.png", "steps 20"),
        ProbeResult("Recipe A", "two.png", "steps 20"),
    )
