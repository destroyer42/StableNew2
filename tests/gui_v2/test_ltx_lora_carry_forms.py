"""VIDEO-LORA-LTX25-CARRY on the PC forms: the LoRA panel's hash, the Continue form and clip recipes. Real registry over
a temporary folder; no ComfyUI, model file or GPU."""

from __future__ import annotations

import pytest

from src.gui.views.video_workflow_ltx_lora_v2 import LtxLoraPanel
from src.video import ltx25_loras
from src.video.ltx25_loras import LTX_LORAS_KEY, resolve_ltx_loras
from tests.gui_v2 import test_recipe_bar_rc2 as bar
from tests.gui_v2 import test_v1_6_continue_panel as cont
from tests.helpers.video_tab_driver import drive
from tests.video.test_ltx25_lora_carry import CHOICE, SPEC, loras  # noqa: F401

NAME = "style.safetensors"
# The image-to-video member of LTX_LORA_WORKFLOWS: the first-and-last-frame one needs an end image too.
WORKFLOW, VERSION = "ltx25_distilled_i2v_v1", "1.3.0"
recipe_env = bar.env
continue_env = cont.env


def _change(loras) -> None:  # noqa: F811
    path = loras.root / "models" / "Lora" / NAME
    path.write_bytes(path.read_bytes() + b"more")


def test_the_panel_keeps_the_hash_until_the_lora_is_picked_again(tk_root) -> None:
    rows = [{"name": NAME, "fits": True}]
    panel = LtxLoraPanel(tk_root, on_change=lambda: None, loader=lambda: rows)
    panel.apply({"workflow_id": WORKFLOW, "workflow_version": VERSION})
    panel.restore([{"name": NAME, "strength": 0.6, "sha256": "a" * 64}])
    panel.strength_var.set("0.7")
    assert panel.value() == [{"name": NAME, "strength": "0.7", "sha256": "a" * 64}]
    panel.name_var.set(NAME)
    assert panel.value() == [{"name": NAME, "strength": "1"}]
    panel.destroy()


def _ltx_clip(env) -> str:
    form = cont.a14b_settings(prompt="a walk", frame_count=49)
    form.update(workflow_id=WORKFLOW, workflow_version=VERSION, experimental_opt_in=True)
    form[LTX_LORAS_KEY] = CHOICE
    # The frames are the LTX workflow's size: a clip of another size cannot be continued.
    source, job_id, _frames = cont.frames_out_job(
        env.tmp / "own", count=49, size=(1344, 768), form=form
    )
    env.repository.jobs.update(source.jobs)
    env.repository.files.update(source.files)
    return job_id


def test_the_continue_form_shows_the_lora_and_the_take_runs_it(continue_env, loras) -> None:  # noqa: F811
    tab = continue_env.tab
    tab.open_continue(_ltx_clip(continue_env))
    [slot] = tab.ltx_lora_panel.value()
    [record] = resolve_ltx_loras(SPEC, CHOICE)
    assert (slot["name"], slot["strength"], slot["sha256"]) == (NAME, "0.6", record["sha256"])
    assert "LoRA" in tab.continue_panel.clip_var.get()
    drive(tab).submit()
    (njr,) = continue_env.jobs.njrs
    assert bar._stage(njr)[LTX_LORAS_KEY] == [record]


def test_the_continue_form_says_when_the_file_changed(continue_env, loras) -> None:  # noqa: F811
    tab, job_id = continue_env.tab, _ltx_clip(continue_env)
    _change(loras)
    tab.open_continue(job_id)
    assert tab.ltx_lora_panel.value() is None
    assert "has changed since" in tab.continue_panel.clip_var.get()


def _saved_with_lora(env):
    made = bar._make(env, "Engine", workflow_id=WORKFLOW)
    bar._apply(env, made.recipe_id)
    env.tab.ltx_lora_panel.name_var.set(NAME)
    env.tab.ltx_lora_panel.strength_var.set("0.6")
    env.library.delete(made.recipe_id)
    env.bar.save_as_recipe()
    for _step in range(3):
        bar._settle(env)
    [recipe] = env.library.list_latest()
    env.tab.ltx_lora_panel.restore(None)
    return recipe


def test_a_recipe_keeps_the_lora_and_one_submit_scans_once(recipe_env, loras) -> None:  # noqa: F811
    recipe = _saved_with_lora(recipe_env)
    [record] = resolve_ltx_loras(SPEC, CHOICE)
    held = [recipe.values[f"ltx_lora{end}"] for end in ("", "_strength", "_sha256")]
    assert held == [NAME, 0.6, record["sha256"]]
    loras.calls.clear()
    ltx25_loras._KNOWN.clear()
    bar._apply(recipe_env, recipe.recipe_id)
    assert bar._stage(bar._queue(recipe_env))[LTX_LORAS_KEY] == [record]
    assert len(loras.calls) == 1, "apply, Preview and build share one lookup"


@pytest.mark.parametrize("case", ["changed", "gone", "engine"])
def test_a_recipe_that_cannot_run_its_lora_says_so(recipe_env, loras, case) -> None:  # noqa: F811
    env, why = recipe_env, NAME
    recipe = _saved_with_lora(env)
    if case == "changed":
        _change(loras)
        why = "has changed since"
    elif case == "gone":
        (loras.root / "models" / "Lora" / NAME).unlink()
    else:
        values = {**recipe.values, "workflow_id": bar.RECOMMENDED_ID}
        recipe, why = bar._make(env, "Other", **values), "takes no LTX LoRA"
    bar._apply(env, recipe.recipe_id)
    text = env.bar.details_var.get()
    assert "Not applied, LTX LoRA" in text and why in text
    assert env.tab.ltx_lora_panel.value() is None
