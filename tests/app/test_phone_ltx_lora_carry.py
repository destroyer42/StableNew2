"""VIDEO-LORA-LTX25-CARRY on the phone: saved recipes, Continue, one lookup per submit and old clips. Real registry
over a temporary folder; no ComfyUI, model file or GPU."""

from __future__ import annotations

import pytest

from src.app.phone_control.sections_recipes import clip_entry
from src.video import ltx25_loras
from src.video.ltx25_loras import LTX_LORAS_KEY, resolve_ltx_loras
from tests.app import test_recipes_2 as recipes
from tests.app.test_phone_control_clips import (  # noqa: F401
    LTX_ID,
    Env,
    _finished_clip,
    _no_rife,
    stage,
)
from tests.controller import test_cont_1_continue_keeps_identity as cont
from tests.helpers.storyboard_380 import a14b_settings, frames_out_job
from tests.video.test_ltx25_lora_carry import CHOICE, SPEC, _write_lora, loras  # noqa: F401

NAME = "style.safetensors"
# The image-to-video member of LTX_LORA_WORKFLOWS: the first-and-last-frame one needs an end image too.
WORKFLOW, VERSION = "ltx25_distilled_i2v_v1", "1.3.0"

context, picture, service = recipes.context, recipes.picture, recipes.service


@pytest.fixture
def env(tmp_path):
    environment = Env(tmp_path / "phone")
    yield environment
    environment.close()


def _save(handler, service, context, values, recipe=None, **params):
    saved = recipes._clip_save(
        handler, service, context, "Look", "make_video", values, recipe=recipe, **params
    )["recipe"]["id"]
    return recipes._latest(service, saved)


def test_a_saved_recipe_holds_the_file_hash_and_the_phone_is_not_sent_it(
    service,
    context,
    loras,  # noqa: F811
) -> None:
    _write_lora(loras.root, "other.safetensors", "LTX-2")
    handler = recipes._handler(service)
    values = {"workflow_id": LTX_ID, "ltx_lora": NAME, "ltx_lora_strength": 0.6}
    [record] = resolve_ltx_loras(SPEC, CHOICE)

    first = _save(handler, service, context, values)

    assert first.values["ltx_lora_sha256"] == record["sha256"]
    assert record["sha256"] not in str(clip_entry(first))

    other = _save(
        handler,
        service,
        context,
        {**values, "ltx_lora": "other.safetensors"},
        recipe=first.recipe_id,
        revision=1,
    )
    assert other.values["ltx_lora_sha256"] not in ("", record["sha256"])

    none = _save(
        handler,
        service,
        context,
        {**values, "ltx_lora": "none"},
        recipe=first.recipe_id,
        revision=2,
    )
    assert "ltx_lora_strength" not in none.values and "ltx_lora_sha256" not in none.values


@pytest.mark.parametrize("changed", [False, True])
def test_continue_says_whether_the_lora_is_carried(tmp_path, loras, changed) -> None:  # noqa: F811
    env = cont._setup(tmp_path)
    form = a14b_settings(prompt="a walk", frame_count=25)
    form.update(workflow_id=WORKFLOW, workflow_version=VERSION, experimental_opt_in=True)
    form[LTX_LORAS_KEY] = CHOICE
    # The frames are the LTX workflow's size: a clip of another size cannot be continued.
    source, job_id, _frames = frames_out_job(
        tmp_path / "own", count=25, size=(1344, 768), form=form
    )
    env.repository.jobs.update(source.jobs)
    env.repository.files.update(source.files)
    if changed:
        path = loras.root / "models" / "Lora" / NAME
        path.write_bytes(path.read_bytes() + b"more")

    compiled = cont._compile(env, job_id, "they turn")

    said = str(compiled)
    if changed:
        assert f"Not carried: LoRA {NAME} 0.6" in said and "has changed since" in said
    else:
        assert f"LoRA {NAME} 0.6" in said and "Not carried" not in said


def test_one_phone_submit_looks_the_lora_up_once(env, loras) -> None:  # noqa: F811
    ltx25_loras._KNOWN.clear()
    settings = {"workflow_id": LTX_ID, "ltx_lora": NAME, "ltx_lora_strength": 0.6}

    env.queue("make_video", settings={"seed": 5, "motion": "she waves", **settings})

    ((job,),) = env.submitted
    assert stage(job)[LTX_LORAS_KEY][0]["name"] == NAME
    assert len(loras.calls) == 1


def test_again_on_a_clip_stored_without_the_key_has_none(env, loras) -> None:  # noqa: F811
    parent, clip = _finished_clip(env, {"workflow_id": LTX_ID})
    assert LTX_LORAS_KEY not in stage(parent)

    env.queue("rerun_clip", path=clip)

    ((again,),) = env.submitted
    assert LTX_LORAS_KEY not in stage(again)
    assert loras.calls == []
