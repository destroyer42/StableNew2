"""ANIM-LONG: the "follow the whole driving video" option and the pose-cache choice of the Driving video card.

Real Tk widgets over the production ``VideoWorkflowController``, sequence admission and NJR builder, with the VUX-7
card's scripted preparation and the recording ``JobService`` stand-in.  No GPU, Comfy process, model or app start.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.pipeline.njr_core_v26 import thaw_json
from src.video import pose_cache_default as host_default
from src.video.sequence_plan import SequencePlan
from src.video.workflow_catalog_wan_animate2 import (
    WAN_ANIMATE2_CONTINUE_ID,
    WAN_ANIMATE2_DRIVE_ID,
    is_cache_version,
)
from tests.gui_v2.test_vux7_driver_card import _choose_driver, _tab
from tests.gui_v2.test_vux9f_two_shot_option import _driver as _two_shot_driver
from tests.gui_v2.test_vux9f_two_shot_option import _facts_fields, _plan_of, _summary

# COMFY-0482-PICKER: the picker's drive is the ComfyUI 0.48.2 copy (1.6.0; pose cache 1.7.0), which continues with
# the 0.48.2 continuation copies.
CONTINUE_048 = "1.2.0"
CONTINUE_CACHE_048 = "1.3.0"

pytestmark = pytest.mark.gui


@pytest.fixture
def ram_class() -> str:
    return "ram_48gb"  # the pose cache starts off; the 64 GB default has its own tests below


@pytest.fixture
def env(tk_root, tmp_path, monkeypatch, ram_class):
    monkeypatch.setattr(host_default, "declared_ram_class", lambda _file=None: ram_class)
    built = _tab(tk_root, tmp_path, monkeypatch)
    built.card.whole_driver.runner = built.runner
    yield built
    built.tab.destroy()


def _driver(env, seconds: float = 10.0) -> None:
    env.state.facts = env.state.facts.__class__(**_facts_fields(env.state.facts, seconds))
    _choose_driver(env)


def _on(env, *, blend: str = "") -> None:
    option = env.card.whole_driver
    option.toggle.invoke()
    if blend:
        option.blend_var.set(blend)
        option._on_changed()
    env.runner.drain()


def _stage(njr) -> dict:
    return thaw_json(next(s for s in njr.stage_chain if s.stage_type == "video_workflow").extra)


def test_the_option_is_offered_for_animate2_and_planned_from_the_drivers_length(env) -> None:
    option = env.card.whole_driver
    _driver(env)
    assert option.view.offered and option.view.cache_offered and not option.view.enabled
    assert option.winfo_manager() and not option.body.winfo_manager()

    _on(env, blend="4")

    plan = option.view.plan
    assert plan is not None and [s.frame_count for s in plan.segments] == [121, 117]
    assert plan.join_blend_frames == 4 and option.view.active
    assert option.body.winfo_manager()
    assert "2 parts" in option.line_var.get() and "4-frame blend" in option.line_var.get()
    assert option.advisory_var.get()
    assert "in 2 parts" in _summary(env)
    assert str(env.tab.queue_workflow_button.cget("state")) == "normal"

    option.toggle.invoke()
    assert not option.view.active and "parts" not in _summary(env)


def test_a_bad_blend_is_refused_in_the_plans_words(env) -> None:
    option = env.card.whole_driver
    _driver(env)
    _on(env, blend="12")
    assert option.view.plan is None and "0 (off) to 8" in option.view.refusal
    assert str(env.tab.queue_workflow_button.cget("state")) == "disabled"


def test_a_driver_that_fits_one_clip_is_queued_as_a_normal_clip(env) -> None:
    option = env.card.whole_driver
    _driver(env, 4.0)
    _on(env)
    assert option.view.plan is not None and option.view.plan.single_clip
    assert not option.view.active and "fits in one clip" in option.line_var.get()
    env.tab._on_queue()
    env.runner.drain()
    assert len(env.service.submitted) == 1
    assert "sequence_metadata" not in _stage(env.service.submitted[0])


def test_the_whole_driver_and_two_shot_options_exclude_each_other(env) -> None:
    whole, two = env.card.whole_driver, env.card.two_shot
    _driver(env)
    two.toggle.invoke()
    _on(env)
    assert whole.enabled_var.get() and not two.enabled_var.get()
    two.toggle.invoke()
    assert two.enabled_var.get() and not whole.enabled_var.get()


def test_queue_makes_one_sequence_job_with_a_continuation_part_and_the_jobs_controls(env) -> None:
    tab = env.tab
    _driver(env)
    _on(env, blend="4")
    tab.workflow_controls_panel.set_values({"reference_image_strength": "1.15"})
    shown = env.card.whole_driver.view.plan

    tab._on_queue()
    assert env.service.submitted == [] and "Preparing the parts" in tab.queue_block_reason_var.get()
    env.runner.drain()

    assert len(env.service.submitted) == 1, tab.status_var.get()
    assert tab.status_var.get().startswith("Queued whole-driver clip job ")
    plan: SequencePlan = _plan_of(env.service.submitted[0])
    assert [(s.workflow_id, s.workflow_version) for s in plan.segments] == [
        (WAN_ANIMATE2_DRIVE_ID, "1.6.0"),
        (WAN_ANIMATE2_CONTINUE_ID, CONTINUE_048),
    ]
    assert [s.frame_count for s in plan.segments] == [s.frame_count for s in shown.segments]
    assert [s.seam_blend_frames for s in plan.segments] == [0, 4]
    assert [(s.driver.window_start, s.driver.window_end) for s in plan.segments] == [
        (0, 121),
        (120, 237),
    ]
    assert all(s.driver.controls["reference_image_strength"] == 1.15 for s in plan.segments)
    assert plan.plan_origin["kind"] == "whole_driver"
    assert str(tab.queue_workflow_button.cget("state")) == "normal"


def test_the_cache_choice_swaps_the_engine_for_a_single_clip_and_back(env) -> None:
    tab, option = env.tab, env.card.whole_driver
    _driver(env, 4.0)
    wid = tab.workflow_var.get().strip()
    assert wid == WAN_ANIMATE2_DRIVE_ID and tab._workflow_map[wid]["workflow_version"] == "1.6.0"

    option.cache_toggle.invoke()
    env.runner.drain()
    assert tab._workflow_map[wid]["workflow_version"] == "1.7.0"
    assert tab.get_video_workflow_state()["workflow_version"] == "1.7.0"
    assert (
        env.requests[-1]["frame_count"] > 0
    )  # the driver was prepared again, for the cache version

    tab._on_queue()
    env.runner.drain()
    assert _stage(env.service.submitted[-1])["workflow_version"] == "1.7.0"

    option.cache_toggle.invoke()
    env.runner.drain()
    assert tab._workflow_map[wid]["workflow_version"] == "1.6.0"
    tab._on_queue()
    env.runner.drain()
    assert _stage(env.service.submitted[-1])["workflow_version"] == "1.6.0"


def test_the_cache_choice_reaches_every_part_of_a_whole_driver_clip(env) -> None:
    _driver(env)
    env.card.whole_driver.cache_toggle.invoke()
    _on(env)
    env.tab._on_queue()
    env.runner.drain()

    plan = _plan_of(env.service.submitted[0])
    assert [(s.workflow_id, s.workflow_version) for s in plan.segments] == [
        (WAN_ANIMATE2_DRIVE_ID, "1.7.0"),
        (WAN_ANIMATE2_CONTINUE_ID, CONTINUE_CACHE_048),
    ]
    assert plan.plan_origin["pose_cache"] is True


def test_leaving_the_task_forgets_the_option_and_the_cache(env) -> None:
    tab, option = env.tab, env.card.whole_driver
    _driver(env)
    option.cache_toggle.invoke()
    _on(env)
    assert tab.select_task("animate")
    assert not option.enabled_var.get() and not option.cache_var.get()
    assert tab._workflow_map[WAN_ANIMATE2_DRIVE_ID]["workflow_version"] == "1.6.0"
    assert not tab._cache_base


def test_a_line_up_that_cannot_be_read_queues_the_whole_driver_clip_unaligned(
    env, monkeypatch
) -> None:
    from src.gui.view_contracts.video_motion_alignment_contract import PREPARED_FIELD
    from src.video.motion_alignment_preparation import ALIGNED_SCHEMA

    tab = env.tab
    tab.alignment_host.session.set_queue_unaligned(False)
    _driver(env)
    _on(env)
    real = tab.get_video_workflow_state

    def state(**kwargs):
        form = {**real(**kwargs), PREPARED_FIELD: {"schema": ALIGNED_SCHEMA}}
        form.pop("motion_alignment_outcome", None)
        return form

    monkeypatch.setattr(tab, "get_video_workflow_state", state)
    tab._on_queue()
    env.runner.drain()
    [njr] = env.service.submitted
    assert njr.extra_metadata["video_workflow"]["motion_alignment"]["outcome"] == "failed_fallback"
    assert "The movement was not lined up" in tab.status_var.get()


roomy = pytest.mark.parametrize("ram_class", ["ram_64gb"])


def _version(env) -> str:
    return env.tab._workflow_map[WAN_ANIMATE2_DRIVE_ID]["workflow_version"]


@roomy
def test_on_a_64gb_pc_the_cache_starts_on_and_an_off_choice_is_what_runs(env) -> None:
    tab, option = env.tab, env.card.whole_driver
    _driver(env, 4.0)
    assert option.cache_var.get() and _version(env) == "1.7.0"
    tab._on_queue()
    env.runner.drain()
    assert _stage(env.service.submitted[-1])["workflow_version"] == "1.7.0"

    option.cache_toggle.invoke()
    env.runner.drain()
    tab._on_queue()
    env.runner.drain()
    assert _stage(env.service.submitted[-1])["workflow_version"] == "1.6.0"

    assert tab.select_task("animate") and tab.select_task("follow_clip")
    env.runner.drain()
    assert option.cache_var.get() and _version(env) == "1.7.0"  # back to this PC's default


@roomy
def test_on_a_64gb_pc_every_part_of_a_whole_driver_clip_uses_the_cache(env) -> None:
    _driver(env)
    _on(env)
    env.tab._on_queue()
    env.runner.drain()
    plan = _plan_of(env.service.submitted[0])
    assert [s.workflow_version for s in plan.segments] == [
        "1.7.0",
        CONTINUE_CACHE_048,
    ]
    assert plan.plan_origin["pose_cache"] is True


@roomy
def test_on_a_64gb_pc_two_shots_are_still_offered_and_run_without_the_cache(env) -> None:
    option, two = env.card.whole_driver, env.card.two_shot
    _two_shot_driver(env)
    assert two.toggle.winfo_manager() and option.cache_toggle.winfo_manager()

    two.toggle.invoke()
    env.runner.drain()
    assert two.enabled_var.get() and _version(env) == "1.6.0"
    assert not option.cache_toggle.winfo_manager()
    env.tab._on_queue()
    env.runner.drain()
    plan = _plan_of(env.service.submitted[0])
    assert not any(is_cache_version(s.workflow_id, s.workflow_version) for s in plan.segments)

    two.toggle.invoke()
    env.runner.drain()
    assert _version(env) == "1.7.0" and option.cache_toggle.winfo_manager()


def _job(version: str) -> SimpleNamespace:
    return SimpleNamespace(workflow_id=WAN_ANIMATE2_DRIVE_ID, workflow_version=version)


@pytest.mark.parametrize("ram_class", ["ram_48gb", "ram_64gb"])
def test_a_rerun_keeps_the_cache_choice_its_job_recorded(env) -> None:
    option = env.card.whole_driver
    _driver(env, 4.0)
    for recorded, cached in (("1.6.0", False), ("1.7.0", True), ("1.6.0", False)):
        option.adopt_recorded(_job(recorded))
        env.runner.drain()
        assert option.cache_var.get() is cached and _version(env) == recorded
    option.reset()
    option.adopt_recorded(_job("1.0.0"))  # offered no cache: nothing recorded
    assert option.cache_var.get() is option.cache_default
